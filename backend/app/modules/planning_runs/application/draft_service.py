"""Versioned draft operations with current authorization and rejection audit."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict
from datetime import date
from uuid import UUID

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.application.draft_ports import (
    AdaptiveDraftReceipt,
    AdaptiveDraftWrite,
    BuildAdaptiveDraft,
    PlanningDraftRepository,
)
from app.modules.planning_runs.application.run_service import fingerprint
from app.modules.planning_runs.domain.drafts import (
    AdaptiveExecution,
    AdaptivePreparation,
    DraftContent,
    PlanningDraftSnapshot,
    PreparedPlanningAction,
)
from app.modules.planning_runs.domain.models import (
    PlanningRunDomainError,
    PlanningRunForbiddenError,
    WorkflowRunStateError,
)
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate, PlanningDraftV2
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_patch import (
    DraftChange,
    DraftPatch,
    RequestedChangeScope,
    ValidatedDraftScope,
    allocate_candidate_ids,
    apply_draft_patch,
)
from work_management_ai.workflows.planning.adaptive_validation import (
    PlanningFinding,
    PlanningValidationContext,
    validate_draft_integrity,
)

DraftTransactionFactory = Callable[
    [AuthenticatedActor], AbstractAsyncContextManager[PlanningDraftRepository]
]


def _scope_fingerprint_fields(
    scope: RequestedChangeScope | ValidatedDraftScope,
) -> dict[str, object]:
    return {
        "target_ids": sorted(set(map(str, scope.target_ids))),
        "operations": sorted(set(scope.operations)),
        "evidence_refs": sorted(
            set(
                scope.evidence_refs
                if isinstance(scope, RequestedChangeScope)
                else scope.source_refs
            )
        ),
        "field_masks": {
            str(target): sorted(fields) for target, fields in scope.field_masks.items()
        },
        "node_grants": {op: sorted(refs) for op, refs in scope.node_grants.items()},
        "edge_grants": {op: sorted(pairs) for op, pairs in scope.edge_grants.items()},
    }


class AdaptiveDraftIntegrityError(ValueError):
    def __init__(self, blockers: tuple[PlanningFinding, ...], local_ids: dict[str, UUID]) -> None:
        self.codes = tuple(sorted({finding.code for finding in blockers}))
        super().__init__("draft integrity failed: " + ", ".join(self.codes))
        self.blockers = blockers
        self.local_ids = local_ids


def _validated_write(
    draft: PlanningDraftV2,
    ids: dict[str, UUID],
    context: PlanningValidationContext,
    *,
    diff: tuple[DraftChange, ...] = (),
    no_op: bool = False,
    evidence_refs: frozenset[str] = frozenset(),
) -> AdaptiveDraftWrite:
    findings = validate_draft_integrity(draft, context)
    blockers = tuple(finding for finding in findings if "SAVE" in finding.blocking_gates)
    if blockers:
        raise AdaptiveDraftIntegrityError(blockers, ids)
    validation: dict[str, object] = {"findings": [asdict(finding) for finding in findings]}
    if diff:
        validation["revision"] = {
            "evidence_refs": sorted(evidence_refs),
            "write_set": [
                {"collection": change.collection, "target_ids": list(map(str, change.target_ids))}
                for change in diff
            ],
        }
    return AdaptiveDraftWrite(
        content=DraftContent(content=draft.model_dump(mode="json"), validation=validation),
        id_mapping=ids,
        findings=findings,
        diff=diff,
        no_op=no_op,
    )


class PlanningDraftService:
    def __init__(self, *, transaction_factory: DraftTransactionFactory) -> None:
        self._transaction_factory = transaction_factory

    async def prepare_action(
        self,
        *,
        actor: AuthenticatedActor,
        draft_id: UUID,
        expected_draft_version: int,
        anchor_date: date,
        request_id: str,
        idempotency_key: str,
        adaptive: AdaptivePreparation | None = None,
    ) -> PreparedPlanningAction:
        try:
            if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
                raise PlanningRunForbiddenError
            if not idempotency_key or len(idempotency_key) > 128 or expected_draft_version < 1:
                raise ValueError("valid draft version and idempotency key are required")
            async with self._transaction_factory(actor) as repository:
                return await repository.prepare_action(
                    actor=actor,
                    draft_id=draft_id,
                    expected_draft_version=expected_draft_version,
                    anchor_date=anchor_date,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    adaptive=adaptive,
                )
        except (PlanningRunDomainError, ValueError) as error:
            async with self._transaction_factory(actor) as repository:
                await repository.audit_rejection(actor, request_id, type(error).__name__)
            raise

    async def get_snapshot(
        self, *, actor: AuthenticatedActor, draft_id: UUID, version: int | None = None
    ) -> PlanningDraftSnapshot:
        if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            raise PlanningRunForbiddenError
        async with self._transaction_factory(actor) as repository:
            return await repository.get_snapshot(actor, draft_id, version)

    async def publish_version(
        self,
        *,
        actor: AuthenticatedActor,
        run_id: UUID,
        expected_draft_version: int | None,
        draft: DraftContent,
        request_id: str,
        idempotency_key: str,
    ) -> PlanningDraftSnapshot:
        try:
            if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
                raise PlanningRunForbiddenError
            if not idempotency_key or len(idempotency_key) > 128:
                raise ValueError("invalid idempotency key")
            if not draft.content:
                raise ValueError("draft content required")
            digest = fingerprint(
                "planning.draft.publish",
                {
                    "run_id": run_id,
                    "expected_version": expected_draft_version,
                    "draft": asdict(draft),
                },
            )
            async with self._transaction_factory(actor) as repository:
                return await repository.publish(
                    actor,
                    run_id,
                    expected_draft_version,
                    draft,
                    request_id,
                    idempotency_key,
                    digest,
                )
        except (PlanningRunDomainError, ValueError) as error:
            async with self._transaction_factory(actor) as repository:
                await repository.audit_rejection(actor, request_id, type(error).__name__)
            raise

    async def save_adaptive_candidate(
        self,
        *,
        actor: AuthenticatedActor,
        run_id: UUID,
        candidate: PlanningDraftCandidate,
        request_id: str,
        idempotency_key: str,
        execution: AdaptiveExecution | None = None,
    ) -> AdaptiveDraftReceipt:
        def build(
            _: PlanningDraftSnapshot | None, context: PlanningValidationContext
        ) -> AdaptiveDraftWrite:
            draft, ids = allocate_candidate_ids(candidate)
            return _validated_write(draft, ids, context)

        return await self._write_adaptive(
            actor=actor,
            run_id=run_id,
            binding=None,
            build=build,
            request_id=request_id,
            idempotency_key=idempotency_key,
            execution=execution,
            payload={"candidate": candidate.model_dump(mode="json")},
        )

    async def patch_adaptive_draft(
        self,
        *,
        actor: AuthenticatedActor,
        run_id: UUID,
        patch: DraftPatch,
        requested_scope: RequestedChangeScope,
        verified_scope: ValidatedDraftScope,
        request_id: str,
        idempotency_key: str,
        execution: AdaptiveExecution | None = None,
    ) -> AdaptiveDraftReceipt:
        def build(
            snapshot: PlanningDraftSnapshot | None, context: PlanningValidationContext
        ) -> AdaptiveDraftWrite:
            if (
                snapshot is None
                or snapshot.content.content.get("schema_version") != "planning-draft.v2"
            ):
                raise WorkflowRunStateError("an adaptive draft is required")
            scope = verified_scope.restrict(requested_scope, context.permitted_source_refs)
            base = PlanningDraftV2.model_validate(snapshot.content.content)
            result = apply_draft_patch(base, patch, scope)
            return _validated_write(
                result.candidate,
                result.provisional_refs,
                context,
                diff=result.diff,
                no_op=not result.diff,
                evidence_refs=scope.source_refs,
            )

        # Include the trusted binding in the replay fingerprint. A retry cannot widen it.
        return await self._write_adaptive(
            actor=actor,
            run_id=run_id,
            binding=patch.binding,
            build=build,
            request_id=request_id,
            idempotency_key=idempotency_key,
            execution=execution,
            payload={
                "patch": patch.model_dump(mode="json", exclude_unset=True),
                "requested_scope": _scope_fingerprint_fields(requested_scope),
                "verified_scope": {
                    "binding": verified_scope.binding.model_dump(mode="json"),
                    **_scope_fingerprint_fields(verified_scope),
                },
            },
        )

    async def _write_adaptive(
        self,
        *,
        actor: AuthenticatedActor,
        run_id: UUID,
        binding: DraftBinding | None,
        build: BuildAdaptiveDraft,
        request_id: str,
        idempotency_key: str,
        payload: dict[str, object],
        execution: AdaptiveExecution | None = None,
    ) -> AdaptiveDraftReceipt:
        try:
            if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
                raise PlanningRunForbiddenError
            if not idempotency_key or len(idempotency_key) > 128:
                raise ValueError("invalid idempotency key")
            digest = fingerprint("planning.draft.adaptive", {"run_id": run_id, **payload})
            async with self._transaction_factory(actor) as repository:
                return await repository.write_adaptive(
                    actor=actor,
                    run_id=run_id,
                    expected_binding=binding,
                    build=build,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    execution=execution,
                    fingerprint=digest,
                )
        except (PlanningRunDomainError, ValueError) as error:
            async with self._transaction_factory(actor) as repository:
                await repository.audit_rejection(actor, request_id, type(error).__name__)
            raise
