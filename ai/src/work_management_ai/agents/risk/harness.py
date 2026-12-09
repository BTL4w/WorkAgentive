"""One model attempt between authorized read and exact-context revalidation."""

import asyncio
import json
from datetime import UTC, datetime
from typing import cast
from uuid import NAMESPACE_URL, UUID, uuid5

from work_management_ai.agents.orchestrator.contracts import ActorContextResolverPort
from work_management_ai.agents.risk.contracts import (
    RiskExplanationInput,
    RiskExplanationSelection,
    RiskQuestion,
    RiskReplanRequest,
    RiskTaskChoice,
)
from work_management_ai.agents.risk.evaluators.grounding import (
    ground_explanation,
    stored_explanation,
)
from work_management_ai.agents.risk.prompts.system_v1 import SYSTEM_V1
from work_management_ai.agents.risk.tool_loop import (
    RISK_TOOL_LOOP_MANIFEST,
    RISK_TOOL_LOOP_VERSION,
    RiskInvestigation,
)
from work_management_ai.agents.risk.workflows.graph import RiskGraph, RiskState
from work_management_ai.agents.shared import agent_system_prompt
from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    ModelMessage,
    ModelRequestLimits,
    StructuredModelRequest,
)
from work_management_ai.model_gateway.errors import ModelGatewayError
from work_management_ai.model_gateway.tool_contracts import NativeToolGateway
from work_management_ai.runtime.contracts import (
    AgentHandoff,
    AgentHandoffV2,
    AgentId,
    AgentResult,
    AgentRunStatus,
    ContextReference,
    GoalActionAccessPort,
    GoalDirectedAgentResult,
    InteractionOutcome,
    JsonValue,
    RequestedHandoff,
    RiskLevel,
    ToolExecutionRequest,
    ToolExecutorPort,
    VerifierResult,
)
from work_management_ai.runtime.manifests import (
    AgentManifest,
    GoalDirectedAgentManifest,
    load_yaml_resource,
)
from work_management_ai.runtime.policy_guard import PolicyGuard
from work_management_ai.runtime.skill_bundle import (
    load_packaged_skill_manifest,
    read_skill_instructions,
)


class _RiskTaskRequired(ValueError):
    pass


def _skill_instructions(references: tuple[str, ...]) -> str:
    instructions: list[str] = []
    for ref in references:
        package = f"work_management_ai.skills.{ref.split('@')[0]}"
        skill = load_packaged_skill_manifest(package)
        instructions.append(read_skill_instructions(package, skill))
    return "\n".join(instructions)


