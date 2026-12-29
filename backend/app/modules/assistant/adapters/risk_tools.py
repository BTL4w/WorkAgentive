"""Permission-safe Risk tools and history/SSE projection via application reads."""

from typing import Any, Protocol, cast
from uuid import UUID

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.review_signals import PlanningRiskReviewSignals
from app.modules.risk.application.read_service import RiskReadService
from app.modules.work.application.task_service import TaskService
from work_management_ai.agents.risk.contracts import RiskExplanationInput, RiskInvestigationOutput
from work_management_ai.agents.risk.evaluators.grounding import materialize_upstream_finding
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentHandoffV2,
    AgentRunStatus,
    ContextReference,
    GoalDirectedAgentResult,
    JsonValue,
    ParallelRead,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.runtime.tool_pipeline import ToolPolicyError
from work_management_ai.tools.risk.contracts import (
    RiskReadInput,
    RiskScore,
    RiskScoreBatchInput,
    RiskScoreBatchOutput,
    RiskToolInput,
)
from work_management_ai.workflows.planning.planning_review_signals import (
    REVIEW_SIGNAL_RESOURCE,
    ReviewSignalResult,
)


class ActorResolver(Protocol):
    async def resolve(
        self, *, organization_id: UUID, membership_id: UUID
    ) -> AuthenticatedActor | None: ...


class VerifiedRiskReads:
    """Single-use recorder input for a single authorized Work verification batch."""

    def __init__(self, actor: ActorReference, rows: dict[UUID, RiskExplanationInput]):
        self.actor = actor
        self.rows = rows

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        value = RiskToolInput.model_validate(request.typed_input)
        task_id = UUID(value.task_reference)
        row = self.rows.get(task_id)
        if (
            request.actor != self.actor
            or request.tool_id != "risk.read"
            or row is None
            or row.fingerprint != value.expected_fingerprint
        ):
            raise ValueError("WORK_CONTEXT_CHANGED")
        del self.rows[task_id]
        return ToolExecutionResult(
            status="SUCCEEDED", typed_output=cast(dict[str, JsonValue], row.model_dump(mode="json"))
        )


