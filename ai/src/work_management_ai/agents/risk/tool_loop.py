"""Follow authorized predecessor evidence without changing the stored assessment."""

import asyncio
import json
from datetime import UTC, datetime
from typing import TypedDict
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import Field

from work_management_ai.agents.orchestrator.contracts import ActorContextResolverPort
from work_management_ai.agents.risk.contracts import (
    Contract,
    RiskExplanation,
    RiskExplanationInput,
    RiskInvestigationOutput,
    RiskInvestigationSelection,
    RiskReplanRequest,
    RiskUpstreamFinding,
)
from work_management_ai.agents.risk.evaluators.grounding import (
    ground_explanation,
    materialize_upstream_finding,
    predecessor_versions,
    stored_explanation,
)
from work_management_ai.agents.risk.prompts.system_v1 import RISK_GROUNDING_INSTRUCTIONS
from work_management_ai.agents.shared import agent_system_prompt
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.tool_contracts import (
    NativeToolGateway,
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolSchema,
)
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    AgentId,
    AgentRunStatus,
    ContextReference,
    GoalActionAccessPort,
    GoalDirectedAgentResult,
    InteractionOutcome,
    RequestedHandoff,
    RiskLevel,
    ToolExecutionRequest,
    ToolExecutorPort,
    VerifierResult,
)
from work_management_ai.runtime.manifests import (
    GoalDirectedAgentManifest,
    load_tool_manifest_resource,
)
from work_management_ai.runtime.policy_guard import PolicyGuard
from work_management_ai.runtime.run_budget import BudgetError, current_candidate_budget
from work_management_ai.runtime.specialist_tool_loop import (
    SpecialistLoopStop,
    SpecialistRepairRequired,
    SpecialistToolLoop,
    ToolObservation,
)

RISK_TOOL_LOOP_VERSION = "1.2.0"
RISK_TOOL_LOOP_MANIFEST = "agent.v1_2.yaml"
_RISK_READ = "risk.read@1"
_CONTEXT_CHANGED = "RISK_CONTEXT_CHANGED"
_SELECTION_INSTRUCTIONS = """
If root_assessment is present, the target is already resolved. Answer directly from it
when it covers the question. Select the most relevant observations, with at least one
selection when observations exist. Cite one exact supporting scalar per selection
unless more are needed. Prefer structured facts over conflicting historical prose.
For a missing target, use risk.read with the exact Task title from the request. If the tool
cannot resolve the target, stop and submit a final without evidence. For an established
target, the root assessment supplies the stored score and observations for your answer.
When the question needs a deeper explanation, follow predecessor_task_id values in
authorized DEPENDENCY facts by calling risk.read on relevant predecessors. A dependency is
not proof of what caused the stored score. Select upstream_task_ids only from successful
reads that contribute to the answer. The application renders the dependency path and open
blockers from the tool results. Keep upstream facts out of the root observation assertions.
Report when available evidence is insufficient to identify a cause.
"""


class RiskInvestigationRead(Contract):
    task_reference: str = Field(min_length=1, max_length=300)


class _ResultMetadata(TypedDict):
    agent_id: AgentId
    agent_version: str
    model_attempts_used: int
    iterations_used: int
    tool_calls_used: int