class RiskHarness:
    def __init__(
        self,
        *,
        model_gateway: ModelGateway,
        tool_executor: ToolExecutorPort,
        actor_resolver: ActorContextResolverPort,
        goal_access: GoalActionAccessPort | None = None,
        native_gateway: NativeToolGateway | None = None,
    ):
        self.gateway = model_gateway
        self.tools = tool_executor
        self.actors = actor_resolver
        self.goal_access = goal_access
        self.native_gateway = native_gateway
        self.manifest = load_yaml_resource(
            "work_management_ai.agents.risk", "agent.yaml", AgentManifest
        )
        self.goal_manifest = load_yaml_resource(
            "work_management_ai.agents.risk", "agent.v2.yaml", GoalDirectedAgentManifest
        )

    async def run(self, handoff: AgentHandoff | AgentHandoffV2) -> AgentResult:
        if (
            isinstance(handoff, AgentHandoffV2)
            and handoff.target_agent_version == RISK_TOOL_LOOP_VERSION
        ):
            manifest = load_yaml_resource(
                "work_management_ai.agents.risk", RISK_TOOL_LOOP_MANIFEST, GoalDirectedAgentManifest
            )
            return await RiskInvestigation(
                handoff,
                manifest,
                self.tools,
                self.actors,
                self.goal_access,
                _skill_instructions(manifest.allowed_skills),
            ).run(self.native_gateway)
        runner = _RiskRun(self, handoff)
        state = RiskState()
        result = await self._run(runner, state)
        if isinstance(handoff, AgentHandoffV2):
            return GoalDirectedAgentResult.model_validate(
                {
                    **result.model_dump(),
                    "agent_version": self.goal_manifest.agent.version,
                    "resolved_action": "risk.explain" if state.context is not None else None,
                }
            )
        return result

    async def _run(self, runner: "_RiskRun", state: RiskState) -> AgentResult:
        handoff = runner.handoff
        try:
            async with asyncio.timeout(min(90, handoff.budget.timeout_seconds)):
                await RiskGraph().run(runner, state, handoff.budget.max_iterations)
            context, explanation = state.context, state.explanation
            if context is None or explanation is None:
                raise ValueError("RISK_CONTEXT_REQUIRED")
            replan = RiskReplanRequest(
                fingerprint=context.fingerprint,
                affected_week_ids=context.affected_week_ids,
                observation_ids=tuple(o.id for o in context.observations),
                risk_assessment_id=context.risk_assessment_id,
                task_id=context.task_id,
            )
            requested = (
                RequestedHandoff(
                    target_capability="planning.revise",
                    objective=runner.value.question,
                    typed_input=cast(dict[str, JsonValue], replan.model_dump(mode="json")),
                )
                if explanation.replan_requested and context.scope == "MANAGER"
                else None
            )
            if context.scope != "MANAGER" and explanation.replan_requested:
                explanation = explanation.model_copy(update={"replan_requested": False})
            output = {
                **context.model_dump(mode="json"),
                "explanation": explanation.model_dump(mode="json"),
                "fallback": state.fallback,
            }
            evidence = ()
            if isinstance(handoff, AgentHandoffV2):
                evidence = (
                    ContextReference(
                        reference_id=uuid5(
                            NAMESPACE_URL, f"{handoff.idempotency_key}:risk-context"
                        ),
                        organization_id=handoff.actor.organization_id,
                        resource_type="RISK_CONTEXT",
                        resource_id=context.task_id,
                        version=context.task_version,
                        fingerprint=context.fingerprint,
                        observed_at=datetime.now(UTC),
                    ),
                )
            return AgentResult(
                agent_id=AgentId.RISK,
                agent_version="1.0.0",
                status=AgentRunStatus.COMPLETED,
                typed_output=cast(dict[str, JsonValue], output),
                evidence=evidence,
                requested_handoff=requested,
                iterations_used=state.iterations,
                tool_calls_used=state.tools,
                model_attempts_used=state.attempts,
                stop_reason="STORED_RATIONALE_FALLBACK" if state.fallback else "COMPLETED",
                verifier_results=(
                    VerifierResult(
                        verifier_id="risk_grounding", verifier_version="1.0.0", passed=True
                    ),
                ),
            )
        except _RiskTaskRequired:
            return AgentResult(
                agent_id=AgentId.RISK,
                agent_version=self.goal_manifest.agent.version,
                status=AgentRunStatus.AWAITING_INPUT,
                interaction_outcome=InteractionOutcome.NEEDS_INPUT,
                typed_output={
                    "question": (
                        "Bạn muốn xem rủi ro của công việc nào?"
                        if isinstance(handoff, AgentHandoffV2) and handoff.locale == "vi"
                        else "Which Task should I assess?"
                    )
                },
                iterations_used=state.iterations,
                tool_calls_used=state.tools,
                stop_reason="RISK_TASK_REQUIRED",
            )
        except Exception:
            return AgentResult(
                agent_id=AgentId.RISK,
                agent_version="1.0.0",
                status=AgentRunStatus.FAILED,
                typed_output={"fallback": "manual_risk"},
                iterations_used=state.iterations,
                tool_calls_used=state.tools,
                model_attempts_used=state.attempts,
                stop_reason="RISK_CONTEXT_UNAVAILABLE",
                safe_error_code="RISK_CONTEXT_UNAVAILABLE",
            )


