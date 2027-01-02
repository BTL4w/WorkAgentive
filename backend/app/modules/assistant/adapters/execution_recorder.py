"""Reusable durable step/checkpoint recording with separate chat and typed sinks."""

from dataclasses import replace
from typing import Any, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from app.modules.assistant.adapters.retrieval_tools import reject_retrieval_result
from app.modules.assistant.adapters.skill_policy import read_snapshot
from app.modules.assistant.application.driver_admission import SkillRelease
from app.modules.assistant.application.ports import (
    AssistantRepository,
    AssistantTransaction,
    AssistantTransactionFactory,
)
from app.modules.assistant.domain.models import (
    AgentCheckpoint,
    AgentHandoffRecord,
    AgentRun,
    AssistantJob,
    OrchestrationRunStatus,
)
from app.modules.assistant.domain.models import AgentRunStatus as DomainAgentRunStatus
from app.modules.identity.domain.auth import AuthenticatedActor
from work_management_ai.agents.orchestrator.contracts import OrchestratorOutput
from work_management_ai.agents.orchestrator.tool_loop_contracts import OrchestratorOutputV2
from work_management_ai.agents.retrieve.contracts import RetrieveInput
from work_management_ai.agents.retrieve.prompts.system_v1 import (
    PROMPT_VERSION as RETRIEVE_PROMPT_VERSION,
)
from work_management_ai.agents.retrieve.prompts.system_v1 import TOOL_LOOP_INVOCATION_KEY
from work_management_ai.agents.retrieve.versions import RETRIEVE_TOOL_LOOP_MANIFESTS
from work_management_ai.runtime.activation import ActivationContext
from work_management_ai.runtime.agent_registry import AgentRegistry, RegisteredToolLoopAgent
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentHandoff,
    AgentHandoffV2,
    AgentId,
    AgentResult,
    AgentRunStatus,
    GoalDirectedAgentResult,
    ResponseBlock,
)
from work_management_ai.runtime.execution_engine import (
    ExecutionCheckpoint,
    ExecutionRecorderPort,
    RecordedAgentRun,
)
from work_management_ai.runtime.session_history import HistoryDiagnostics
from work_management_ai.runtime.specialist_retrieval import (
    PLANNING_RESEARCH_MANIFESTS,
    RetrieveEvidenceRequest,
    specialist_evidence_budget,
    specialist_evidence_input,
    specialist_retrieve_version,
)
from work_management_ai.runtime.tool_loop_contracts import RunScope
from work_management_ai.runtime.triggers import ChatTurnTrigger, ExecutionScope

GOAL_HANDOFF_CAPABILITY = "orchestration.goal"


class RetrievalResultRevalidator(Protocol):
    async def revalidate_agent_result(
        self, run_id: UUID, reference: ActorReference, result: AgentResult
    ) -> AgentResult: ...