class RiskInvestigation:
    def __init__(
        self,
        handoff: AgentHandoffV2,
        manifest: GoalDirectedAgentManifest,
        tools: ToolExecutorPort,
        actors: ActorContextResolverPort,
        access: GoalActionAccessPort | None,
        skill_instructions: str,
    ) -> None:
        self.handoff, self.manifest = handoff, manifest
        self.tools, self.actors, self.access = tools, actors, access
        self.skill_instructions = skill_instructions
        self.run_id = uuid5(NAMESPACE_URL, f"agent-run:{handoff.idempotency_key}")
        self.budget = handoff.budget
        self.steps = min(self.budget.max_iterations, self.budget.max_model_attempts)
        binding = current_candidate_budget()
        if binding is not None and binding.allowance is not None:
            self.steps = min(self.steps, binding.allowance.total_model_requests)
            self.budget = self.budget.model_copy(
                update={
                    "max_tool_calls": min(
                        self.budget.max_tool_calls, binding.allowance.total_tool_calls
                    )
                }
            )
        self.attempts = self.calls = self.input_used = self.output_used = 0
        self.root: RiskExplanationInput | None = None
        self.contexts: dict[UUID, RiskExplanationInput] = {}
        self.paths: dict[UUID, tuple[UUID, ...]] = {}
        self.frontier: dict[UUID, tuple[tuple[UUID, ...], int]] = {}
        self.target_not_found = False
        self.read_incomplete = False

    async def run(self, gateway: NativeToolGateway | None) -> GoalDirectedAgentResult:
        try:
            async with asyncio.timeout(self.budget.timeout_seconds):
                await self.authorize()
                refs = self.handoff.context_references
                targets = tuple(ref for ref in refs if ref.resource_type.upper() == "TASK")
                risks = tuple(ref for ref in refs if ref.resource_type.upper() == "RISK_CONTEXT")
                targets = targets or risks
                identities = {(ref.resource_id, ref.version) for ref in targets}
                if len(identities) > 1 or (targets and targets[0].version is None):
                    return self.clarify()
                target = next(
                    (ref for ref in risks if (ref.resource_id, ref.version) in identities),
                    targets[0] if targets else None,
                )
                if target is not None:
                    if self.budget.max_tool_calls < 2:
                        raise SpecialistLoopStop("RISK_TOOL_BUDGET")
                    expected = (
                        target.fingerprint
                        if target.resource_type.upper() == "RISK_CONTEXT"
                        else None
                    )
                    snapshot = await self.read(str(target.resource_id), "root", expected)
                    if (
                        snapshot is None
                        or (snapshot.task_id, snapshot.task_version)
                        != (
                            target.resource_id,
                            target.version,
                        )
                        or (expected is not None and snapshot.fingerprint != expected)
                    ):
                        raise SpecialistLoopStop(_CONTEXT_CHANGED)
                    self.observe(snapshot, (snapshot.task_id,))
                binding = current_candidate_budget()
                if self.handoff.locked_task and binding and binding.resumed_interval:
                    # A lost worker may already have spent the provider attempt. Use the
                    # existing grounded fallback after reading and verifying the target.
                    return await self.fallback("RISK_MODEL_UNAVAILABLE")
                if gateway is None or not self.steps:
                    return await self.fallback("RISK_MODEL_UNAVAILABLE")
                return await SpecialistToolLoop(
                    gateway, self, max_steps=self.steps, max_tool_calls=self.budget.max_tool_calls
                ).run(timeout_seconds=self.budget.timeout_seconds)
        except (TimeoutError, SpecialistLoopStop, ValueError) as error:
            return self.failed(
                error.safe_code
                if isinstance(error, SpecialistLoopStop)
                else "RISK_CONTEXT_UNAVAILABLE"
            )

    async def authorize(self) -> None:
        try:
            actor = await self.actors.resolve(self.handoff.actor)
            PolicyGuard().authorize_goal_action(
                current_actor=actor,
                handoff=self.handoff,
                manifest=self.manifest,
                resolved_action="risk.explain",
                action_risk=RiskLevel.READ_ONLY,
                requested_tool_ids=(_RISK_READ,),
                requested_skill_ids=self.manifest.allowed_skills,
            )
            if any(
                ref.organization_id != actor.organization_id
                for ref in self.handoff.context_references
            ):
                raise ValueError("RISK_CONTEXT_TENANT")
            if self.handoff.context_references:
                if self.access is None:
                    raise ValueError("RISK_CONTEXT_UNAVAILABLE")
                await self.access.verify(self.handoff)
        except ValueError:
            raise SpecialistLoopStop(_CONTEXT_CHANGED) from None

    async def read(
        self, reference: str, key: str, expected: str | None = None
    ) -> RiskExplanationInput | None:
        await self.authorize()
        if self.calls >= self.budget.max_tool_calls:
            raise SpecialistLoopStop("RISK_TOOL_BUDGET")
        self.calls += 1
        call_id = str(uuid5(self.run_id, key))
        try:
            result = await self.tools.execute(
                ToolExecutionRequest(
                    agent_run_id=self.run_id,
                    locked_task=self.handoff.locked_task,
                    tool_id="risk.read",
                    tool_version="1.0.0",
                    call_id=call_id,
                    actor=self.handoff.actor,
                    typed_input={"task_reference": reference, "expected_fingerprint": expected},
                    idempotency_key=f"risk:{call_id}",
                )
            )
        except BudgetError:
            raise SpecialistLoopStop("RISK_TOOL_BUDGET") from None
        if result.status != "SUCCEEDED":
            return None
        return RiskExplanationInput.model_validate(result.typed_output)

    def observe(self, snapshot: RiskExplanationInput, path: tuple[UUID, ...]) -> None:
        if self.root is None:
            self.root = snapshot
        self.contexts[snapshot.task_id] = snapshot
        self.paths[snapshot.task_id] = path
        if self.handoff.locked_task is None and len(path) < 4:
            for task, version in predecessor_versions(snapshot).items():
                if task not in self.contexts:
                    self.frontier.setdefault(task, ((*path, task), version))

    def can_read(self, step: int) -> bool:
        return (
            step < self.steps
            and self.attempts + 1 < self.steps
            and self.budget.max_tool_calls - self.calls - len(self.contexts) >= 2
            and (self.root is None or bool(self.frontier.keys() - self.contexts.keys()))
        )

    async def prepare_step(
        self,
        step: int,
        history: tuple[ToolItem, ...],
        tool_repair_items: tuple[ToolItem, ...],
        repair_hint: str | None,
    ) -> ToolModelRequest[RiskInvestigationSelection]:
        await self.authorize()
        tools = ()
        if self.can_read(step):
            tool = load_tool_manifest_resource("work_management_ai.tools.risk", "tool.yaml")
            if tool.risk_level is not RiskLevel.READ_ONLY or tool.description is None:
                raise SpecialistLoopStop("RISK_TOOL_NOT_ALLOWED")
            tools = (
                ToolSchema(
                    reference=_RISK_READ,
                    description=tool.description,
                    input_contract=RiskInvestigationRead,
                ),
            )
        # A grounded final can need several source IDs per observation. Charge actual usage
        # across steps and keep the handoff and manifest ceilings.
        output = (
            min(self.budget.max_output_tokens, self.manifest.runtime.max_output_tokens)
            - self.output_used
        )
        if output <= 0:
            raise SpecialistLoopStop("RISK_MODEL_BUDGET")
        prompt = (
            ToolItem(
                kind="message",
                role="system",
                content=agent_system_prompt(
                    f"{RISK_GROUNDING_INSTRUCTIONS}\n"
                    f"{_SELECTION_INSTRUCTIONS}\n{self.skill_instructions}"
                ),
            ),
            ToolItem(
                kind="message",
                role="user",
                content=json.dumps(
                    {
                        "brief": self.handoff.brief.model_dump(mode="json"),
                        "locale": self.handoff.locale,
                        "root_assessment": self.root.model_dump(mode="json") if self.root else None,
                    },
                    ensure_ascii=False,
                ),
            ),
        )
        repair = (
            (
                ToolItem(
                    kind="message", role="developer", content=f"Repair selection: {repair_hint}"
                ),
            )
            if repair_hint
            else ()
        )
        request = ToolModelRequest[RiskInvestigationSelection](
            invocation_key=f"risk.{self.handoff.locale}.step:{step}",
            items=(*prompt, *history, *tool_repair_items, *repair),
            tools=tools,
            response_schema=RiskInvestigationSelection,
            timeout_seconds=self.budget.timeout_seconds,
            max_output_tokens=output,
            parallel_tool_calls=False,
            model_policy=self.manifest.runtime.model_policy,
        )
        if tools and self.input_used + self.input_bound(request) > self.budget.max_input_tokens:
            return request.model_copy(update={"tools": ()})
        return request

    @staticmethod
    def input_bound(request: ToolModelRequest[RiskInvestigationSelection]) -> int:
        return (
            len(request.model_dump_json(exclude_none=True).encode())
            + len(json.dumps(RiskInvestigationSelection.model_json_schema()).encode())
            + 512
        )

    async def reserve_model_step(
        self, step: int, attempt: int, request: ToolModelRequest[RiskInvestigationSelection]
    ) -> tuple[int, int]:
        bound = self.input_bound(request)
        if self.attempts >= self.steps or self.input_used + bound > self.budget.max_input_tokens:
            raise SpecialistLoopStop("RISK_MODEL_BUDGET")
        self.attempts += 1
        assert request.max_output_tokens is not None
        return bound, request.max_output_tokens

    async def record_model_step(
        self, receipt: tuple[int, int], usage: ModelUsage | None, *, safe_code: str | None = None
    ) -> None:
        if usage is None and safe_code == "MODEL_RATE_LIMITED":
            return
        spent_input, spent_output = (
            receipt if usage is None else (usage.input_tokens, usage.output_tokens)
        )
        self.input_used += spent_input
        self.output_used += spent_output
        if (
            self.input_used > self.budget.max_input_tokens
            or self.output_used > self.budget.max_output_tokens
        ):
            raise SpecialistLoopStop("RISK_MODEL_BUDGET")

    async def stage_calls(self, step: int, calls: tuple[ToolCall, ...]) -> None:
        if len(calls) != 1 or self.budget.max_tool_calls - self.calls - len(self.contexts) < 2:
            raise SpecialistLoopStop("RISK_TOOL_BUDGET")

    async def execute_tool(self, call: ToolCall) -> ToolObservation:
        arguments = RiskInvestigationRead.model_validate(call.arguments)
        reference = arguments.task_reference.strip()
        try:
            task = UUID(reference)
        except ValueError:
            task = None
        expected = self.frontier.get(task) if task is not None else None
        if self.root is None:
            in_scope = bool(reference) and task is None
        else:
            in_scope = expected is not None and task not in self.contexts
        if not in_scope:
            return ToolObservation(
                {"status": "REJECTED", "safe_code": "RISK_TARGET_OUT_OF_SCOPE"},
                succeeded=False,
                expose_arguments=False,
            )
        snapshot = await self.read(reference, f"model:{call.call_id}")
        if snapshot is None or (
            expected is not None
            and (snapshot.task_id, snapshot.task_version) != (task, expected[1])
        ):
            if expected is not None:
                self.read_incomplete = True
            else:
                self.target_not_found = True
            return ToolObservation(
                {"status": "REJECTED", "safe_code": "RISK_TARGET_UNAVAILABLE"}, succeeded=False
            )
        self.observe(snapshot, (snapshot.task_id,) if expected is None else expected[0])
        upstream = expected is not None
        return ToolObservation(
            {
                "status": "SUCCEEDED",
                "untrusted_data": (
                    {
                        "task_id": str(snapshot.task_id),
                        "facts": [
                            source.model_dump(mode="json")
                            for source in snapshot.permitted_sources
                            if source.kind in {"DEPENDENCY", "BLOCKER"}
                        ],
                    }
                    if upstream
                    else {"task_id": str(snapshot.task_id), "focus": "root_assessment"}
                ),
            },
            succeeded=True,
        )

    async def revalidate(self, task_ids: tuple[UUID, ...]) -> None:
        for task in task_ids:
            context = self.contexts[task]
            current = await self.read(str(task), f"verify:{task}", context.fingerprint)
            if current != context:
                raise SpecialistLoopStop(_CONTEXT_CHANGED)

    async def verify_final(self, candidate: RiskInvestigationSelection) -> GoalDirectedAgentResult:
        if self.root is None:
            return self.clarify()
        try:
            explanation = ground_explanation(self.root, candidate)
            findings = tuple(
                materialize_upstream_finding(self.contexts, self.paths[task])
                for task in dict.fromkeys(candidate.upstream_task_ids)
            )
        except (ValueError, KeyError):
            raise SpecialistRepairRequired("RISK_GROUNDING_FAILED") from None
        cited = tuple(
            dict.fromkeys(
                (self.root.task_id, *(task for item in findings for task in item.task_path))
            )
        )
        await self.revalidate(cited)
        return self.complete(explanation, findings, cited)

    async def fallback(self, safe_code: str) -> GoalDirectedAgentResult:
        if safe_code == _CONTEXT_CHANGED:
            return self.failed(safe_code)
        if self.root is None:
            return self.clarify() if self.target_not_found else self.failed(safe_code)
        await self.revalidate((self.root.task_id,))
        return self.complete(stored_explanation(self.root), (), (self.root.task_id,), fallback=True)

    def complete(
        self,
        explanation: RiskExplanation,
        findings: tuple[RiskUpstreamFinding, ...],
        task_ids: tuple[UUID, ...],
        *,
        fallback: bool = False,
    ) -> GoalDirectedAgentResult:
        root = self.root
        assert root is not None
        if self.read_incomplete:
            explanation = explanation.model_copy(
                update={
                    "limitations": tuple(
                        dict.fromkeys(("UPSTREAM_CONTEXT_INCOMPLETE", *explanation.limitations))
                    )[:10],
                }
            )
        requested = None
        if explanation.replan_requested:
            if root.scope == "MANAGER":
                request = RiskReplanRequest(
                    fingerprint=root.fingerprint,
                    affected_week_ids=root.affected_week_ids,
                    observation_ids=tuple(item.id for item in root.observations),
                    risk_assessment_id=root.risk_assessment_id,
                    task_id=root.task_id,
                )
                requested = RequestedHandoff(
                    target_capability="planning.revise",
                    objective=self.handoff.brief.objective,
                    typed_input=request.model_dump(mode="json"),
                )
            else:
                explanation = explanation.model_copy(update={"replan_requested": False})
        output = RiskInvestigationOutput(
            **root.model_dump(),
            explanation=explanation,
            fallback=fallback,
            upstream_findings=findings,
        )
        return GoalDirectedAgentResult(
            **self.result_metadata(),
            status=AgentRunStatus.COMPLETED,
            resolved_action="risk.explain",
            typed_output=output.model_dump(mode="json"),
            evidence=tuple(
                ContextReference(
                    reference_id=uuid5(self.run_id, f"risk-context:{task}"),
                    organization_id=self.handoff.actor.organization_id,
                    resource_type="RISK_CONTEXT",
                    resource_id=task,
                    version=self.contexts[task].task_version,
                    fingerprint=self.contexts[task].fingerprint,
                    observed_at=datetime.now(UTC),
                )
                for task in task_ids
            ),
            requested_handoff=requested,
            stop_reason="STORED_RATIONALE_FALLBACK" if fallback else "COMPLETED",
            verifier_results=(
                VerifierResult(verifier_id="risk_grounding", verifier_version="1.0.0", passed=True),
            ),
        )

    def result_metadata(self) -> _ResultMetadata:
        return {
            "agent_id": AgentId.RISK,
            "agent_version": self.manifest.agent.version,
            "model_attempts_used": self.attempts,
            "iterations_used": self.attempts,
            "tool_calls_used": self.calls,
        }

    def clarify(self) -> GoalDirectedAgentResult:
        return GoalDirectedAgentResult(
            **self.result_metadata(),
            status=AgentRunStatus.AWAITING_INPUT,
            interaction_outcome=InteractionOutcome.NEEDS_INPUT,
            typed_output={
                "question": (
                    "Bạn muốn xem rủi ro của công việc nào?"
                    if self.handoff.locale == "vi"
                    else "Which Task should I assess?"
                )
            },
            stop_reason="RISK_TASK_REQUIRED",
        )

    def failed(self, code: str) -> GoalDirectedAgentResult:
        return GoalDirectedAgentResult(
            **self.result_metadata(),
            status=AgentRunStatus.FAILED,
            typed_output={"fallback": "manual_risk"},
            stop_reason=code,
            safe_error_code="RISK_CONTEXT_UNAVAILABLE",
        )
