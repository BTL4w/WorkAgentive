"""Application-owned ports for permission-scoped operational drafts."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.domain.drafts import (
    AdaptiveExecution,
    AdaptivePreparation,
    DraftContent,
    PlanningDraftSnapshot,
    PreparedPlanningAction,
)
from work_management_ai.schemas.progressive_planning import DraftBinding, StrictPlanningModel
from work_management_ai.workflows.planning.adaptive_patch import DraftChange
from work_management_ai.workflows.planning.adaptive_validation import (
    PlanningFinding,
    PlanningValidationContext,
)

ADAPTIVE_WORKFLOW_VERSION = "4.0.0"


class AdaptiveDraftReceipt(StrictPlanningModel):
    binding: DraftBinding
    id_mapping: dict[str, UUID]
    findings: tuple[PlanningFinding, ...]
    diff: tuple[DraftChange, ...]
    no_op: bool


@dataclass(frozen=True, slots=True)
class AdaptiveDraftWrite:
    content: DraftContent
    id_mapping: dict[str, UUID]
    findings: tuple[PlanningFinding, ...]
    diff: tuple[DraftChange, ...] = ()
    no_op: bool = False


type BuildAdaptiveDraft = Callable[
    [PlanningDraftSnapshot | None, PlanningValidationContext], AdaptiveDraftWrite
]


class PlanningDraftRepository(Protocol):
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
    ) -> PreparedPlanningAction: ...

    async def authorize(self, actor: AuthenticatedActor, run_id: UUID) -> None: ...
    async def get_snapshot(
        self, actor: AuthenticatedActor, draft_id: UUID, version: int | None
    ) -> PlanningDraftSnapshot: ...
    async def publish(
        self,
        actor: AuthenticatedActor,
        run_id: UUID,
        expected_version: int | None,
        draft: DraftContent,
        request_id: str,
        idempotency_key: str,
        fingerprint: str,
    ) -> PlanningDraftSnapshot: ...
    async def write_adaptive(
        self,
        *,
        actor: AuthenticatedActor,
        run_id: UUID,
        expected_binding: DraftBinding | None,
        build: BuildAdaptiveDraft,
        request_id: str,
        idempotency_key: str,
        fingerprint: str,
        execution: AdaptiveExecution | None = None,
    ) -> AdaptiveDraftReceipt: ...
    async def audit_rejection(
        self, actor: AuthenticatedActor, request_id: str, code: str
    ) -> None: ...
