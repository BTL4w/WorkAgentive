"""Approval binds an immutable draft and never applies stale or duplicate graphs."""

import asyncio
import json
import os
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.ai_runtime import PlanningAIRuntime
from app.modules.planning_runs.adapters.draft_repository import build_draft_transaction_factory
from app.modules.planning_runs.adapters.transaction import PostgreSQLPlanningRunTransactionFactory
from app.modules.planning_runs.application.approval_ports import (
    ApprovalDecision,
    ApprovalDecisionResult,
)
from app.modules.planning_runs.application.approval_service import ApprovalService
from app.modules.planning_runs.application.draft_ports import AdaptiveDraftReceipt
from app.modules.planning_runs.application.draft_service import PlanningDraftService
from app.modules.planning_runs.domain.drafts import DraftContent, PreparedPlanningAction
from app.modules.planning_runs.domain.live_plan_change import (
    ScheduleRepairScope,
    ScheduleTaskChange,
)
from app.modules.planning_runs.domain.models import (
    IdempotencyKeyReusedError,
    PlanningRunDomainError,
    PlanningRunNotFoundError,
    ResourceVersionMismatchError,
    WorkflowRunStateError,
)
from tests.test_planning_draft_api_integration import seed
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_patch import (
    DraftPatch,
    RequestedChangeScope,
    ValidatedDraftScope,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


@pytest.mark.asyncio
async def test_prepare_update_stale_confirm_and_latest_approval_replay() -> None:
    engine = create_database_engine(Settings(environment="test"))
    transactions = PostgreSQLPlanningRunTransactionFactory(create_session_factory(engine))
    runtime = PlanningAIRuntime()
    service = PlanningDraftService(
        transaction_factory=build_draft_transaction_factory(transactions, runtime=runtime)
    )
    approvals = ApprovalService(transaction_factory=transactions, runtime=runtime)
    try:
        actor, run_id = await seed(engine)
        content = json.loads(
            (
                Path(__file__).parents[2] / "ai/tests/fixtures/progressive_planning/en.json"
            ).read_text()
        )
        original = await service.publish_version(
            actor=actor,
            run_id=run_id,
            expected_draft_version=None,
            draft=DraftContent(content=content),
            request_id="draft",
            idempotency_key="draft",
        )
        prepared = await service.prepare_action(
            actor=actor,
            draft_id=original.draft_id,
            expected_draft_version=1,
            anchor_date=date.today() + timedelta(days=7),
            request_id="prepare",
            idempotency_key="prepare",
        )
        replay = await service.prepare_action(
            actor=actor,
            draft_id=original.draft_id,
            expected_draft_version=1,
            anchor_date=date.today() + timedelta(days=7),
            request_id="prepare",
            idempotency_key="prepare",
        )
        assert prepared == replay
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM projects WHERE organization_id=:org"),
                    {"org": actor.organization_id},
                )
                == 0
            )
        content["brief"]["budget"] = {
            "amount": 10000000,
            "currency": "VND",
            "status": "USER_STATED",
            "source_refs": ["message:2"],
        }
        changed = await service.publish_version(
            actor=actor,
            run_id=run_id,
            expected_draft_version=1,
            draft=DraftContent(content=content),
            request_id="edit",
            idempotency_key="edit",
        )
        with pytest.raises(PlanningRunDomainError):
            await approvals.decide(
                actor=actor,
                approval_id=prepared.approval_id,
                decision=ApprovalDecision.APPROVE,
                expected_proposal_version=prepared.proposal_version,
                reason=None,
                request_id="stale",
                idempotency_key="stale",
            )
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM projects WHERE organization_id=:org"),
                    {"org": actor.organization_id},
                )
                == 0
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM audit_events "
                        "WHERE organization_id=:org AND outcome='REJECTED'"
                    ),
                    {"org": actor.organization_id},
                )
                >= 1
            )
        latest = await service.prepare_action(
            actor=actor,
            draft_id=changed.draft_id,
            expected_draft_version=2,
            anchor_date=date.today() + timedelta(days=7),
            request_id="latest",
            idempotency_key="latest",
        )
        assert latest.proposal_id == prepared.proposal_id and latest.proposal_version == 2
        result = await approvals.decide(
            actor=actor,
            approval_id=latest.approval_id,
            decision=ApprovalDecision.APPROVE,
            expected_proposal_version=2,
            reason=None,
            request_id="confirm",
            idempotency_key="confirm",
        )
        duplicate = await approvals.decide(
            actor=actor,
            approval_id=latest.approval_id,
            decision=ApprovalDecision.APPROVE,
            expected_proposal_version=2,
            reason=None,
            request_id="confirm",
            idempotency_key="confirm",
        )
        assert duplicate.created.project_id == result.created.project_id
        terminal = await service.get_snapshot(actor=actor, draft_id=changed.draft_id)
        assert terminal.can_prepare is False
        from app.modules.assistant.adapters.planning_projection import PlanningBlockProjector

        projected = await PlanningBlockProjector(drafts=service, transactions=transactions).project(
            actor,
            {
                "kind": "proposal",
                "workflow_run_id": str(run_id),
                "proposal_id": str(prepared.proposal_id),
                "proposal_version": 1,
                "approval_id": str(prepared.approval_id),
            },
        )
        assert projected["read_only"] is True and projected["can_approve"] is False
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM projects WHERE organization_id=:org"),
                    {"org": actor.organization_id},
                )
                == 1
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM tasks WHERE organization_id=:org"),
                    {"org": actor.organization_id},
                )
                == 1
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT source_draft_version FROM proposal_versions "
                        "WHERE proposal_id=:id AND version_number=2"
                    ),
                    {"id": latest.proposal_id},
                )
                == 2
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_draft_update_and_approval_cannot_apply_outdated_graph() -> None:
    import asyncio
    from dataclasses import replace

    engine = create_database_engine(Settings(environment="test"))
    transactions = PostgreSQLPlanningRunTransactionFactory(create_session_factory(engine))
    runtime = PlanningAIRuntime()
    service = PlanningDraftService(
        transaction_factory=build_draft_transaction_factory(transactions, runtime=runtime)
    )
    approvals = ApprovalService(transaction_factory=transactions, runtime=runtime)
    try:
        actor, run_id = await seed(engine)
        content = DraftContent(
            content=json.loads(
                (
                    Path(__file__).parents[2] / "ai/tests/fixtures/progressive_planning/en.json"
                ).read_text()
            )
        )
        draft = await service.publish_version(
            actor=actor,
            run_id=run_id,
            expected_draft_version=None,
            draft=content,
            request_id="first",
            idempotency_key="first",
        )
        prepared = await service.prepare_action(
            actor=actor,
            draft_id=draft.draft_id,
            expected_draft_version=1,
            anchor_date=date.today() + timedelta(days=7),
            request_id="prepare",
            idempotency_key="prepare",
        )
        update, confirm = await asyncio.gather(
            service.publish_version(
                actor=actor,
                run_id=run_id,
                expected_draft_version=1,
                draft=replace(content, change_summary="Changed draft"),
                request_id="race-edit",
                idempotency_key="race-edit",
            ),
            approvals.decide(
                actor=actor,
                approval_id=prepared.approval_id,
                decision=ApprovalDecision.APPROVE,
                expected_proposal_version=1,
                reason=None,
                request_id="race-confirm",
                idempotency_key="race-confirm",
            ),
            return_exceptions=True,
        )
        assert isinstance(update, PlanningRunDomainError) != isinstance(
            confirm, PlanningRunDomainError
        )
        applied = not isinstance(confirm, BaseException)
        latest = await service.get_snapshot(actor=actor, draft_id=draft.draft_id)
        assert latest.current_version == (1 if applied else 2)
        async with engine.connect() as connection:
            for table in ("projects", "tasks"):
                assert await connection.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE organization_id=:org"),
                    {"org": actor.organization_id},
                ) == int(applied)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_adaptive_save_patch_replay_stale_and_pending_approval() -> None:
    engine = create_database_engine(Settings(environment="test"))
    transactions = PostgreSQLPlanningRunTransactionFactory(create_session_factory(engine))
    service = PlanningDraftService(
        transaction_factory=build_draft_transaction_factory(transactions)
    )
    try:
        actor, run_id = await seed(engine, workflow_version="4.0.0")
        source = f"brief:{run_id}"
        candidate = PlanningDraftCandidate.model_validate(
            {
                "schema_version": "planning-draft-candidate.v1",
                "objective": {
                    "value": "Course launch",
                    "status": "USER_STATED",
                    "source_refs": [source],
                },
                "deliverables": [{"id": "D", "title": "Course", "requiredness": "REQUIRED"}],
                "work_items": [
                    {
                        "plan_item_id": "T",
                        "parent_id": "D",
                        "title": "Publish",
                        "kind": "TASK",
                        "maturity": "OUTLINED",
                    }
                ],
            }
        )

        async def save(request: str) -> AdaptiveDraftReceipt:
            return await service.save_adaptive_candidate(
                actor=actor,
                run_id=run_id,
                candidate=candidate,
                request_id=request,
                idempotency_key="save",
            )

        legacy_actor, legacy_run = await seed(engine)
        with pytest.raises(WorkflowRunStateError, match="adaptive planning workflow"):
            await service.save_adaptive_candidate(
                actor=legacy_actor,
                run_id=legacy_run,
                candidate=candidate,
                request_id="legacy-pin",
                idempotency_key="legacy-pin",
            )
        with pytest.raises(WorkflowRunStateError, match="adaptive draft service"):
            await service.publish_version(
                actor=actor,
                run_id=run_id,
                expected_draft_version=None,
                draft=DraftContent(content={"objective": "Legacy shape"}),
                request_id="wrong-reader",
                idempotency_key="wrong-reader",
            )
        first, concurrent_replay = await asyncio.gather(save("save"), save("duplicate"))
        assert first == concurrent_replay == await save("lost-response")
        assert first.binding.draft_version == 1
        outline = await service.get_snapshot(actor=actor, draft_id=first.binding.draft_id)
        assert not outline.can_prepare
        assert outline.can_edit
        foreign_actor, _ = await seed(engine)
        with pytest.raises(PlanningRunNotFoundError):
            await service.save_adaptive_candidate(
                actor=foreign_actor,
                run_id=run_id,
                candidate=candidate,
                request_id="foreign",
                idempotency_key="save",
            )
        invalid = candidate.model_copy(
            update={
                "objective": candidate.objective.model_copy(update={"source_refs": ("unverified",)})
            }
        )
        other_actor, other_run_id = await seed(engine, workflow_version="4.0.0")
        with pytest.raises(ValueError, match="SOURCE_NOT_PERMITTED"):
            await service.save_adaptive_candidate(
                actor=other_actor,
                run_id=other_run_id,
                candidate=invalid,
                request_id="invalid-source",
                idempotency_key="save",
            )
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM planning_drafts WHERE workflow_run_id=:run"),
                    {"run": other_run_id},
                )
                == 0
            )
        task = first.id_mapping["T"]
        requested = RequestedChangeScope(
            target_ids=(task,),
            operations=("update_item",),
            evidence_refs=(source,),
            field_masks={task: frozenset({"title", "description"})},
        )
        verified = ValidatedDraftScope(
            binding=first.binding,
            target_ids=frozenset((task,)),
            operations=frozenset(("update_item",)),
            source_refs=frozenset((source,)),
            field_masks={task: frozenset({"title", "description"})},
        )

        # Draft v2 preparation is T3. Seed its pending workflow proposal via the actual tables.
        proposal_id, approval_id = await seed_pending_adaptive_approval(engine, actor, run_id)

        async def patch(
            title: str,
            key: str,
            *,
            fingerprint: str | None = None,
            clear_description: bool = False,
        ) -> AdaptiveDraftReceipt:
            binding = (
                first.binding
                if fingerprint is None
                else first.binding.model_copy(update={"fingerprint": fingerprint})
            )
            edit: dict[str, object] = {"op": "update_item", "target_id": task, "title": title}
            if clear_description:
                edit["description"] = None
            return await service.patch_adaptive_draft(
                actor=actor,
                run_id=run_id,
                patch=DraftPatch.model_validate(
                    {
                        "binding": binding,
                        "operations": [edit],
                    }
                ),
                requested_scope=requested,
                verified_scope=replace(verified, binding=binding),
                request_id=key,
                idempotency_key=key,
            )

        with pytest.raises(ResourceVersionMismatchError):
            await patch("Launch", "wrong-fingerprint", fingerprint="0" * 64)
        with pytest.raises(WorkflowRunStateError):
            await service.publish_version(
                actor=actor,
                run_id=run_id,
                expected_draft_version=1,
                draft=DraftContent(content={"objective": "Replace entire draft"}),
                request_id="legacy-overwrite",
                idempotency_key="legacy-overwrite",
            )
        unchanged = await patch(" Publish ", "same")
        assert unchanged.no_op and unchanged.binding == first.binding
        with pytest.raises(IdempotencyKeyReusedError):
            await patch("Publish", "same", clear_description=True)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT status FROM approvals WHERE id=:id"), {"id": approval_id}
                )
                == "PENDING"
            )
        changed = await patch("Launch", "change")
        assert changed.binding.draft_version == 2
        assert [change.target_ids for change in changed.diff] == [(task,)]
        assert changed == await patch("Launch", "change")
        assert first == await save("replay-after-patch")
        with pytest.raises(ResourceVersionMismatchError):
            await patch("Stale", "stale")
        with pytest.raises(IdempotencyKeyReusedError):
            await patch("Different", "change")
        latest = await service.get_snapshot(actor=actor, draft_id=first.binding.draft_id)
        assert latest.draft_version == 2
        original = await service.get_snapshot(
            actor=actor, draft_id=first.binding.draft_id, version=1
        )
        assert original.fingerprint == first.binding.fingerprint
        assert latest.fingerprint == changed.binding.fingerprint
        assert latest.content.validation["revision"] == {
            "evidence_refs": [source],
            "write_set": [{"collection": "work_items", "target_ids": [str(task)]}],
        }
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT status FROM approvals WHERE id=:id"), {"id": approval_id}
                )
                == "SUPERSEDED"
            )
            assert (
                await connection.scalar(
                    text("SELECT status FROM proposals WHERE id=:id"), {"id": proposal_id}
                )
                == "STALE"
            )
    finally:
        await engine.dispose()