class RiskToolAdapter:
    def __init__(
        self,
        *,
        actors: ActorResolver,
        tasks: TaskService,
        reads: RiskReadService,
        review_signals: PlanningRiskReviewSignals | None = None,
    ):
        self.actors, self.tasks, self.reads = actors, tasks, reads
        self.review_signals = review_signals

    async def _resolve_actor(self, reference: ActorReference) -> AuthenticatedActor:
        actor = await self.actors.resolve(
            organization_id=reference.organization_id, membership_id=reference.membership_id
        )
        if (
            actor is None
            or actor.organization_id != reference.organization_id
            or actor.membership_id != reference.membership_id
        ):
            raise ValueError("ACTOR_UNAVAILABLE")
        return actor

    async def verify_references(
        self, actor: AuthenticatedActor, refs: tuple[ContextReference, ...]
    ) -> frozenset[ContextReference]:
        """Read each task once per guard and compare every original risk observation."""
        from app.modules.progress.domain.blockers import BlockerError

        if not refs or any(
            r.organization_id != actor.organization_id
            or r.resource_type != "RISK_CONTEXT"
            or r.fingerprint is None
            for r in refs
        ):
            return frozenset()
        try:
            rows = await self.reads.read_many(actor, {r.resource_id: r.fingerprint for r in refs})
        except BlockerError:
            return frozenset()
        return frozenset(
            r
            for r in refs
            if (row := rows.get(r.resource_id)) is not None
            and (row.task_id, row.task_version, row.fingerprint)
            == (r.resource_id, r.version, r.fingerprint)
        )

    async def verify_many(
        self, reference: ActorReference, expected: dict[UUID, tuple[int, str]]
    ) -> VerifiedRiskReads:
        """Resolve authority again and validate the entire snapshot before recording any row."""
        from app.modules.progress.domain.blockers import BlockerError

        actor = await self._resolve_actor(reference)
        try:
            rows = await self.reads.read_many(
                actor, {key: pin for key, (_, pin) in expected.items()}
            )
        except BlockerError:
            raise ValueError("WORK_CONTEXT_CHANGED") from None
        if rows.keys() != expected.keys() or any(
            (row.task_id, row.task_version, row.fingerprint) != (key, *expected[key])
            for key, row in rows.items()
        ):
            raise ValueError("WORK_CONTEXT_CHANGED")
        return VerifiedRiskReads(
            reference,
            {
                key: RiskExplanationInput.model_validate(row.model_dump(mode="json"))
                for key, row in rows.items()
            },
        )

    async def with_planning_review(
        self, handoff: AgentHandoffV2, result: GoalDirectedAgentResult
    ) -> GoalDirectedAgentResult:
        signals = self.review_signals
        if (
            signals is None
            or result.status is not AgentRunStatus.COMPLETED
            or result.resolved_action != "risk.explain"
            or result.typed_output.get("scope") != "MANAGER"
        ):
            return result
        pin = result.evidence[0]
        actor = await self._resolve_actor(handoff.actor)
        projects = {
            ref.resource_id
            for ref in handoff.context_references
            if ref.resource_type.casefold() == "project"
        }
        review = (
            await signals.from_risk_reference(actor, pin, project_id=next(iter(projects), None))
            if len(projects) <= 1
            else ReviewSignalResult(status="UNKNOWN")
        )
        evidence = (
            (*result.evidence, review.suggestion.reference())
            if review.suggestion
            else result.evidence
        )
        return result.model_copy(
            update={
                "typed_output": {
                    **result.typed_output,
                    "planning_review": review.model_dump(mode="json"),
                },
                "evidence": evidence,
            }
        )

    async def revalidate_goal_result(
        self, reference: ActorReference, result: GoalDirectedAgentResult
    ) -> None:
        try:
            raw = dict(result.typed_output)
            review_raw = raw.pop("planning_review", None)
            card = RiskInvestigationOutput.model_validate(raw)
            pin, *other_refs = result.evidence
            if (
                result.resolved_action != "risk.explain"
                or pin.organization_id != reference.organization_id
                or pin.resource_type != "RISK_CONTEXT"
                or pin.resource_id != card.task_id
                or pin.version != card.task_version
                or pin.fingerprint != card.fingerprint
                or not pin.freshness_required
            ):
                raise ValueError("RISK_CONTEXT_MISMATCH")
            actor = await self._resolve_actor(reference)
            upstream_ids: set[UUID] = set()
            for finding in card.upstream_findings:
                if finding.task_path[0] != card.task_id:
                    raise ValueError("RISK_DEPENDENCY_PATH_INVALID")
                upstream_ids.update(finding.task_path[1:])
            upstream_refs = [ref for ref in other_refs if ref.resource_type == "RISK_CONTEXT"]
            if (
                len(upstream_refs) != len(upstream_ids)
                or {ref.resource_id for ref in upstream_refs} != upstream_ids
            ):
                raise ValueError("RISK_CONTEXT_MISMATCH")
            expected: dict[UUID, str | None] = {card.task_id: card.fingerprint}
            for ref in upstream_refs:
                if (
                    ref.organization_id != actor.organization_id
                    or ref.fingerprint is None
                    or not ref.freshness_required
                ):
                    raise ValueError("RISK_CONTEXT_MISMATCH")
                expected[ref.resource_id] = ref.fingerprint
            verified = await self.reads.read_many(actor, expected)
            contexts = {
                key: RiskExplanationInput.model_validate(value.model_dump())
                for key, value in verified.items()
            }
            saved = RiskExplanationInput.model_validate(
                card.model_dump(exclude={"explanation", "fallback", "upstream_findings"})
            )
            if saved != contexts[card.task_id]:
                raise ValueError("RISK_CONTEXT_MISMATCH")
            for ref in upstream_refs:
                read = verified[ref.resource_id]
                if (read.task_id, read.task_version, read.fingerprint) != (
                    ref.resource_id,
                    ref.version,
                    ref.fingerprint,
                ):
                    raise ValueError("RISK_CONTEXT_MISMATCH")
            if any(
                materialize_upstream_finding(contexts, finding.task_path) != finding
                for finding in card.upstream_findings
            ):
                raise ValueError("RISK_CONTEXT_MISMATCH")
            suggestion_refs = [ref for ref in other_refs if ref.resource_type != "RISK_CONTEXT"]
            if review_raw is None:
                if suggestion_refs:
                    raise ValueError("PLANNING_REVIEW_SIGNAL_MISMATCH")
                return
            review = ReviewSignalResult.model_validate(review_raw)
            suggestion = review.suggestion
            if suggestion is None and not suggestion_refs:
                return
            signals = self.review_signals
            if signals is None:
                raise ValueError("PLANNING_REVIEW_SIGNAL_UNAVAILABLE")
            if (
                suggestion is None
                or suggestion_refs != [suggestion.reference()]
                or suggestion.signal.task_id != pin.resource_id
                or suggestion.signal.evidence_fingerprint != pin.fingerprint
                or await signals.evaluate_review_signal(actor, suggestion.signal) != suggestion
            ):
                raise ValueError("PLANNING_REVIEW_SIGNAL_STALE")
        except Exception:
            raise ToolPolicyError("RISK_CONTEXT_UNAVAILABLE", stop_segment=True) from None

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        try:
            if (
                request.tool_id != "risk.read"
                or request.locked_project is not None
                or (request.locked_task and request.tool_version != "1.0.0")
            ):
                raise ValueError("TOOL_NOT_ALLOWED")
            actor = await self._resolve_actor(request.actor)
            value = RiskReadInput.model_validate(request.typed_input).root
            lock = request.locked_task
            if lock is not None and (
                lock.organization_id != actor.organization_id
                or ParallelRead.for_target(lock) is not ParallelRead.RISK
                or isinstance(value, RiskScoreBatchInput)
                or value.task_reference != str(lock.resource_id)
                or (
                    lock.resource_type.upper() == "RISK_CONTEXT"
                    and (not lock.fingerprint or value.expected_fingerprint != lock.fingerprint)
                )
            ):
                raise ValueError("RISK_CONTEXT_CHANGED")
            if isinstance(value, RiskScoreBatchInput):
                rows = await self.reads.read_many(actor, dict.fromkeys(value.task_ids))
                batch = RiskScoreBatchOutput(
                    scores=tuple(
                        RiskScore.model_validate(rows[key], from_attributes=True)
                        for key in value.task_ids
                    )
                )
                return ToolExecutionResult(
                    status="SUCCEEDED", typed_output=batch.model_dump(mode="json")
                )
            try:
                task_id = UUID(value.task_reference)
            except ValueError:
                matches = await self.tasks.find_visible_tasks_by_title(
                    actor=actor, query=value.task_reference, limit=20
                )
                exact = tuple(
                    task
                    for task in matches
                    if task.title.casefold() == value.task_reference.casefold()
                )
                if len(exact) != 1 or len(matches) == 20:
                    return ToolExecutionResult(
                        status="REJECTED",
                        typed_output={},
                        safe_error_code="TASK_AMBIGUOUS_OR_NOT_FOUND",
                    )
                task_id = exact[0].id
            context = await self.reads.read(actor, task_id, value.expected_fingerprint)
            if lock and (context.task_id, context.task_version) != (lock.resource_id, lock.version):
                raise ValueError("RISK_CONTEXT_CHANGED")
            output = RiskExplanationInput.model_validate(context.model_dump(mode="json"))
            return ToolExecutionResult(
                status="SUCCEEDED",
                typed_output=cast(dict[str, JsonValue], output.model_dump(mode="json")),
            )
        except Exception:
            return ToolExecutionResult(
                status="REJECTED", typed_output={}, safe_error_code="RISK_CONTEXT_UNAVAILABLE"
            )