class _RiskRun:
    def __init__(self, harness: RiskHarness, handoff: AgentHandoff | AgentHandoffV2):
        self.harness, self.handoff = harness, handoff
        self.value = RiskQuestion(task_reference="unresolved", locale="en", question="unresolved")
        self.instructions = ""
        self.task: ContextReference | None = None

    async def authorize_goal(self, handoff: AgentHandoffV2) -> None:
        actor = await self.harness.actors.resolve(handoff.actor)
        PolicyGuard().authorize_goal_action(
            current_actor=actor,
            handoff=handoff,
            manifest=self.harness.goal_manifest,
            resolved_action="risk.explain",
            action_risk=RiskLevel.READ_ONLY,
            requested_skill_ids=self.harness.goal_manifest.allowed_skills,
            requested_tool_ids=("risk.read@1",),
        )
        if any(ref.organization_id != actor.organization_id for ref in handoff.context_references):
            raise ValueError("RISK_CONTEXT_TENANT")
        if handoff.context_references:
            if self.harness.goal_access is None:
                raise ValueError("RISK_CONTEXT_UNAVAILABLE")
            await self.harness.goal_access.verify(handoff)

    async def read(self, state: RiskState, expected: str | None = None) -> RiskExplanationInput:
        if state.tools >= self.handoff.budget.max_tool_calls:
            raise ValueError("RISK_TOOL_BUDGET")
        if isinstance(self.handoff, AgentHandoffV2):
            await self.authorize_goal(self.handoff)
        state.tools += 1
        result = await self.harness.tools.execute(
            ToolExecutionRequest(
                agent_run_id=uuid5(NAMESPACE_URL, f"agent-run:{self.handoff.idempotency_key}"),
                tool_id="risk.read",
                tool_version="1.0.0",
                call_id=f"{self.handoff.step_id}:read:{state.tools}",
                actor=self.handoff.actor,
                typed_input={
                    "task_reference": str(state.context.task_id)
                    if isinstance(self.handoff, AgentHandoffV2) and state.context is not None
                    else self.value.task_reference,
                    "expected_fingerprint": expected,
                },
                idempotency_key=f"{self.handoff.idempotency_key}:read:{state.tools}",
            )
        )
        if result.status != "SUCCEEDED":
            if (
                isinstance(self.handoff, AgentHandoffV2)
                and self.task is None
                and state.context is None
                and result.safe_error_code == "TASK_AMBIGUOUS_OR_NOT_FOUND"
            ):
                raise _RiskTaskRequired
            raise ValueError("RISK_READ_DENIED")
        facts = RiskExplanationInput.model_validate(result.typed_output)
        if self.task is not None and (
            facts.task_id != self.task.resource_id or facts.task_version != self.task.version
        ):
            raise ValueError("RISK_CONTEXT_CHANGED")
        return facts

    async def resolve_task_title(self, handoff: AgentHandoffV2, state: RiskState) -> str:
        budget = handoff.budget
        if state.attempts >= budget.max_model_attempts or not budget.max_output_tokens:
            raise _RiskTaskRequired
        objective = handoff.brief.objective
        state.attempts += 1
        try:
            result = await self.harness.gateway.generate_structured(
                StructuredModelRequest(
                    invocation_key=f"risk.{handoff.locale}.resolve_task",
                    messages=(
                        ModelMessage(
                            role="system",
                            content=agent_system_prompt(
                                "Extract the title of the single Task whose risk is requested. "
                                "Return the task title, without surrounding quotes. "
                                "Use null if it is missing, is ambiguous, or is only an ID."
                            ),
                        ),
                        ModelMessage(role="user", content=objective),
                    ),
                    output_schema=RiskTaskChoice,
                    timeout_seconds=min(30, budget.timeout_seconds),
                    max_output_tokens=min(200, budget.max_output_tokens),
                    limits=ModelRequestLimits(
                        max_text_bytes=budget.max_input_tokens,
                        max_output_tokens=budget.max_output_tokens,
                    ),
                )
            )
        except ModelGatewayError as error:
            raise _RiskTaskRequired from error
        title = result.parsed.task_title
        if not title or not title.strip():
            raise _RiskTaskRequired
        try:
            UUID(title)
        except ValueError:
            return title
        raise _RiskTaskRequired

    async def execute_node(self, node: str, state: RiskState) -> None:
        if node == "authorize":
            if isinstance(self.handoff, AgentHandoffV2):
                await self.authorize_goal(self.handoff)
                tasks = [
                    ref
                    for ref in self.handoff.context_references
                    if ref.resource_type.casefold() == "task"
                ]
                if len(tasks) > 1 or (tasks and tasks[0].version is None):
                    raise _RiskTaskRequired
                self.task = tasks[0] if tasks else None
                self.value = RiskQuestion(
                    task_reference=str(self.task.resource_id)
                    if self.task is not None
                    else await self.resolve_task_title(self.handoff, state),
                    locale=self.handoff.locale,
                    question=self.handoff.brief.objective,
                )
                allowed_skills = self.harness.goal_manifest.allowed_skills
            else:
                actor = await self.harness.actors.resolve(self.handoff.actor)
                PolicyGuard().authorize_handoff(
                    current_actor=actor,
                    parent_agent_id=AgentId.ORCHESTRATOR,
                    handoff=self.handoff,
                    manifest=self.harness.manifest,
                    requested_tool_ids=("risk.read@1",),
                    requested_skill_ids=self.harness.manifest.allowed_skills,
                )
                if any(
                    r.organization_id != actor.organization_id
                    for r in self.handoff.context_references
                ):
                    raise ValueError("RISK_CONTEXT_TENANT")
                self.value = RiskQuestion.model_validate(self.handoff.typed_input)
                allowed_skills = self.harness.manifest.allowed_skills
            self.instructions = _skill_instructions(allowed_skills)
        elif node == "read":
            state.context = await self.read(state)
        elif node == "explain":
            context = state.context
            if context is None:
                raise ValueError("RISK_CONTEXT_REQUIRED")
            try:
                if state.attempts >= self.handoff.budget.max_model_attempts:
                    raise ValueError("RISK_MODEL_BUDGET")
                content = json.dumps(
                    {
                        "question": self.value.question,
                        "locale": self.value.locale,
                        "context": context.model_dump(mode="json"),
                    },
                    ensure_ascii=False,
                )
                system = SYSTEM_V1 + "\n\n## Skill instructions\n" + self.instructions
                # UTF-8 bytes bound conservatively bounds token count for text.
                input_bound = (
                    len(content.encode())
                    + len(system.encode())
                    + len(json.dumps(RiskExplanationSelection.model_json_schema()).encode())
                    + 1024
                )
                if input_bound > self.handoff.budget.max_input_tokens:
                    raise ValueError("RISK_INPUT_BUDGET")
                state.attempts += 1
                response = await self.harness.gateway.generate_structured(
                    StructuredModelRequest(
                        invocation_key=f"risk.{self.value.locale}.explain",
                        messages=(
                            ModelMessage(role="system", content=agent_system_prompt(system)),
                            ModelMessage(role="user", content=content),
                        ),
                        output_schema=RiskExplanationSelection,
                        timeout_seconds=min(60, self.handoff.budget.timeout_seconds),
                        max_output_tokens=self.handoff.budget.max_output_tokens,
                    )
                )
                state.explanation = ground_explanation(context, response.parsed)
            except Exception:
                state.fallback = True
                state.explanation = stored_explanation(context)
        elif node == "revalidate":
            if state.context is None:
                raise ValueError("RISK_CONTEXT_REQUIRED")
            current = await self.read(state, state.context.fingerprint)
            if current != state.context:
                raise ValueError("RISK_CONTEXT_CHANGED")