async def seed_pending_adaptive_approval(
    engine: AsyncEngine, actor: AuthenticatedActor, run_id: UUID
) -> tuple[UUID, UUID]:
    proposal_id, version_id, approval_id = uuid4(), uuid4(), uuid4()
    args = {
        "proposal": proposal_id,
        "version": version_id,
        "approval": approval_id,
        "run": run_id,
        "org": actor.organization_id,
        "member": actor.membership_id,
    }
    async with engine.begin() as connection:
        for statement in (
            "INSERT INTO proposals (id,organization_id,workflow_run_id,status)"
            " VALUES (:proposal,:org,:run,'READY_FOR_DECISION')",
            "INSERT INTO proposal_versions (id,organization_id,proposal_id,version_number,"
            "created_by_membership_id,content,schema_version)"
            " VALUES (:version,:org,:proposal,1,:member,'{}','planning-draft.v2')",
            "INSERT INTO approvals (id,organization_id,proposal_id,proposal_version_number)"
            " VALUES (:approval,:org,:proposal,1)",
            "UPDATE proposals SET approval_id=:approval WHERE id=:proposal",
        ):
            await connection.execute(text(statement), args)
    return proposal_id, approval_id


@pytest.mark.asyncio
async def test_prepare_and_apply_adaptive_review_atomically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
    from app.modules.identity.adapters.current_actor import CurrentActorResolver
    from app.modules.identity.application.current_actor_service import CurrentActorService
    from app.modules.planning_runs.adapters.ai_runtime import build_planning_job_handlers
    from app.modules.planning_runs.api.schemas import ProposalVersionResponse
    from app.modules.planning_runs.application.job_service import JobService
    from app.modules.planning_runs.application.proposal_service import ProposalService
    from app.modules.planning_runs.application.run_service import PlanningRunService
    from app.modules.planning_runs.domain.drafts import AdaptiveEditSelection, AdaptivePreparation
    from app.modules.planning_runs.domain.models import (
        PlanningRunForbiddenError,
        ProposalValidationError,
    )
    from app.modules.reporting.adapters.transaction import ReportTransactions
    from app.modules.reporting.domain.commands import CaptureReportCommand
    from app.modules.reporting.domain.periods import ReportKind, normalize_period
    from app.modules.work.adapters.project_repository import SqlAlchemyProjectTransactionFactory
    from app.modules.work.application.project_service import ProjectService
    from app.modules.work.domain.projects import ProjectNotFoundError
    from work_management_ai.workflows.planning.adaptive_materialization import MaterializationScope
    from work_management_ai.workflows.planning.adaptive_patch import DraftScopeSelection

    engine = create_database_engine(Settings(environment="test"))
    sessions = create_session_factory(engine)
    transactions = PostgreSQLPlanningRunTransactionFactory(sessions)
    runtime = PlanningAIRuntime()
    service = PlanningDraftService(
        transaction_factory=build_draft_transaction_factory(transactions, runtime=runtime),
    )
    proposals = ProposalService(transaction_factory=transactions, runtime=runtime)
    approval = ApprovalService(transaction_factory=transactions, runtime=runtime)
    try:
        actor, run_id = await seed(engine, workflow_version="4.0.0")
        candidate = PlanningDraftCandidate.model_validate(
            {
                "schema_version": "planning-draft-candidate.v1",
                "horizon_days": 7,
                "objective": {
                    "value": "Course launch",
                    "status": "USER_STATED",
                    "source_refs": [f"brief:{run_id}"],
                },
                "deliverables": [
                    {
                        "id": "D",
                        "title": "Course",
                        "requiredness": "REQUIRED",
                        "acceptance_criteria": [
                            {"id": "DC", "statement": "Available", "requiredness": "REQUIRED"}
                        ],
                    },
                    {"id": "Later", "title": "Follow-up", "requiredness": "OPTIONAL"},
                ],
                "milestones": [
                    {
                        "id": "M",
                        "title": "Course available",
                        "deliverable_ids": ["D"],
                        "target_day": 2,
                    }
                ],
                "work_items": [
                    {
                        "plan_item_id": "T",
                        "parent_id": "D",
                        "title": "Publish",
                        "kind": "TASK",
                        "maturity": "DETAILED",
                        "schedule": {"start_day": 0, "end_day": 2},
                        "estimated_effort_hours": 4,
                        "acceptance_criteria": [
                            {"id": "TC", "statement": "URL works", "requiredness": "REQUIRED"}
                        ],
                    },
                    {
                        "plan_item_id": "F",
                        "parent_id": "Later",
                        "title": "Future edits",
                        "kind": "TASK",
                        "maturity": "OUTLINED",
                    },
                ],
                "assumptions": [
                    {
                        "id": "A",
                        "statement": "Private note",
                        "reason": "Private",
                        "verification": "Confirm",
                    }
                ],
            }
        )
        saved = await service.save_adaptive_candidate(
            actor=actor,
            run_id=run_id,
            candidate=candidate,
            request_id="draft",
            idempotency_key="draft",
        )
        anchor = date.today() + timedelta(days=7)
        binding = saved.binding

        async def prepare(
            ids: tuple[UUID, ...],
            key: str,
            *,
            fingerprint: str | None = None,
        ) -> PreparedPlanningAction:
            return await service.prepare_action(
                actor=actor,
                draft_id=binding.draft_id,
                expected_draft_version=1,
                anchor_date=anchor,
                request_id=key,
                idempotency_key=key,
                adaptive=AdaptivePreparation(
                    binding=binding
                    if fingerprint is None
                    else binding.model_copy(update={"fingerprint": fingerprint}),
                    scope=MaterializationScope(horizon_days=7, selected_item_ids=ids),
                ),
            )

        invalid_actor, invalid_run = await seed(engine, workflow_version="4.0.0")
        long_objective = candidate.objective.model_copy(
            update={
                "value": "x" * 161,
                "source_refs": (f"brief:{invalid_run}",),
            }
        )
        invalid_saved = await service.save_adaptive_candidate(
            actor=invalid_actor,
            run_id=invalid_run,
            candidate=candidate.model_copy(update={"objective": long_objective}),
            request_id="long-name-draft",
            idempotency_key="long-name-draft",
        )
        with pytest.raises(ProposalValidationError) as invalid_title:
            await service.prepare_action(
                actor=invalid_actor,
                draft_id=invalid_saved.binding.draft_id,
                expected_draft_version=1,
                anchor_date=anchor,
                request_id="long-name",
                idempotency_key="long-name",
                adaptive=AdaptivePreparation(
                    binding=invalid_saved.binding,
                    scope=MaterializationScope(horizon_days=7),
                ),
            )
        assert "BUSINESS_FIELDS_INVALID" in {f.code for f in invalid_title.value.findings}
        with pytest.raises(ResourceVersionMismatchError):
            await prepare((saved.id_mapping["T"],), "wrong-fingerprint", fingerprint="0" * 64)
        with pytest.raises(ProposalValidationError) as invalid:
            await prepare((saved.id_mapping["F"],), "ineligible")
        assert "SCHEDULE_REQUIRED" in {f.code for f in invalid.value.findings}
        result, replay = await asyncio.gather(
            prepare((saved.id_mapping["T"],), "prepare"),
            prepare((saved.id_mapping["T"],), "prepare"),
        )
        assert result == replay
        with pytest.raises(IdempotencyKeyReusedError):
            await prepare((saved.id_mapping["F"],), "prepare")
        proposal, version = await proposals.get_proposal_version(
            actor=actor,
            proposal_id=result.proposal_id,
            version_number=1,
        )
        wire = ProposalVersionResponse.from_domain(proposal, version).model_dump_json()
        review = version.planning_review
        assert review is not None and result.review_fingerprint == review.fingerprint
        assert review.binding == binding and review.calendar_anchor == anchor
        with pytest.raises(DBAPIError, match="adaptive planning reviews are immutable"):
            async with engine.begin() as connection:
                await connection.execute(
                    text("UPDATE proposal_versions SET content='{}' WHERE proposal_id=:pid"),
                    {"pid": result.proposal_id},
                )
        assert review.selected_item_ids == (saved.id_mapping["T"],)
        assert review.remaining_item_ids == (saved.id_mapping["F"],)
        assert (
            "planning-review.v1" in wire
            and "Private note" not in wire
            and f"brief:{run_id}" not in wire
        )
        outsider, _ = await seed(engine)
        with pytest.raises((PlanningRunNotFoundError, PlanningRunForbiddenError)):
            await proposals.get_proposal_version(
                actor=outsider, proposal_id=result.proposal_id, version_number=1
            )
        with pytest.raises(WorkflowRunStateError):
            await proposals.edit_proposal(
                actor=actor,
                proposal_id=result.proposal_id,
                expected_version=1,
                content=version.content,
                request_id="edit",
                idempotency_key="edit",
            )
        async with engine.connect() as connection:
            org = {"org": actor.organization_id}
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM approvals WHERE organization_id=:org "
                        "AND status='PENDING'"
                    ),
                    org,
                )
                == 1
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM proposal_versions WHERE organization_id=:org"), org
                )
                == 1
            )
            for table in ("projects", "tasks"):
                assert (
                    await connection.scalar(
                        text(f"SELECT count(*) FROM {table} WHERE organization_id=:org"), org
                    )
                    == 0
                )
        from app.modules.planning_runs.adapters import repository as planning_repository

        async def fail_after_business_writes(*args: object, **kwargs: object) -> None:
            raise RuntimeError("simulated final write failure")

        async def approve() -> ApprovalDecisionResult:
            return await approval.decide(
                actor=actor,
                approval_id=result.approval_id,
                decision=ApprovalDecision.APPROVE,
                expected_proposal_version=result.proposal_version,
                reason=None,
                request_id="approve",
                idempotency_key="approve",
            )

        from app.modules.organization.domain.roles import MembershipRole
        from app.modules.planning_runs.domain.models import ProposalStaleError

        colleague_user, colleague_id = uuid4(), uuid4()
        employee_user, employee_id = uuid4(), uuid4()
        async with engine.begin() as connection:
            for user_id, member_id, role in (
                (colleague_user, colleague_id, "MANAGER"),
                (employee_user, employee_id, "EMPLOYEE"),
            ):
                await connection.execute(
                    text(
                        "INSERT INTO users (id,email_normalized,email_display,"
                        "display_name,password_hash) VALUES (:id,:email,:email,'Reader','hash')"
                    ),
                    {"id": user_id, "email": f"{user_id.hex}@example.test"},
                )
                await connection.execute(
                    text(
                        "INSERT INTO memberships (id,organization_id,user_id,role) "
                        "VALUES (:id,:org,:user,:role)"
                    ),
                    {"id": member_id, "org": actor.organization_id, "user": user_id, "role": role},
                )
        colleague = replace(actor, user_id=colleague_user, membership_id=colleague_id)
        employee = replace(
            actor, user_id=employee_user, membership_id=employee_id, role=MembershipRole.EMPLOYEE
        )
        with pytest.raises((PlanningRunForbiddenError, PlanningRunNotFoundError)):
            await approval.decide(
                actor=colleague,
                approval_id=result.approval_id,
                decision=ApprovalDecision.APPROVE,
                expected_proposal_version=result.proposal_version,
                reason=None,
                request_id="other-manager",
                idempotency_key="other-manager",
            )
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT status FROM approvals WHERE id=:id"), {"id": result.approval_id}
                )
                == "PENDING"
            )
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE memberships SET is_active=false WHERE id=:mid"),
                {"mid": actor.membership_id},
            )
        with pytest.raises(PlanningRunForbiddenError):
            await approve()
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE memberships SET is_active=true WHERE id=:mid"),
                {"mid": actor.membership_id},
            )
            await connection.execute(
                text(
                    "UPDATE workflow_checkpoints SET state=jsonb_set(state,'{review_fingerprint}',"
                    "to_jsonb(CAST(:digest AS text))) WHERE workflow_run_id=:run "
                    "AND node='await_manager_decision'"
                ),
                {"run": run_id, "digest": "0" * 64},
            )
        with pytest.raises(ProposalStaleError):
            await approve()
        result = await prepare((saved.id_mapping["T"],), "prepare-after-stale")
        with monkeypatch.context() as patch:
            patch.setattr(
                planning_repository, "capture_project_baselines", fail_after_business_writes
            )
            with pytest.raises(RuntimeError, match="simulated final write failure"):
                await approve()
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM projects WHERE organization_id=:org"),
                    {"org": actor.organization_id},
                )
                == 0
            )
        applied = await approve()
        assert (await approve()).created == applied.created
        target = saved.id_mapping["T"]
        runs = PlanningRunService(transaction_factory=transactions, runtime=runtime)
        with pytest.raises(WorkflowRunStateError, match="decided plans"):
            await runs.post_manager_message(
                actor=actor,
                run_id=run_id,
                message="Rename the task",
                adaptive_edit=AdaptiveEditSelection(
                    binding=binding,
                    scope=DraftScopeSelection(
                        target_ids=(target,),
                        operations=("update_item",),
                        field_masks={target: frozenset({"title"})},
                    ),
                ),
                request_id="edit-after-approval",
                idempotency_key="edit-after-approval",
            )
        actors = CurrentActorResolver(
            CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        )
        rolled_back = Settings(environment="test", adaptive_planning_enabled=False)
        worker = JobService(
            transaction_factory=transactions,
            handlers=build_planning_job_handlers(rolled_back, transactions, actors),
            organization_scopes={actor.organization_id},
        )
        assert await worker.run_once("adaptive-finalizer", actor.organization_id)
        assert (await runs.get_workflow_run(actor=actor, run_id=run_id)).status.value == "COMPLETED"
        project_id = applied.created.project_id
        assert project_id is not None and len(applied.created.task_ids) == 1
        projects = ProjectService(
            SqlAlchemyProjectTransactionFactory(create_session_factory(engine))
        )
        outline = await projects.get_approved_plan_outline(actor=actor, project_id=project_id)
        assert outline is not None
        assert outline.task_ids_by_plan_item == {saved.id_mapping["T"]: applied.created.task_ids[0]}
        assert outline.milestone_ids_by_plan_item == {
            saved.id_mapping["M"]: applied.created.milestone_ids[0]
        }
        assert outline.remaining_item_ids == (saved.id_mapping["F"],)
        assert outline.approval_id == result.approval_id
        assert "Private note" not in outline.model_dump_json()
        assert (
            await projects.get_approved_plan_outline(actor=colleague, project_id=project_id)
            == outline
        )
        with pytest.raises(PlanningRunNotFoundError):
            await service.get_snapshot(actor=colleague, draft_id=binding.draft_id)
        with pytest.raises(ProjectNotFoundError):
            await projects.get_approved_plan_outline(actor=employee, project_id=project_id)
        with pytest.raises(ProjectNotFoundError):
            await projects.get_approved_plan_outline(actor=outsider, project_id=project_id)
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE tasks SET status='DONE', version=version+1 WHERE id=:task"),
                {"task": applied.created.task_ids[0]},
            )
        report_transactions = ReportTransactions(create_session_factory(engine), "UTC")
        async with report_transactions(colleague) as repository:
            await repository.authenticate()
            await repository.authorize_project(project_id)
            now = await repository.captured_at()
            report = await repository.snapshot_reader.capture(
                CaptureReportCommand(
                    report_id=uuid4(),
                    snapshot_id=uuid4(),
                    project_id=project_id,
                    captured_at=now,
                    period=normalize_period(ReportKind.DAILY, now.date(), "UTC", now),
                )
            )
        assert report.verified_hash()
        assert report.metrics["tasks.status.done_count"].value == 1
        report_outline = next(
            source for source in report.sources if source.resource_type == "APPROVED_PLAN_OUTLINE"
        )
        assert report_outline.facts["remaining_items"] == ["Future edits"]
        assert report_outline.facts["completion_assessment"] == "UNVERIFIED"
        assert "APPROVED_SCOPE_COMPLETION_UNVERIFIED" in report.limitations
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["vi", "en"])
async def test_adaptive_skills_lifecycle_through_partial_approval(
    locale: Literal["vi", "en"], monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime
    from decimal import Decimal

    from app.modules.assistant.adapters.risk_tools import RiskBlockProjector, RiskToolAdapter
    from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
    from app.modules.identity.adapters.current_actor import CurrentActorResolver
    from app.modules.identity.application.current_actor_service import CurrentActorService
    from app.modules.planning_runs.adapters import adaptive_mock
    from app.modules.planning_runs.adapters.ai_runtime import build_planning_job_handlers
    from app.modules.planning_runs.adapters.live_plan_repair import LivePlanRepairRepository
    from app.modules.planning_runs.adapters.review_signals import PlanningRiskReviewSignals
    from app.modules.planning_runs.application.job_service import JobService
    from app.modules.planning_runs.application.run_service import PlanningRunService
    from app.modules.planning_runs.domain.drafts import AdaptiveEditSelection, AdaptivePreparation
    from app.modules.planning_runs.domain.models import ApprovalStateConflictError
    from app.modules.progress.domain.completion import CriterionAttestation
    from app.modules.risk.adapters.repository import RiskTransactions
    from app.modules.risk.application.read_service import RiskReadService
    from app.modules.risk.application.risk_service import RiskService
    from app.modules.risk.domain.assessments import RiskInputs, RiskJudgment, RiskObservation
    from app.modules.work.adapters.project_repository import SqlAlchemyProjectTransactionFactory
    from app.modules.work.adapters.task_repository import SqlAlchemyTaskTransactionFactory
    from app.modules.work.application.project_service import ProjectService
    from app.modules.work.application.task_service import TaskService
    from app.modules.work.domain.tasks import TaskStatus
    from work_management_ai.agents.risk.contracts import RiskExplanation
    from work_management_ai.runtime.contracts import (
        ActorReference,
        AgentBudget,
        AgentHandoffV2,
        AgentId,
        AgentRunStatus,
        ContextReference,
        DelegationBrief,
        GoalDirectedAgentResult,
        WorkEvidenceResponseBlock,
    )
    from work_management_ai.schemas.adaptive_planning import PlanningDraftV2
    from work_management_ai.workflows.planning import adaptive_graph
    from work_management_ai.workflows.planning.adaptive_materialization import MaterializationScope
    from work_management_ai.workflows.planning.adaptive_patch import DraftScopeSelection
    from work_management_ai.workflows.planning.planning_review_signals import ReviewSignalResult

    objective = "Ra mắt khóa học thí điểm" if locale == "vi" else "Launch the pilot course"
    revised = "Ra mắt khóa học có phụ đề" if locale == "vi" else "Launch the captioned course"
    criterion = "Phụ đề hiển thị đúng" if locale == "vi" else "Captions render correctly"
    first_title = "Khóa học" if locale == "vi" else "Course"
    later_title = "Báo cáo nghiệm thu" if locale == "vi" else "Acceptance report"
    loaded: list[str] = []
    original_loader = adaptive_graph.load_adaptive_skill

    def observe_skill(reference: str, admitted: tuple[str, ...]) -> str | None:
        instructions = original_loader(reference, admitted)
        if instructions:
            loaded.append(reference)
        return instructions

    def scripted_turn(payload: dict[str, Any]) -> dict[str, object]:
        scope = payload.get("authorized_scope")
        if scope is not None:
            targets = scope["target_ids"]
            operation = scope["operations"][0]
            if operation == "update_objective":
                change = {
                    "op": operation,
                    "target_id": targets[0],
                    "objective": {
                        "value": revised,
                        "status": "USER_STATED",
                        "source_refs": scope["evidence_refs"],
                    },
                }
            else:
                change = {
                    "op": operation,
                    "target_id": targets[0],
                    "criterion_id": targets[1],
                    "statement": criterion,
                }
            return {
                "patch": {"binding": payload["binding"], "operations": [change]},
                "requested_scope": scope,
            }
        source = payload["verified_facts"]["initial_goal_source"]
        return {
            "draft": {
                "schema_version": "planning-draft-candidate.v1",
                "objective": {"value": objective, "status": "USER_STATED", "source_refs": [source]},
                "horizon_days": 7,
                "deliverables": [
                    {
                        "id": key,
                        "title": title,
                        "requiredness": "REQUIRED",
                        "acceptance_criteria": [
                            {
                                "id": f"{key}-criteria",
                                "statement": title,
                                "requiredness": "REQUIRED",
                            }
                        ],
                    }
                    for key, title in (("course", first_title), ("report", later_title))
                ],
                "milestones": [
                    {
                        "id": "pilot",
                        "title": first_title,
                        "deliverable_ids": ["course"],
                        "target_day": 2,
                    }
                ],
                "work_items": [
                    {
                        "plan_item_id": "start",
                        "parent_id": "course",
                        "title": first_title,
                        "kind": "TASK",
                        "maturity": "DETAILED",
                        "estimated_effort_hours": 4,
                        "schedule": {"start_day": 0, "end_day": 2},
                        "acceptance_criteria": [
                            {
                                "id": "start-criteria",
                                "statement": first_title,
                                "requiredness": "REQUIRED",
                            }
                        ],
                    },
                    {
                        "plan_item_id": "finish",
                        "parent_id": "report",
                        "title": later_title,
                        "kind": "WORK_PACKAGE",
                        "maturity": "OUTLINED",
                    },
                ],
            }
        }

    monkeypatch.setattr(adaptive_mock, "adaptive_fixture", scripted_turn)
    monkeypatch.setattr(adaptive_graph, "load_adaptive_skill", observe_skill)
    settings = Settings(environment="test", ai_provider="mock", adaptive_planning_enabled=False)
    engine = create_database_engine(settings)
    try:
        actor, _ = await seed(engine)
        sessions = create_session_factory(engine)
        transactions = PostgreSQLPlanningRunTransactionFactory(sessions)
        runtime = PlanningAIRuntime(adaptive_enabled=True)
        runs = PlanningRunService(transaction_factory=transactions, runtime=runtime)
        drafts = PlanningDraftService(
            transaction_factory=build_draft_transaction_factory(transactions, runtime=runtime)
        )
        approvals = ApprovalService(transaction_factory=transactions, runtime=runtime)
        actors = CurrentActorResolver(
            CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        )
        worker = JobService(
            transaction_factory=transactions,
            handlers=build_planning_job_handlers(settings, transactions, actors),
            organization_scopes={actor.organization_id},
        )
        started = await runs.create_planning_run(
            actor=actor,
            message=objective,
            locale=locale,
            request_id="create",
            idempotency_key="create",
            planning_agent_version="2.1.0",
        )
        run_id = started.run.id
        assert await worker.run_once("t6", actor.organization_id)
        events = (await runs.get_workflow_run_snapshot(actor=actor, run_id=run_id)).events
        publish = next(event for event in events if event.event_type == "planning.draft.created")
        draft_id = UUID(str(publish.public_payload["draft_id"]))

        async def read() -> tuple[DraftBinding, PlanningDraftV2]:
            snapshot = await drafts.get_snapshot(actor=actor, draft_id=draft_id)
            return (
                DraftBinding(
                    draft_id=draft_id,
                    draft_version=snapshot.draft_version,
                    fingerprint=snapshot.fingerprint,
                ),
                PlanningDraftV2.model_validate(snapshot.content.content),
            )

        async def prepare(binding: DraftBinding, task_id: UUID, key: str) -> PreparedPlanningAction:
            return await drafts.prepare_action(
                actor=actor,
                draft_id=draft_id,
                expected_draft_version=binding.draft_version,
                anchor_date=date.today() + timedelta(days=7),
                request_id=key,
                idempotency_key=key,
                adaptive=AdaptivePreparation(
                    binding=binding,
                    scope=MaterializationScope(horizon_days=7, selected_item_ids=(task_id,)),
                ),
            )

        async def approve(review: PreparedPlanningAction, key: str) -> ApprovalDecisionResult:
            return await approvals.decide(
                actor=actor,
                approval_id=review.approval_id,
                decision=ApprovalDecision.APPROVE,
                expected_proposal_version=review.proposal_version,
                reason=None,
                request_id=key,
                idempotency_key=key,
            )

        async def edit(binding: DraftBinding, scope: DraftScopeSelection, message: str) -> None:
            await runs.post_manager_message(
                actor=actor,
                run_id=run_id,
                message=message,
                request_id=message,
                idempotency_key=message,
                adaptive_edit=AdaptiveEditSelection(binding=binding, scope=scope),
            )
            assert await worker.run_once("t6", actor.organization_id)

        original, initial = await read()
        task, later = initial.work_items
        old_review = await prepare(original, task.plan_item_id, "review-v1")
        await edit(
            original,
            DraftScopeSelection(
                target_ids=(draft_id,),
                operations=("update_objective",),
                field_masks={draft_id: frozenset({"objective"})},
            ),
            revised,
        )
        second, changed_goal = await read()
        assert (
            changed_goal.objective.value == revised
            and changed_goal.work_items == initial.work_items
        )
        with pytest.raises(ApprovalStateConflictError):
            await approve(old_review, "stale")
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM projects WHERE organization_id = :org"),
                    {"org": actor.organization_id},
                )
                == 0
            )
        deliverable = initial.deliverables[0]
        criterion_id = deliverable.acceptance_criteria[0].id
        await edit(
            second,
            DraftScopeSelection(
                target_ids=(deliverable.id, criterion_id),
                operations=("update_acceptance",),
                field_masks={criterion_id: frozenset({"statement"})},
            ),
            criterion,
        )
        final, revised_draft = await read()
        assert [
            (binding.draft_id, binding.draft_version) for binding in (original, second, final)
        ] == [(draft_id, 1), (draft_id, 2), (draft_id, 3)]
        assert revised_draft.work_items == initial.work_items
        assert revised_draft.deliverables[1] == initial.deliverables[1]
        assert revised_draft.deliverables[0].acceptance_criteria[0].statement == criterion
        assert loaded == [
            "construct_project_plan@1",
            "maintain_project_plan@1",
            "maintain_project_plan@1",
        ]
        latest = await prepare(final, task.plan_item_id, "review-v3")
        applied = await approve(latest, "approve-v3")
        project_id = applied.created.project_id
        assert project_id is not None
        projects = ProjectService(
            SqlAlchemyProjectTransactionFactory(create_session_factory(engine))
        )
        outline = await projects.get_approved_plan_outline(actor=actor, project_id=project_id)
        assert outline is not None and outline.draft_binding == final
        assert outline.task_ids_by_plan_item == {task.plan_item_id: applied.created.task_ids[0]}
        assert outline.remaining_item_ids == (later.plan_item_id,)
        assert outline.outline.deliverables[1].requiredness == "REQUIRED"
        assert outline.completion_context()["completion_assessment"] == "UNVERIFIED"
        live_task_id = applied.created.task_ids[0]
        blocker_id = uuid4()
        async with engine.begin() as connection:
            week_id = await connection.scalar(
                text("SELECT project_week_id FROM tasks WHERE id=:task"), {"task": live_task_id}
            )
            assert isinstance(week_id, UUID)
            await connection.execute(
                text(
                    "INSERT INTO blockers (id, organization_id, task_id, created_by_membership_id,"
                    "version, severity, status, archived, payload, created_at, updated_at) "
                    "VALUES (:id,:org,:task,:member,1,'HIGH','OPEN',false,"
                    "CAST(:payload AS JSONB),now(),now())"
                ),
                {
                    "id": blocker_id,
                    "org": actor.organization_id,
                    "task": live_task_id,
                    "member": actor.membership_id,
                    "payload": json.dumps({"text": "Caption review delayed"}),
                },
            )
        async with transactions(actor) as transaction:
            progress = await LivePlanRepairRepository(
                transaction.session
            ).read_deliverable_progress(actor, project_id)
        assert progress.outline_available
        assert progress.deliverables[0].tasks[0].task_id == applied.created.task_ids[0]
        assert progress.deliverables[0].tasks[0].open_blocker_ids == (blocker_id,)
        assert progress.deliverables[1].remaining_plan_item_ids == (later.plan_item_id,)
        assert progress.deliverables[1].criteria[0].status == "MISSING_EVIDENCE"
        assert progress.completion_assessment is not None
        assert progress.completion_assessment.status == "INCOMPLETE"
        assert progress.completion_assessment.deliverables[0].unfinished_task_ids == (live_task_id,)

        class ReviewRisk:
            async def assess(self, inputs: RiskInputs) -> tuple[RiskJudgment, str]:
                blocker = next(fact for fact in inputs.facts if fact.kind == "BLOCKER")
                return RiskJudgment(
                    score=Decimal(85),
                    rationale=criterion,
                    observations=(RiskObservation(text=criterion, source_ids=(blocker.id,)),),
                ), "test-review-risk"

        risk_transactions = RiskTransactions(sessions)
        risk = RiskService(risk_transactions, ReviewRisk())
        await risk.request_refresh(actor, live_task_id, str(uuid4()))
        assert await risk.run_once(actor)
        reads = RiskReadService(risk_transactions)
        context = await reads.read(actor, live_task_id)
        pin = ContextReference(
            reference_id=uuid4(),
            organization_id=actor.organization_id,
            resource_type="RISK_CONTEXT",
            resource_id=live_task_id,
            version=context.task_version,
            fingerprint=context.fingerprint,
            observed_at=datetime.now(UTC),
        )
        signals = PlanningRiskReviewSignals(transactions, "UTC")
        task_service = TaskService(SqlAlchemyTaskTransactionFactory(sessions))
        before_signal = await task_service.get_task(actor=actor, task_id=live_task_id)
        observed = await signals.from_risk_reference(actor, pin, project_id=project_id)
        assert observed.suggestion is not None
        suggestion = observed.suggestion
        assert suggestion.signal.blocker_source_id == f"blocker:{blocker_id}:v1"
        assert await signals.from_risk_reference(actor, pin, project_id=project_id) == observed
        assert await signals.evaluate_review_signal(actor, suggestion.signal) == suggestion
        assert (
            await signals.evaluate_review_signal(
                replace(actor, organization_id=uuid4()), suggestion.signal
            )
            is None
        )
        assert (
            await signals.evaluate_review_signal(
                actor, suggestion.signal.model_copy(update={"project_id": uuid4()})
            )
            is None
        )
        assert await task_service.get_task(actor=actor, task_id=live_task_id) == before_signal

        handoff = AgentHandoffV2(
            orchestration_run_id=uuid4(),
            parent_agent_run_id=uuid4(),
            target_agent_id=AgentId.RISK,
            target_agent_version="2.0.0",
            actor=ActorReference(
                organization_id=actor.organization_id, membership_id=actor.membership_id
            ),
            brief=DelegationBrief(objective=criterion, expected_result=criterion),
            context_references=(),
            source_turn_ref=uuid4(),
            locale=locale,
            timezone="UTC",
            budget=AgentBudget(max_iterations=3, max_tool_calls=2, timeout_seconds=20),
            step_id="review",
            idempotency_key="review",
        )
        delivered = GoalDirectedAgentResult(
            agent_id=AgentId.RISK,
            agent_version=handoff.target_agent_version,
            status=AgentRunStatus.COMPLETED,
            resolved_action="risk.explain",
            typed_output={
                **context.model_dump(mode="json"),
                "explanation": RiskExplanation(
                    observation_explanations=(),
                    limitations=(),
                    recommendations=(),
                    replan_requested=False,
                ).model_dump(mode="json"),
                "fallback": False,
            },
            evidence=(pin,),
            stop_reason="COMPLETED",
        )
        disabled = RiskToolAdapter(actors=actors, tasks=task_service, reads=reads)
        assert await disabled.with_planning_review(handoff, delivered) == delivered
        no_suggestion = delivered.model_copy(
            update={
                "typed_output": {
                    **delivered.typed_output,
                    "planning_review": ReviewSignalResult(status="NO_SUGGESTION").model_dump(
                        mode="json"
                    ),
                }
            }
        )
        await disabled.revalidate_goal_result(handoff.actor, no_suggestion)
        enabled = RiskToolAdapter(
            actors=actors,
            tasks=task_service,
            reads=reads,
            review_signals=signals,
        )
        enriched = await enabled.with_planning_review(handoff, delivered)
        assert (
            ReviewSignalResult.model_validate(enriched.typed_output["planning_review"]) == observed
        )
        assert not enriched.proposed_actions and enriched.requested_handoff is None
        await enabled.revalidate_goal_result(handoff.actor, enriched)
        block = WorkEvidenceResponseBlock(
            summary=criterion, evidence=(suggestion.public_reference(),)
        ).model_dump(mode="json")
        projector = RiskBlockProjector(reads, signals)
        assert await projector.project(actor, block) == block

        async with transactions(actor) as transaction:
            repair = await transaction.repository.prepare_live_schedule_repair(
                actor=actor,
                project_id=project_id,
                scope=ScheduleRepairScope(task_ids=(live_task_id,), week_ids=(week_id,)),
                patch=(ScheduleTaskChange(task_id=live_task_id, estimated_effort_hours=5),),
                request_id="live-repair",
                idempotency_key="live-repair",
            )
        assert repair.approval_id is not None
        assert repair.review.affected_deliverables[0].title == first_title
        live_decision = await approvals.decide(
            actor=actor,
            approval_id=repair.approval_id,
            decision=ApprovalDecision.APPROVE,
            expected_proposal_version=1,
            reason=None,
            request_id="approve-repair",
            idempotency_key="approve-repair",
        )
        assert live_decision.schedule_repair is not None
        assert live_decision.schedule_repair.updated_task_ids == (live_task_id,)
        assert (
            await projects.get_approved_plan_outline(actor=actor, project_id=project_id) == outline
        )
        async with transactions(actor) as transaction:
            after_repair = await transaction.repository.read_deliverable_progress(
                actor=actor, project_id=project_id
            )
        assert after_repair.deliverables[0].tasks[0].estimated_effort_hours == 5
        assert after_repair.deliverables[0].tasks[0].open_blocker_ids == (blocker_id,)
        assert after_repair.completion_assessment is not None
        assert after_repair.completion_assessment.status == "INCOMPLETE"
        assert (
            after_repair.completion_assessment.outline_source
            == progress.completion_assessment.outline_source
        )
        assert (
            await signals.from_risk_reference(actor, pin, project_id=project_id)
        ).status == "UNKNOWN"
        assert not await signals.verify_reference(actor, suggestion.reference())
        assert (await projector.project(actor, block))["kind"] == "safe_error"
        started = await task_service.transition_task(
            actor=actor,
            task_id=live_task_id,
            target=TaskStatus.IN_PROGRESS,
            expected_version=2,
            request_id="task-start",
            idempotency_key="task-start",
        )
        done = await task_service.transition_task(
            actor=actor,
            task_id=live_task_id,
            target=TaskStatus.DONE,
            expected_version=started.task.version,
            request_id="task-done",
            idempotency_key="task-done",
            attestations=tuple(
                CriterionAttestation(criterion_id, 1, True)
                for criterion_id in applied.created.acceptance_criterion_ids
            ),
        )
        async with transactions(actor) as transaction:
            completed_progress = await transaction.repository.read_deliverable_progress(
                actor=actor, project_id=project_id
            )
        assert completed_progress.deliverables[0].tasks[0].criteria[0].status == "ATTESTED"
        assert completed_progress.deliverables[0].criteria[0].status == "MISSING_EVIDENCE"
        assessment = completed_progress.completion_assessment
        assert assessment is not None and assessment.status == "INCOMPLETE"
        assert assessment.outline_source.proposal_id == outline.proposal_id
        assert assessment.outline_source.proposal_version == outline.proposal_version
        assert assessment.deliverables[0].unfinished_task_ids == ()
        assert assessment.deliverables[1].remaining_plan_item_ids == (later.plan_item_id,)
        assert any(item.status == "MISSING" and not item.evidence for item in assessment.criteria)
        assert completed_progress.forecast is not None
        assert completed_progress.forecast.status == "UNKNOWN"
        assert completed_progress.forecast.source_refs == ()
        assert await task_service.get_task(actor=actor, task_id=live_task_id) == done.task
        assert (
            await projects.get_approved_plan_outline(actor=actor, project_id=project_id) == outline
        )
        remaining = outline.completion_context()["remaining_items"]
        assert isinstance(remaining, list) and later_title in remaining
    finally:
        await engine.dispose()