class RiskBlockProjector:
    def __init__(
        self, reads: RiskReadService, review_signals: PlanningRiskReviewSignals | None = None
    ):
        self.reads = reads
        self.review_signals = review_signals

    async def project(self, actor: AuthenticatedActor, value: Any) -> Any:
        if isinstance(value, list | tuple):
            return [await self.project(actor, item) for item in cast(list[Any], value)]
        if not isinstance(value, dict):
            return value
        value = cast(dict[str, Any], value)
        if value.get("kind") == "work_evidence":
            try:
                for ref in value.get("evidence", []):
                    if ref.get("resource_type") == "RISK_CONTEXT":
                        await self.reads.read(
                            actor, UUID(ref["resource_id"]), ref["evidence_id"].rsplit(":", 1)[1]
                        )
                    if ref.get("resource_type") == REVIEW_SIGNAL_RESOURCE and (
                        self.review_signals is None
                        or not await self.review_signals.is_current(
                            actor,
                            UUID(ref["resource_id"]),
                            ref.get("version"),
                            UUID(ref["evidence_id"]),
                        )
                    ):
                        raise ValueError("PLANNING_REVIEW_SIGNAL_STALE")
            except Exception:
                return dict(
                    kind="safe_error",
                    code="RISK_CONTEXT_UNAVAILABLE",
                    message_key="risk.chat.contextUnavailable",
                    manual_fallback="WORK_VIEW",
                )
        if value.get("kind") == "risk":
            try:
                current = await self.reads.read(actor, UUID(value["task_id"]), value["fingerprint"])
                supplied = RiskExplanationInput.model_validate(
                    {key: value["content"][key] for key in RiskExplanationInput.model_fields}
                )
                if supplied != RiskExplanationInput.model_validate(current.model_dump(mode="json")):
                    raise ValueError("RISK_CONTEXT_MISMATCH")
                return value
            except Exception:
                return dict(
                    kind="safe_error",
                    code="RISK_CONTEXT_UNAVAILABLE",
                    message_key="risk.chat.contextUnavailable",
                    manual_fallback="WORK_VIEW",
                )
        return {key: await self.project(actor, item) for key, item in value.items()}