class PostgreSQLExecutionRecorder(ExecutionRecorderPort):
    """Persist exact step identities using one short transaction per boundary."""

    def __init__(
        self,
        *,
        transaction_factory: AssistantTransactionFactory,
        registry: AgentRegistry,
        job: AssistantJob | None = None,
        scope: ExecutionScope | None = None,
        block_projector: Any = None,
        actor: AuthenticatedActor | None = None,
        retrieval_replay_validator: RetrievalResultRevalidator | None = None,
        activation: ActivationContext | None = None,
        candidate: RegisteredToolLoopAgent | None = None,
        skill_release: SkillRelease | None = None,
    ) -> None:
        self._skill_release = skill_release
        self._activation = activation
        self._candidate = candidate
        self._transactions = transaction_factory
        self._registry = registry
        self._job = job
        self._report_chat_active = False
        self._retrieval_active = False
        self._retrieval_replay_validator = retrieval_replay_validator
        if scope is None:
            if job is None:
                raise ValueError("EXECUTION_SCOPE_REQUIRED")
            scope = ExecutionScope(
                organization_id=job.organization_id,
                actor_membership_id=job.requester_membership_id,
                orchestration_run_id=job.orchestration_run_id,
                trigger=ChatTurnTrigger(turn_id=job.turn_id),
            )
        elif job is not None:
            raise ValueError("EXECUTION_SCOPE_EXCLUSIVE")
        if (skill_release is not None or not isinstance(scope.trigger, ChatTurnTrigger)) and (
            actor is None
            or actor.organization_id != scope.organization_id
            or actor.membership_id != scope.actor_membership_id
        ):
            raise ValueError("EXECUTION_ACTOR_SCOPE_MISMATCH")
        self._scope = scope
        self._identity = scope.identity
        self._history: HistoryDiagnostics | None = None

        self._context: AuthenticatedActor | UUID = (
            actor
            if actor is not None
            and (skill_release is not None or not isinstance(scope.trigger, ChatTurnTrigger))
            else scope.organization_id
        )
        self._block_projector = block_projector
        self._actor = actor

    def observe_history(self, scope: RunScope, report: HistoryDiagnostics) -> None:
        if (
            scope.organization_id != self._scope.organization_id
            or scope.membership_id != self._scope.actor_membership_id
            or scope.orchestration_run_id != self._scope.orchestration_run_id
            or scope.turn_id != self._identity
            or self._job is None
            or scope.conversation_id != self._job.conversation_id
        ):
            raise RuntimeError("ORCHESTRATOR_AGENT_RUN_SCOPE_MISMATCH")
        self._history = report

    async def check_claim(self, repository: AssistantRepository) -> None:
        await repository.load_orchestration_checkpoint(
            organization_id=self._scope.organization_id,
            orchestration_run_id=self._scope.orchestration_run_id,
        )
        if (self._report_chat_active or self._candidate is not None) and self._job is not None:
            await repository.assert_job_claim(job=self._job)
        if self._retrieval_active:
            if (
                self._job is None
                or self._job.requester_membership_id != self._scope.actor_membership_id
            ):
                raise ValueError("RETRIEVAL_JOB_CLAIM_REQUIRED")
            await repository.assert_job_claim(job=self._job)

    async def _check_trial(self, transaction: AssistantTransaction) -> None:
        # A committed child can be replayed without entering its Specialist harness.
        if self._skill_release is not None:
            assert self._actor is not None
            policy = await read_snapshot(transaction.session, self._actor, lock=True)
            self._skill_release.check_policy(self._actor, policy)

    async def _revalidate_retrieval(self, run_id: UUID, result: AgentResult) -> AgentResult:
        if self._retrieval_replay_validator is not None:
            return await self._retrieval_replay_validator.revalidate_agent_result(
                run_id,
                ActorReference(
                    organization_id=self._scope.organization_id,
                    membership_id=self._scope.actor_membership_id,
                ),
                result,
            )
        return reject_retrieval_result(result, "RETRIEVAL_REVALIDATION_REQUIRED")

    async def ensure_orchestrator_run(self) -> UUID:
        run_id = uuid5(NAMESPACE_URL, f"orchestrator:{self._identity}")
        async with self._transactions(self._context) as transaction:
            await self.check_claim(transaction.repository)
            existing = await transaction.repository.get_agent_run(
                organization_id=self._scope.organization_id, run_id=run_id
            )
            if existing is None:
                registered = self._candidate or self._registry.resolve(
                    AgentId.ORCHESTRATOR, "1.0.0"
                )
                run = AgentRun.create(
                    id=run_id,
                    organization_id=self._scope.organization_id,
                    orchestration_run_id=self._scope.orchestration_run_id,
                    agent_id=AgentId.ORCHESTRATOR.value,
                    agent_version=registered.manifest.agent.version,
                    manifest_fingerprint=registered.fingerprint,
                    capability="orchestration.delegate",
                    typed_input=self._scope.trigger.model_dump(mode="json"),
                    budget=registered.manifest.runtime.model_dump(mode="json"),
                ).mark_running()
                await transaction.repository.append_agent_run(run=run)
            elif self._candidate is not None and (
                existing.agent_version != self._candidate.manifest.agent.version
                or existing.manifest_fingerprint != self._candidate.fingerprint
                or existing.orchestration_run_id != self._scope.orchestration_run_id
            ):
                raise RuntimeError("ORCHESTRATOR_ROOT_PIN_MISMATCH")
            elif existing.status in {
                DomainAgentRunStatus.AWAITING_INPUT,
                DomainAgentRunStatus.AWAITING_HUMAN,
            }:
                await transaction.repository.resume_agent_run(run=existing.resume())
            await transaction.commit()
        return run_id

    async def finish_orchestrator_run(
        self, run_id: UUID, output: OrchestratorOutput | OrchestratorOutputV2
    ) -> None:
        stored_output = output.model_dump(mode="json")
        if self._block_projector is not None and self._actor is not None:
            prepare = getattr(self._block_projector, "prepare_for_storage", None)
            if prepare is not None:
                stored_output = await prepare(self._actor, stored_output)
        async with self._transactions(self._context) as transaction:
            await self.record_orchestrator_output(
                transaction.repository, run_id, output, stored_output
            )
            await transaction.commit()

    async def record_orchestrator_output(
        self,
        repository: AssistantRepository,
        run_id: UUID,
        output: OrchestratorOutput | OrchestratorOutputV2,
        stored_output: dict[str, Any],
    ) -> None:
        if run_id != uuid5(NAMESPACE_URL, f"orchestrator:{self._identity}"):
            raise RuntimeError("ORCHESTRATOR_AGENT_RUN_SCOPE_MISMATCH")
        await self.check_claim(repository)
        run = await repository.get_agent_run(
            organization_id=self._scope.organization_id, run_id=run_id
        )
        if run is None:
            raise RuntimeError("ORCHESTRATOR_AGENT_RUN_NOT_FOUND")
        if run.status.is_terminal:
            return
        if output.status.value == "FAILED":
            updated = run.mark_failed("ORCHESTRATOR_MANUAL_FALLBACK")
        elif output.status.value in {"AWAITING_INPUT", "AWAITING_HUMAN"}:
            updated = run.mark_awaiting(
                status=DomainAgentRunStatus(output.status.value),
                typed_output=stored_output,
                stop_reason=output.stop_reason,
            )
        else:
            updated = run.mark_completed(typed_output=stored_output, stop_reason=output.stop_reason)
        if self._history is not None and updated.status.is_terminal:
            updated = replace(
                updated,
                usage={
                    **updated.usage,
                    "history_projection": self._history.model_dump(mode="json", exclude_none=True),
                },
            )
        await repository.finish_agent_run(run=updated)

    async def load_checkpoint(self, orchestration_run_id: UUID) -> ExecutionCheckpoint | None:
        if orchestration_run_id != self._scope.orchestration_run_id:
            raise RuntimeError("EXECUTION_CHECKPOINT_SCOPE_MISMATCH")
        async with self._transactions(self._context) as transaction:
            await self.check_claim(transaction.repository)
            value = await transaction.repository.load_orchestration_checkpoint(
                organization_id=self._scope.organization_id,
                orchestration_run_id=orchestration_run_id,
            )
            await transaction.commit()
        if not value:
            return None
        return ExecutionCheckpoint.model_validate(value)

    async def lookup_agent_run(self, idempotency_key: str) -> RecordedAgentRun | None:
        """Read-only lookup of a recorded child AgentRun for receipt reconciliation."""
        run_id = uuid5(NAMESPACE_URL, f"agent-run:{idempotency_key}")
        async with self._transactions(self._context) as transaction:
            if self._skill_release is not None:
                await self.check_claim(transaction.repository)
                await self._check_trial(transaction)
            existing = await transaction.repository.get_agent_run(
                organization_id=self._scope.organization_id, run_id=run_id
            )
            await transaction.commit()
        if existing is None or existing.orchestration_run_id != self._scope.orchestration_run_id:
            return None
        result_contract = (
            GoalDirectedAgentResult
            if existing.capability == GOAL_HANDOFF_CAPABILITY
            else AgentResult
        )
        replayed = (
            result_contract.model_validate(existing.typed_output) if existing.typed_output else None
        )
        if replayed is not None and existing.agent_id == AgentId.RETRIEVE.value:
            replayed = await self._revalidate_retrieval(existing.id, replayed)
        return RecordedAgentRun(
            id=existing.id,
            status=replayed.status
            if replayed is not None
            else AgentRunStatus(existing.status.value),
            replayed_result=replayed,
            target_agent_id=AgentId(existing.agent_id),
            target_agent_version=existing.agent_version,
            capability=existing.capability,
            manifest_fingerprint=existing.manifest_fingerprint,
        )

    def check_handoff_scope(self, handoff: AgentHandoff | AgentHandoffV2) -> None:
        if isinstance(handoff, AgentHandoffV2):
            trigger = self._scope.trigger
            if (
                not isinstance(trigger, ChatTurnTrigger)
                or trigger.turn_id != handoff.source_turn_ref
            ):
                raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")
        if (
            handoff.orchestration_run_id != self._scope.orchestration_run_id
            or handoff.actor.organization_id != self._scope.organization_id
            or handoff.actor.membership_id != self._scope.actor_membership_id
            or handoff.parent_agent_run_id != uuid5(NAMESPACE_URL, f"orchestrator:{self._identity}")
        ):
            raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")

    async def start_agent_run(self, handoff: AgentHandoff | AgentHandoffV2) -> RecordedAgentRun:
        self.check_handoff_scope(handoff)
        return await self._start_agent_run(handoff)

    async def start_specialist_retrieval(
        self, caller: AgentHandoffV2, handoff: AgentHandoff | AgentHandoffV2
    ) -> RecordedAgentRun:
        """Record the read-only Retrieval child of an authenticated Planning run."""
        self.check_handoff_scope(caller)
        parent_id = uuid5(NAMESPACE_URL, f"agent-run:{caller.idempotency_key}")
        version = specialist_retrieve_version(caller.target_agent_version)
        if (
            caller.target_agent_id is not AgentId.PLANNING
            or caller.target_agent_version not in PLANNING_RESEARCH_MANIFESTS
            or handoff.parent_agent_run_id != parent_id
            or handoff.orchestration_run_id != caller.orchestration_run_id
            or handoff.actor != caller.actor
            or handoff.target_agent_id is not AgentId.RETRIEVE
            or handoff.target_agent_version != version
            or handoff.step_id != "retrieve_evidence"
            or handoff.idempotency_key != f"specialist-retrieve:{parent_id}"
            or handoff.context_references
            or handoff.budget != specialist_evidence_budget(version)
        ):
            raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")
        try:
            if isinstance(handoff, AgentHandoffV2):
                topic = RetrieveEvidenceRequest(public_topic=handoff.brief.objective).public_topic
                if (
                    version not in RETRIEVE_TOOL_LOOP_MANIFESTS
                    or handoff.source_turn_ref != caller.source_turn_ref
                    or handoff.locale != caller.locale
                    or handoff.timezone != caller.timezone
                    or handoff.brief.constraints
                    or topic != handoff.brief.objective
                ):
                    raise ValueError("RETRIEVAL_INPUT_INVALID")
            else:
                value = RetrieveInput.model_validate(handoff.typed_input)
                if (
                    version != "1.0.0"
                    or handoff.capability != "retrieval.search_web"
                    or handoff.typed_input
                    != specialist_evidence_input(value.query, caller.locale).model_dump(mode="json")
                ):
                    raise ValueError("RETRIEVAL_INPUT_INVALID")
        except ValueError as error:
            raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH") from error
        return await self._start_agent_run(handoff, specialist_caller=caller)

    async def _check_specialist_caller(
        self, repository: AssistantRepository, caller: AgentHandoffV2
    ) -> None:
        actor, job = self._actor, self._job
        if (
            actor is None
            or (actor.organization_id, actor.membership_id)
            != (caller.actor.organization_id, caller.actor.membership_id)
            or actor.role.value not in {"ADMIN", "MANAGER"}
            or job is None
        ):
            raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")
        context = await repository.get_job_run_and_turn(actor=actor, job=job)
        if context is None:
            raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")
        orchestration, turn = context
        root = await repository.get_agent_run(
            organization_id=actor.organization_id, run_id=caller.parent_agent_run_id
        )
        parent = await repository.get_agent_run(
            organization_id=actor.organization_id,
            run_id=uuid5(NAMESPACE_URL, f"agent-run:{caller.idempotency_key}"),
        )
        planning = self._registry.resolve(AgentId.PLANNING, caller.target_agent_version)
        if (
            orchestration.status is not OrchestrationRunStatus.RUNNING
            or orchestration.trigger_kind != "CHAT_TURN"
            or turn.id != caller.source_turn_ref
            or root is None
            or root.orchestration_run_id != orchestration.id
            or root.agent_id != AgentId.ORCHESTRATOR.value
            or root.agent_version != orchestration.orchestrator_version
            or root.manifest_fingerprint != orchestration.orchestrator_fingerprint
            or root.parent_agent_run_id is not None
            or root.inbound_handoff_id is not None
            or root.capability != "orchestration.delegate"
            or root.typed_input != self._scope.trigger.model_dump(mode="json")
            or root.status is not DomainAgentRunStatus.RUNNING
            or parent is None
            or parent.orchestration_run_id != orchestration.id
            or parent.parent_agent_run_id != root.id
            or parent.inbound_handoff_id
            != uuid5(NAMESPACE_URL, f"handoff:{caller.idempotency_key}")
            or parent.agent_id != AgentId.PLANNING.value
            or parent.agent_version != caller.target_agent_version
            or parent.manifest_fingerprint != planning.fingerprint
            or parent.capability != GOAL_HANDOFF_CAPABILITY
            or parent.typed_input != {"source_turn_ref": str(turn.id)}
            or parent.budget != caller.budget.model_dump(mode="json")
            or parent.status is not DomainAgentRunStatus.RUNNING
        ):
            raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")

    async def _start_agent_run(
        self,
        handoff: AgentHandoff | AgentHandoffV2,
        *,
        specialist_caller: AgentHandoffV2 | None = None,
    ) -> RecordedAgentRun:
        goal = isinstance(handoff, AgentHandoffV2)
        if goal:
            assert isinstance(handoff, AgentHandoffV2)
            capability = GOAL_HANDOFF_CAPABILITY
            objective = "Goal-directed Specialist handoff"
            typed_input: dict[str, object] = {"source_turn_ref": str(handoff.source_turn_ref)}
            if specialist_caller is not None:
                typed_input["public_topic"] = handoff.brief.objective
        else:
            assert isinstance(handoff, AgentHandoff)
            capability = handoff.capability
            objective = handoff.objective
            typed_input = cast(dict[str, object], handoff.typed_input)
        if handoff.target_agent_id is AgentId.RETRIEVE:
            self._retrieval_active = True
        if handoff.target_agent_id is AgentId.REPORTING:
            self._report_chat_active = True
        handoff_id = uuid5(NAMESPACE_URL, f"handoff:{handoff.idempotency_key}")
        run_id = uuid5(NAMESPACE_URL, f"agent-run:{handoff.idempotency_key}")
        context = self._actor if specialist_caller is not None and self._actor else self._context
        async with self._transactions(context) as transaction:
            await self.check_claim(transaction.repository)
            await self._check_trial(transaction)
            specialist_target = None
            if specialist_caller is not None:
                await self._check_specialist_caller(transaction.repository, specialist_caller)
                specialist_target = self._registry.resolve(
                    handoff.target_agent_id,
                    handoff.target_agent_version,
                    activation=self._activation,
                )
            existing = await transaction.repository.get_agent_run(
                organization_id=self._scope.organization_id, run_id=run_id
            )
            if existing is not None:
                if existing.parent_agent_run_id != handoff.parent_agent_run_id:
                    raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")
                if specialist_target is not None and (
                    existing.orchestration_run_id != handoff.orchestration_run_id
                    or existing.inbound_handoff_id != handoff_id
                    or existing.agent_id != handoff.target_agent_id.value
                    or existing.agent_version != handoff.target_agent_version
                    or existing.manifest_fingerprint != specialist_target.fingerprint
                    or existing.capability != capability
                    or existing.typed_input != typed_input
                    or existing.budget != handoff.budget.model_dump(mode="json")
                ):
                    raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")
                if goal:
                    if (
                        existing.capability != capability
                        or existing.orchestration_run_id != handoff.orchestration_run_id
                        or (existing.agent_id, existing.agent_version)
                        != (handoff.target_agent_id.value, handoff.target_agent_version)
                        or existing.typed_input != typed_input
                    ):
                        raise RuntimeError("AGENT_HANDOFF_SCOPE_MISMATCH")
                    await transaction.commit()
                    replayed_goal = (
                        GoalDirectedAgentResult.model_validate(existing.typed_output)
                        if existing.typed_output is not None
                        else None
                    )
                    if specialist_target is not None and replayed_goal is not None:
                        revalidated = await self._revalidate_retrieval(existing.id, replayed_goal)
                        assert isinstance(revalidated, GoalDirectedAgentResult)
                        replayed_goal = revalidated
                    return RecordedAgentRun(
                        id=existing.id,
                        status=AgentRunStatus(existing.status.value),
                        existing=True,
                        replayed_result=replayed_goal,
                    )
                if (
                    existing.agent_id in {"daily_update", "reporting"}
                    and existing.status is DomainAgentRunStatus.AWAITING_HUMAN
                ):
                    if existing.typed_output is None:
                        raise RuntimeError("DAILY_UPDATE_REPLAY_RESULT_MISSING")
                    await transaction.commit()
                    return RecordedAgentRun(
                        id=existing.id,
                        status=AgentRunStatus.AWAITING_HUMAN,
                        replayed_result=AgentResult.model_validate(existing.typed_output),
                    )
                if specialist_target is None and existing.status in {
                    DomainAgentRunStatus.AWAITING_INPUT,
                    DomainAgentRunStatus.AWAITING_HUMAN,
                }:
                    existing = existing.resume()
                    await transaction.repository.resume_agent_run(run=existing)
                await transaction.commit()
                replayed = (
                    AgentResult.model_validate(existing.typed_output)
                    if existing.status is DomainAgentRunStatus.COMPLETED
                    and existing.typed_output is not None
                    else None
                )
                if replayed is not None and handoff.target_agent_id is AgentId.RETRIEVE:
                    replayed = await self._revalidate_retrieval(existing.id, replayed)
                return RecordedAgentRun(
                    id=existing.id,
                    existing=specialist_target is not None,
                    status=replayed.status
                    if replayed is not None
                    else AgentRunStatus(existing.status.value),
                    replayed_result=replayed,
                )
            registered = specialist_target or self._registry.resolve(
                handoff.target_agent_id,
                handoff.target_agent_version,
                activation=self._activation,
            )
            await transaction.repository.append_handoff(
                handoff=AgentHandoffRecord(
                    id=handoff_id,
                    organization_id=self._scope.organization_id,
                    orchestration_run_id=handoff.orchestration_run_id,
                    parent_agent_run_id=handoff.parent_agent_run_id,
                    target_agent_id=handoff.target_agent_id.value,
                    target_agent_version=handoff.target_agent_version,
                    capability=capability,
                    objective=objective,
                    typed_input=typed_input,
                    context_references=tuple(
                        reference.model_dump(mode="json")
                        for reference in handoff.context_references
                    ),
                    budget=handoff.budget.model_dump(mode="json"),
                    step_id=handoff.step_id,
                    idempotency_key=handoff.idempotency_key,
                    dedupe_key=handoff.idempotency_key,
                )
            )
            run = AgentRun.create(
                id=run_id,
                organization_id=self._scope.organization_id,
                orchestration_run_id=handoff.orchestration_run_id,
                parent_agent_run_id=handoff.parent_agent_run_id,
                inbound_handoff_id=handoff_id,
                agent_id=handoff.target_agent_id.value,
                agent_version=handoff.target_agent_version,
                manifest_fingerprint=registered.fingerprint,
                capability=capability,
                # Versioned presentation metadata stays separate from authorization inputs.
                version_metadata=(
                    {"task_layout": handoff.task_layout.model_dump(mode="json")}
                    if isinstance(handoff, AgentHandoffV2)
                    and handoff.target_agent_id is AgentId.WORK_INTELLIGENCE
                    and handoff.task_layout is not None
                    and handoff.workload_layout is None
                    else {"workload_layout": handoff.workload_layout.model_dump(mode="json")}
                    if isinstance(handoff, AgentHandoffV2)
                    and not handoff.reassignment_review_requested
                    and handoff.target_agent_id in (AgentId.PLANNING, AgentId.ASSIGNMENT)
                    and handoff.workload_layout is not None
                    else None
                ),
                typed_input=typed_input,
                budget=handoff.budget.model_dump(mode="json"),
            ).mark_running()
            await transaction.repository.append_agent_run(run=run)
            await transaction.commit()
        return RecordedAgentRun(id=run.id, status=AgentRunStatus.RUNNING)

    async def finish_agent_run(self, run_id: UUID, result: AgentResult) -> None:
        published = await self._finish_agent_run(run_id, result)
        if published != result:
            raise ValueError("RETRIEVAL_RESULT_REJECTED")

    async def finish_goal_agent_run(
        self, run_id: UUID, result: GoalDirectedAgentResult
    ) -> GoalDirectedAgentResult:
        published = await self._finish_agent_run(run_id, result)
        assert isinstance(published, GoalDirectedAgentResult)
        return published

    async def _finish_agent_run(self, run_id: UUID, result: AgentResult) -> AgentResult:
        if result.agent_id is AgentId.RETRIEVE:
            self._retrieval_active = True
            result = await self._revalidate_retrieval(run_id, result)
        if result.agent_id is AgentId.REPORTING and self._job is not None:
            self._report_chat_active = True
        async with self._transactions(self._context) as transaction:
            await self.check_claim(transaction.repository)
            await self._check_trial(transaction)
            run = await transaction.repository.get_agent_run(
                organization_id=self._scope.organization_id, run_id=run_id
            )
            if (
                run is None
                or run.orchestration_run_id != self._scope.orchestration_run_id
                or run.agent_id != result.agent_id.value
                or run.agent_version != result.agent_version
                or (run.capability == GOAL_HANDOFF_CAPABILITY)
                != isinstance(result, GoalDirectedAgentResult)
            ):
                raise RuntimeError("AGENT_RUN_NOT_FOUND")
            if (
                run.agent_id == "reporting"
                and run.status is DomainAgentRunStatus.AWAITING_HUMAN
                and result.status is AgentRunStatus.AWAITING_HUMAN
            ):
                if (
                    run.typed_output is None
                    or run.typed_output.get("typed_output") != result.typed_output
                ):
                    raise RuntimeError("REPORTING_RESULT_REPLAY_MISMATCH")
                await transaction.commit()
                return result
            queued_planning = (
                isinstance(result, GoalDirectedAgentResult)
                and result.agent_id is AgentId.PLANNING
                and result.status in {AgentRunStatus.QUEUED, AgentRunStatus.RUNNING}
                and run.workflow_run_id is not None
                and result.typed_output.get("workflow_run_id") == str(run.workflow_run_id)
            )
            if result.status is AgentRunStatus.COMPLETED or queued_planning:
                updated = run.mark_completed(
                    typed_output=result.model_dump(mode="json"),
                    stop_reason=result.stop_reason,
                    usage={
                        "iterations": result.iterations_used,
                        "tool_calls": result.tool_calls_used,
                        "model_attempts": result.model_attempts_used,
                        **(
                            {
                                "versions": {
                                    "workflow": TOOL_LOOP_INVOCATION_KEY
                                    if result.agent_version in RETRIEVE_TOOL_LOOP_MANIFESTS
                                    else "retrieve.web.v1",
                                    "skill": "web_search_and_summarize@1",
                                    "prompt": TOOL_LOOP_INVOCATION_KEY
                                    if result.agent_version in RETRIEVE_TOOL_LOOP_MANIFESTS
                                    else RETRIEVE_PROMPT_VERSION,
                                    "verifier": "retrieve_grounding@1",
                                }
                            }
                            if result.agent_id is AgentId.RETRIEVE
                            else {}
                        ),
                    },
                )
            elif result.status in {
                AgentRunStatus.AWAITING_INPUT,
                AgentRunStatus.AWAITING_HUMAN,
            }:
                updated = run.mark_awaiting(
                    status=DomainAgentRunStatus(result.status.value),
                    typed_output=result.model_dump(mode="json"),
                    stop_reason=result.stop_reason,
                    usage={
                        "iterations": result.iterations_used,
                        "tool_calls": result.tool_calls_used,
                        "model_attempts": result.model_attempts_used,
                    },
                )
            else:
                updated = run.mark_failed(result.safe_error_code or "AGENT_EXECUTION_FAILED")
                if isinstance(result, GoalDirectedAgentResult):
                    updated = replace(
                        updated,
                        typed_output=result.model_dump(mode="json"),
                        stop_reason=result.stop_reason,
                        usage={
                            "iterations": result.iterations_used,
                            "tool_calls": result.tool_calls_used,
                            "model_attempts": result.model_attempts_used,
                            **(
                                {
                                    "budget_stop": result.budget_stop.model_dump(
                                        mode="json", exclude_none=True
                                    )
                                }
                                if result.budget_stop is not None
                                else {}
                            ),
                        },
                    )
            await transaction.repository.finish_agent_run(run=updated)
            await transaction.commit()

        return result

    async def save_checkpoint(self, checkpoint: ExecutionCheckpoint) -> None:
        if checkpoint.orchestration_run_id != self._scope.orchestration_run_id:
            raise RuntimeError("EXECUTION_CHECKPOINT_SCOPE_MISMATCH")
        async with self._transactions(self._context) as transaction:
            await self.check_claim(transaction.repository)
            await transaction.repository.save_checkpoint(
                checkpoint=AgentCheckpoint(
                    id=uuid5(
                        NAMESPACE_URL,
                        f"checkpoint:{checkpoint.orchestration_run_id}:{checkpoint.sequence}",
                    ),
                    organization_id=self._scope.organization_id,
                    orchestration_run_id=checkpoint.orchestration_run_id,
                    agent_run_id=uuid5(NAMESPACE_URL, f"orchestrator:{self._identity}"),
                    sequence=checkpoint.sequence,
                    node=checkpoint.node,
                    typed_state=checkpoint.model_dump(mode="json"),
                    checkpoint_version="1.0.0",
                )
            )
            await transaction.repository.save_orchestration_checkpoint(
                organization_id=self._scope.organization_id,
                orchestration_run_id=checkpoint.orchestration_run_id,
                checkpoint=checkpoint.model_dump(mode="json"),
                execution_plan=checkpoint.plan.model_dump(mode="json"),
            )
            await transaction.commit()

    async def append_public_blocks(
        self,
        conversation_id: UUID,
        turn_id: UUID,
        blocks: tuple[ResponseBlock, ...],
        dedupe_key: str,
    ) -> None:
        if (
            self._job is None
            or conversation_id != self._job.conversation_id
            or turn_id != self._identity
        ):
            raise RuntimeError("ASSISTANT_PUBLIC_BLOCK_SCOPE_MISMATCH")
        if any(block.kind == "retrieval_answer" for block in blocks):
            self._retrieval_active = True
        projected = tuple(block.model_dump(mode="json") for block in blocks)
        if self._block_projector is not None and self._actor is not None:
            prepare = getattr(self._block_projector, "prepare_for_storage", None)
            projected = (
                tuple(await prepare(self._actor, projected))
                if prepare is not None
                else tuple(await self._block_projector.project(self._actor, projected))
            )
        context = self._actor if self._retrieval_active and self._actor else self._context
        async with self._transactions(context) as transaction:
            await self.check_claim(transaction.repository)
            await transaction.repository.append_assistant_blocks(
                job=self._job,
                blocks=projected,
                dedupe_key=dedupe_key,
            )
            await transaction.commit()

    async def append_specialist_retrieval_blocks(
        self,
        conversation_id: UUID,
        turn_id: UUID,
        blocks: tuple[ResponseBlock, ...],
        dedupe_key: str,
    ) -> None:
        if self._actor is None or not callable(
            getattr(self._block_projector, "prepare_for_storage", None)
        ):
            raise RuntimeError("ASSISTANT_RETRIEVAL_PROJECTION_REQUIRED")
        await self.append_public_blocks(conversation_id, turn_id, blocks, dedupe_key)


class PostgreSQLTriggerRecorder(PostgreSQLExecutionRecorder):
    """Typed non-chat result sink. A report/scheduler run can never append transcript facts."""

    def __init__(
        self,
        *,
        transaction_factory: AssistantTransactionFactory,
        registry: AgentRegistry,
        scope: ExecutionScope,
        actor: AuthenticatedActor,
    ):
        if isinstance(scope.trigger, ChatTurnTrigger):
            raise ValueError("NON_CHAT_TRIGGER_REQUIRED")
        super().__init__(
            transaction_factory=transaction_factory, registry=registry, scope=scope, actor=actor
        )
