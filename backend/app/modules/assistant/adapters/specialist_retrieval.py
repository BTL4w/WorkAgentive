"""Planning's scoped entry point to the existing public Retrieval workflow."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from uuid import NAMESPACE_URL, UUID, uuid5

from app.modules.assistant.adapters.execution_recorder import PostgreSQLExecutionRecorder
from app.modules.assistant.adapters.retrieval_runtime import RetrievalRuntime
from app.modules.assistant.domain.session import SessionError
from app.modules.retrieval.domain.models import RetrievalPolicyError
from work_management_ai.agents.orchestrator.contracts import (
    ActorContextResolverPort,
    PublicSearchIntent,
)
from work_management_ai.agents.orchestrator.retrieval_projection import project_retrieval_answer
from work_management_ai.agents.retrieve.contracts import (
    GroundedSummary,
    RetrieveOutcome,
    RetrieveOutput,
)
from work_management_ai.agents.retrieve.evaluators.grounding import verify_grounded_summary
from work_management_ai.agents.retrieve.evidence import EvidencePack, source_token_bound
from work_management_ai.agents.retrieve.harness import RetrieveHarness
from work_management_ai.agents.retrieve.versions import RETRIEVE_TOOL_LOOP_MANIFESTS
from work_management_ai.model_gateway.contracts import ModelGateway
from work_management_ai.model_gateway.tool_contracts import NativeToolGateway
from work_management_ai.runtime.activation import ActivationContext, capability_enabled
from work_management_ai.runtime.contracts import (
    AgentHandoff,
    AgentHandoffV2,
    AgentId,
    AgentResult,
    AgentRunStatus,
    DelegationBrief,
    GoalDirectedAgentResult,
    SourceTurnTextPort,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.runtime.run_budget import (
    BudgetError,
    current_candidate_budget,
    specialist_tool_budget,
)
from work_management_ai.runtime.specialist_retrieval import (
    PLANNING_RESEARCH_MANIFESTS,
    RetrieveEvidenceRequest,
    SpecialistEvidenceResult,
    specialist_evidence_budget,
    specialist_evidence_input,
    specialist_retrieve_version,
    validate_specialist_evidence_input,
)
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope, ToolLoopUsage


@runtime_checkable
class _ChildBudgetReader(Protocol):
    async def child_available(
        self, scope: RunScope, *, lease: RunLease, allocation_id: UUID, interval_id: UUID
    ) -> ToolLoopUsage: ...


def _child_key(caller: AgentHandoffV2) -> str:
    run_id = uuid5(NAMESPACE_URL, f"agent-run:{caller.idempotency_key}")
    return f"specialist-retrieve:{run_id}"


@dataclass(frozen=True, slots=True)
class _BudgetedReads:
    runtime: RetrievalRuntime

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        operation = uuid5(request.agent_run_id, f"specialist-read:{request.call_id}")
        async with specialist_tool_budget(request.actor, operation_id=operation):
            return await self.runtime.execute(request)


@dataclass(frozen=True, slots=True)
class PlanningSpecialistRetrieval:
    runtime: RetrievalRuntime
    recorder: PostgreSQLExecutionRecorder
    actors: ActorContextResolverPort
    source: SourceTurnTextPort
    model: ModelGateway
    scope: RunScope
    activation: ActivationContext | None
    native: NativeToolGateway | None = None

    def _bound_to_caller(self, handoff: AgentHandoffV2) -> bool:
        binding = current_candidate_budget()
        return (
            handoff.target_agent_id is AgentId.PLANNING
            and handoff.target_agent_version in PLANNING_RESEARCH_MANIFESTS
            and handoff.orchestration_run_id == self.scope.orchestration_run_id
            and handoff.source_turn_ref == self.scope.turn_id
            and handoff.actor.organization_id == self.scope.organization_id
            and handoff.actor.membership_id == self.scope.membership_id
            and binding is not None
            and binding.scope == self.scope
            and binding.allocation_id is not None
            and capability_enabled("retrieval.search_web", self.activation)
        )

    async def available(self, handoff: AgentHandoffV2) -> bool:
        binding = current_candidate_budget()
        if (
            not self._bound_to_caller(handoff)
            or binding is None
            or binding.allocation_id is None
            or not isinstance(binding.store, _ChildBudgetReader)
        ):
            return False
        try:
            actor = await self.actors.resolve(handoff.actor)
            if (
                not actor.is_active
                or actor.role not in {"ADMIN", "MANAGER"}
                or actor.organization_id != self.scope.organization_id
                or actor.membership_id != self.scope.membership_id
            ):
                return False
            allowance = await binding.store.child_available(
                self.scope,
                lease=binding.lease,
                allocation_id=binding.allocation_id,
                interval_id=binding.interval_id,
            )
        except (BudgetError, SessionError, ValueError):
            return False
        if allowance.total_model_requests < 2 or allowance.total_tool_calls < 1:
            return False
        version = specialist_retrieve_version(handoff.target_agent_version)
        budget = specialist_evidence_budget(version)
        draft_slots = int(version in RETRIEVE_TOOL_LOOP_MANIFESTS)
        if (
            (version not in RETRIEVE_TOOL_LOOP_MANIFESTS or self.native is not None)
            and allowance.total_tool_calls >= 1 + budget.max_tool_calls + draft_slots
            and allowance.total_model_requests >= 2 + budget.max_model_attempts + draft_slots
        ):
            return True
        replay = await self.recorder.lookup_agent_run(_child_key(handoff))
        return replay is not None and replay.status is AgentRunStatus.COMPLETED

    async def retrieve_evidence(
        self, handoff: AgentHandoffV2, request: RetrieveEvidenceRequest
    ) -> SpecialistEvidenceResult:
        if not self._bound_to_caller(handoff):
            return SpecialistEvidenceResult(status="UNAVAILABLE")
        try:
            original = await self.source.read(handoff)
            value = specialist_evidence_input(request.public_topic, handoff.locale)
            validate_specialist_evidence_input(value, original)
            await self.runtime.validate_public_intent(
                PublicSearchIntent(
                    search_queries=value.search_queries,
                    requirements=value.requirements,
                    answer_mode="EVIDENCE_ONLY",
                ).model_dump(mode="json"),
                original,
                handoff.actor,
            )
        except RetrievalPolicyError as error:
            status = "SCOPE_REQUIRED" if str(error).startswith("PUBLIC_QUERY_") else "UNAVAILABLE"
            return SpecialistEvidenceResult(status=status)
        except ValueError:
            return SpecialistEvidenceResult(status="SCOPE_REQUIRED")

        key = _child_key(handoff)
        version = specialist_retrieve_version(handoff.target_agent_version)
        budget = specialist_evidence_budget(version)
        draft_slots = int(version in RETRIEVE_TOOL_LOOP_MANIFESTS)
        parent_id = uuid5(NAMESPACE_URL, f"agent-run:{handoff.idempotency_key}")
        child = (
            handoff.model_copy(
                update={
                    "parent_agent_run_id": parent_id,
                    "target_agent_id": AgentId.RETRIEVE,
                    "target_agent_version": version,
                    "brief": DelegationBrief(
                        objective=value.query, expected_result="Public evidence"
                    ),
                    "context_references": (),
                    "budget": budget,
                    "step_id": "retrieve_evidence",
                    "idempotency_key": key,
                }
            )
            if version in RETRIEVE_TOOL_LOOP_MANIFESTS
            else AgentHandoff(
                orchestration_run_id=handoff.orchestration_run_id,
                parent_agent_run_id=parent_id,
                target_agent_id=AgentId.RETRIEVE,
                target_agent_version=version,
                capability="retrieval.search_web",
                objective="Retrieve public evidence for the current Planning decision",
                typed_input=value.model_dump(mode="json"),
                context_references=(),
                actor=handoff.actor,
                budget=budget,
                step_id="retrieve_evidence",
                idempotency_key=key,
            )
        )
        try:
            # An existing immutable receipt is eligible for replay even when the original
            # lookup charged the remaining read allowance. It still passes recorder scope checks.
            existing = await self.recorder.lookup_agent_run(key)
            if existing is None:
                binding = current_candidate_budget()
                assert binding is not None and binding.allocation_id is not None
                if not isinstance(binding.store, _ChildBudgetReader):
                    return SpecialistEvidenceResult(status="UNAVAILABLE")
                allowance = await binding.store.child_available(
                    self.scope,
                    lease=binding.lease,
                    allocation_id=binding.allocation_id,
                    interval_id=binding.interval_id,
                )
                if (
                    allowance.total_tool_calls < 1 + budget.max_tool_calls + draft_slots
                    or allowance.total_model_requests < 1 + budget.max_model_attempts + draft_slots
                    or (version in RETRIEVE_TOOL_LOOP_MANIFESTS and self.native is None)
                ):
                    return SpecialistEvidenceResult(status="UNAVAILABLE")
            recorded = await self.recorder.start_specialist_retrieval(handoff, child)
            if recorded.existing:
                if recorded.replayed_result is None:
                    # An unfinished call can have unknown egress effects.
                    return SpecialistEvidenceResult(status="UNAVAILABLE")
                return self._result(recorded.id, recorded.replayed_result)
            result = await RetrieveHarness(
                model_gateway=self.model,
                native_gateway=self.native,
                tool_executor=_BudgetedReads(self.runtime),
                usage_port=await self.runtime.usage(child),
                actor_resolver=self.actors,
                activation=self.activation,
            ).run(
                child,
                evidence_topic=value.query if version in RETRIEVE_TOOL_LOOP_MANIFESTS else None,
            )
            if isinstance(result, GoalDirectedAgentResult):
                result = await self.recorder.finish_goal_agent_run(recorded.id, result)
            else:
                await self.recorder.finish_agent_run(recorded.id, result)
            return self._result(recorded.id, result)
        except (BudgetError, SessionError, ValueError):
            return SpecialistEvidenceResult(status="UNAVAILABLE")
        except RuntimeError as error:
            if str(error) == "AGENT_HANDOFF_SCOPE_MISMATCH":
                return SpecialistEvidenceResult(status="UNAVAILABLE")
            raise

    @staticmethod
    def _result(run_id: UUID, result: AgentResult) -> SpecialistEvidenceResult:
        if result.status is not AgentRunStatus.COMPLETED or not result.typed_output:
            return SpecialistEvidenceResult(
                status="UNAVAILABLE",
                tool_calls_used=result.tool_calls_used,
                model_attempts_used=result.model_attempts_used,
            )
        output = RetrieveOutput.model_validate(result.typed_output)
        calls = result.tool_calls_used
        if output.outcome is RetrieveOutcome.NOT_FOUND:
            return SpecialistEvidenceResult(
                status="NOT_FOUND",
                limitations=output.limitations,
                tool_calls_used=calls,
                model_attempts_used=result.model_attempts_used,
            )
        if (
            output.outcome not in {RetrieveOutcome.EVIDENCE_READY, RetrieveOutcome.PARTIAL}
            or not output.evidence
        ):
            return SpecialistEvidenceResult(
                status="UNAVAILABLE",
                limitations=output.limitations,
                tool_calls_used=calls,
                model_attempts_used=result.model_attempts_used,
            )
        return SpecialistEvidenceResult(
            status="READY",
            run_id=run_id,
            evidence=result.evidence,
            sources=output.evidence,
            limitations=output.limitations,
            tool_calls_used=calls,
            model_attempts_used=result.model_attempts_used,
        )

    async def publish(
        self,
        handoff: AgentHandoffV2,
        result: SpecialistEvidenceResult,
        summary: GroundedSummary | None,
    ) -> None:
        if not self._bound_to_caller(handoff) or result.status != "READY":
            raise ValueError("RETRIEVAL_PUBLICATION_UNAVAILABLE")
        record = await self.recorder.lookup_agent_run(_child_key(handoff))
        if record is None or record.replayed_result is None or record.id != result.run_id:
            raise ValueError("RETRIEVAL_PUBLICATION_UNAVAILABLE")
        if self._result(record.id, record.replayed_result) != result:
            raise ValueError("RETRIEVAL_SOURCE_UNAVAILABLE")
        output = RetrieveOutput.model_validate(record.replayed_result.typed_output)
        if summary is not None:
            pack = EvidencePack(output.evidence, source_token_bound(output.evidence))
            if not verify_grounded_summary(summary, pack).passed:
                raise ValueError("RETRIEVAL_CITATION_INVALID")
            outcome = (
                RetrieveOutcome.ANSWER_READY
                if output.outcome is RetrieveOutcome.EVIDENCE_READY
                and not any(item.required and item.state != "COMPLETE" for item in output.coverage)
                else RetrieveOutcome.PARTIAL
            )
            output = RetrieveOutput.model_validate(
                {**output.model_dump(), "summary": summary, "outcome": outcome}
            )
        block = project_retrieval_answer(output, context_run_id=record.id)
        try:
            await self.recorder.append_specialist_retrieval_blocks(
                self.scope.conversation_id,
                self.scope.turn_id,
                (block,),
                f"planning-research:{record.id}",
            )
        except RuntimeError as error:
            if str(error) == "ASSISTANT_RETRIEVAL_PROJECTION_REQUIRED":
                raise ValueError("RETRIEVAL_PUBLICATION_UNAVAILABLE") from None
            raise
