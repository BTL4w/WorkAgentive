"""Approval binds an immutable draft and never applies stale or duplicate graphs."""

import asyncio
import json
import os
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.ai_runtime import PlanningAIRuntime
from app.modules.planning_runs.adapters.draft_repository import build_draft_transaction_factory
from app.modules.planning_runs.adapters.transaction import PostgreSQLPlanningRunTransactionFactory
from app.modules.planning_runs.application.approval_ports import ApprovalDecision
from app.modules.planning_runs.application.approval_service import ApprovalService
from app.modules.planning_runs.application.draft_ports import AdaptiveDraftReceipt
from app.modules.planning_runs.application.draft_service import PlanningDraftService
from app.modules.planning_runs.domain.drafts import DraftContent
from app.modules.planning_runs.domain.models import (
    IdempotencyKeyReusedError,
    PlanningRunDomainError,
    PlanningRunNotFoundError,
    ResourceVersionMismatchError,
    WorkflowRunStateError,
)
from tests.test_planning_draft_api_integration import seed
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate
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
        assert not (
            await service.get_snapshot(actor=actor, draft_id=first.binding.draft_id)
        ).can_prepare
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
