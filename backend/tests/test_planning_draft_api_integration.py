"""Real draft transactions: immutable history, RLS, races and current permissions."""

import asyncio
import os
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.main import create_app
from app.modules.identity.api.dependencies import get_authenticated_actor
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.draft_repository import build_draft_transaction_factory
from app.modules.planning_runs.adapters.transaction import PostgreSQLPlanningRunTransactionFactory
from app.modules.planning_runs.application.draft_service import PlanningDraftService
from app.modules.planning_runs.domain.drafts import DraftContent
from app.modules.planning_runs.domain.models import (
    PlanningRunDomainError,
    ResourceVersionMismatchError,
)
from tests.test_planning_draft_service import manager

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL integration is opt-in"
    ),
]


async def seed(
    engine: AsyncEngine, *, workflow_version: str = "3.0.0"
) -> tuple[AuthenticatedActor, UUID]:
    actor, run_id = manager(), uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO organizations (id,slug,name) VALUES (:org,:slug,'Draft tenant')"),
            {"org": actor.organization_id, "slug": actor.organization_id.hex},
        )
        await connection.execute(
            text(
                "INSERT INTO users "
                "(id,email_normalized,email_display,display_name,password_hash) VALUES "
                "(:user,:email,:email,'Manager','hash')"
            ),
            {"user": actor.user_id, "email": actor.user_id.hex + "@example.test"},
        )
        await connection.execute(
            text(
                "INSERT INTO memberships (id,organization_id,user_id,role) VALUES "
                "(:member,:org,:user,'MANAGER')"
            ),
            {"member": actor.membership_id, "org": actor.organization_id, "user": actor.user_id},
        )
        await connection.execute(
            text(
                "INSERT INTO workflow_runs "
                "(id,organization_id,requested_by_membership_id,status,workflow_na"
                "me,workflow_version,verifier_version,input_goal_text) "
                "VALUES "
                "(:run,:org,:member,'RUNNING','project_planning',:version,'1.0.0','Course "
                "launch')"
            ),
            {
                "run": run_id,
                "org": actor.organization_id,
                "member": actor.membership_id,
                "version": workflow_version,
            },
        )
    return actor, run_id


@pytest.mark.asyncio
async def test_assessment_brief_reference_expires_before_stored_text_is_scrubbed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import AsyncGenerator
    from contextlib import asynccontextmanager
    from datetime import UTC
    from typing import cast
    from unittest.mock import AsyncMock, MagicMock

    from app.modules.assistant.adapters.adaptive_planning_goals import PlanningReferences
    from app.modules.assistant.application.ports import (
        AssistantTransaction,
        AssistantTransactionFactory,
    )
    from app.modules.feedback.adapters import payload_repository
    from app.modules.planning_runs.adapters.ai_runtime import PlanningAIRuntime
    from app.modules.planning_runs.application.proposal_service import ProposalService
    from app.modules.planning_runs.application.run_service import PlanningRunService, fingerprint
    from work_management_ai.runtime.contracts import ContextReference

    engine = create_database_engine(Settings(environment="test"))
    transactions = PostgreSQLPlanningRunTransactionFactory(create_session_factory(engine))
    assistant_tx = MagicMock()
    assistant_tx.repository.has_planning_conversation_link = AsyncMock(return_value=True)

    @asynccontextmanager
    async def bound_conversation(_: AuthenticatedActor) -> AsyncGenerator[AssistantTransaction]:
        yield cast(AssistantTransaction, assistant_tx)

    try:
        actor, run_id = await seed(engine)
        runs = PlanningRunService(transaction_factory=transactions, runtime=PlanningAIRuntime())
        source = await runs.get_workflow_run(actor=actor, run_id=run_id)
        references = PlanningReferences(
            transactions=cast(AssistantTransactionFactory, bound_conversation),
            runs=runs,
            drafts=PlanningDraftService(
                transaction_factory=build_draft_transaction_factory(transactions)
            ),
            proposals=cast(ProposalService, MagicMock(spec=ProposalService)),
        )
        ref = ContextReference(
            reference_id=uuid4(),
            organization_id=actor.organization_id,
            resource_type="PLANNING_WORKFLOW_RUN",
            resource_id=run_id,
            version=source.version,
            fingerprint=fingerprint("planning.workflow.brief", {"brief": source.input_goal_text}),
            observed_at=datetime.now(UTC),
        )
        turn_id = uuid4()
        assert await references.verify(actor, turn_id, ref)
        expired_policy = Settings(environment="test").model_copy(
            update={"ai_raw_context_retention_days": 0},
        )
        monkeypatch.setattr(payload_repository, "get_settings", lambda: expired_policy)
        assert not await references.verify(actor, turn_id, ref)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_draft_publish_race_replay_rls_and_revoked_read() -> None:
    engine = create_database_engine(Settings(environment="test"))
    transactions = PostgreSQLPlanningRunTransactionFactory(create_session_factory(engine))
    service = PlanningDraftService(
        transaction_factory=build_draft_transaction_factory(transactions)
    )
    try:
        actor, run = await seed(engine)
        foreign, foreign_run = await seed(engine)
        first = await service.publish_version(
            actor=actor,
            run_id=run,
            expected_draft_version=None,
            draft=DraftContent(content={"objective": "Course"}),
            request_id="first",
            idempotency_key="first",
        )
        replay = await service.publish_version(
            actor=actor,
            run_id=run,
            expected_draft_version=None,
            draft=DraftContent(content={"objective": "Course"}),
            request_id="first",
            idempotency_key="first",
        )
        assert first == replay
        results = await asyncio.gather(
            *(
                service.publish_version(
                    actor=actor,
                    run_id=run,
                    expected_draft_version=1,
                    draft=DraftContent(content={"objective": value}),
                    request_id=value,
                    idempotency_key=value,
                )
                for value in ["Option A", "Option B"]
            ),
            return_exceptions=True,
        )
        assert sum(isinstance(result, ResourceVersionMismatchError) for result in results) == 1
        snapshot = await service.get_snapshot(actor=actor, draft_id=first.draft_id)
        assert snapshot.draft_version == 2 and snapshot.content.content["objective"] in {
            "Option A",
            "Option B",
        }
        assert snapshot.suggested_anchor_date == datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
        old = await service.get_snapshot(actor=actor, draft_id=first.draft_id, version=1)
        assert old.suggested_anchor_date is None
        assert old.content.content == {"objective": "Course"} and old.current_version == 2
        async with transactions(foreign) as transaction:
            assert (
                await transaction.session.scalar(
                    text("SELECT count(*) FROM planning_drafts WHERE id=:id"),
                    {"id": first.draft_id},
                )
                == 0
            )
            assert (
                await transaction.session.scalar(
                    text("SELECT count(*) FROM planning_draft_versions WHERE draft_id=:id"),
                    {"id": first.draft_id},
                )
                == 0
            )
        with pytest.raises(DBAPIError):
            async with transactions(actor) as transaction:
                await transaction.session.execute(
                    text(
                        "INSERT INTO planning_drafts "
                        "(id,organization_id,workflow_run_id,created_by_membership_id,curr"
                        "ent_version_number) "
                        "VALUES (:id,:org,:run,:owner,1)"
                    ),
                    {
                        "id": uuid4(),
                        "org": foreign.organization_id,
                        "run": foreign_run,
                        "owner": foreign.membership_id,
                    },
                )
        with pytest.raises(DBAPIError):
            async with transactions(actor) as transaction:
                await transaction.session.execute(
                    text(
                        "INSERT INTO planning_drafts "
                        "(id,organization_id,workflow_run_id,created_by_membership_id,curr"
                        "ent_version_number) "
                        "VALUES (:id,:org,:run,:owner,1)"
                    ),
                    {
                        "id": uuid4(),
                        "org": actor.organization_id,
                        "run": foreign_run,
                        "owner": actor.membership_id,
                    },
                )
        with pytest.raises(DBAPIError):
            async with transactions(actor) as transaction:
                await transaction.session.execute(
                    text("UPDATE planning_draft_versions SET content='{}' WHERE draft_id=:id"),
                    {"id": first.draft_id},
                )
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM planning_draft_versions WHERE draft_id=:id"),
                    {"id": first.draft_id},
                )
                == 2
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM workflow_events WHERE workflow_run_id=:id AND "
                        "event_type LIKE 'planning.draft.%'"
                    ),
                    {"id": run},
                )
                == 2
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM audit_events WHERE organization_id=:org AND "
                        "outcome='REJECTED'"
                    ),
                    {"org": actor.organization_id},
                )
                == 1
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM projects WHERE organization_id=:org"),
                    {"org": actor.organization_id},
                )
                == 0
            )
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE memberships SET is_active=false WHERE id=:id"),
                {"id": actor.membership_id},
            )
        with pytest.raises(PlanningRunDomainError):
            await service.get_snapshot(actor=actor, draft_id=first.draft_id)
        async with transactions(actor) as transaction:
            assert (
                await transaction.session.scalar(
                    text("SELECT count(*) FROM planning_drafts WHERE id=:id"),
                    {"id": first.draft_id},
                )
                == 0
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_snapshot_endpoint_current_history_and_foreign_scope() -> None:
    settings = Settings(environment="test")
    engine = create_database_engine(settings)
    service = PlanningDraftService(
        transaction_factory=build_draft_transaction_factory(
            PostgreSQLPlanningRunTransactionFactory(create_session_factory(engine))
        )
    )
    try:
        actor, run = await seed(engine)
        snapshot = await service.publish_version(
            actor=actor,
            run_id=run,
            expected_draft_version=None,
            draft=DraftContent(content={"objective": "Course"}),
            request_id="api",
            idempotency_key="api",
        )
        app: FastAPI = create_app(settings=settings, planning_draft_service=service)
        app.dependency_overrides[get_authenticated_actor] = lambda: actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(f"/api/v1/planning-drafts/{snapshot.draft_id}")
            assert response.status_code == 200
            assert response.json()["draft_version"] == 1
            assert response.json()["content"] == {"objective": "Course"}
            assert "can_edit" not in response.json()
            response = await client.get(f"/api/v1/planning-drafts/{snapshot.draft_id}/versions/1")
            assert response.status_code == 200
            app.dependency_overrides[get_authenticated_actor] = lambda: replace(
                actor, organization_id=uuid4()
            )
            response = await client.get(f"/api/v1/planning-drafts/{snapshot.draft_id}")
            assert response.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_adaptive_worker_dispatch_uses_saved_workflow_pin_after_admission_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import BaseModel

    from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
    from app.modules.identity.adapters.current_actor import CurrentActorResolver
    from app.modules.identity.application.current_actor_service import CurrentActorService
    from app.modules.planning_runs.adapters import adaptive_runtime, ai_runtime
    from app.modules.planning_runs.application.job_service import JobService
    from app.modules.planning_runs.application.run_service import PlanningRunService
    from work_management_ai.model_gateway.contracts import (
        ModelUsage,
        StructuredModelRequest,
        StructuredModelResponse,
    )
    from work_management_ai.workflows.planning.adaptive_graph import (
        AdaptiveCreateDecision,
        AdaptiveRevisionDecision,
        PlanningRepairFeedback,
    )

    enabled = Settings(environment="test", ai_provider="mock", adaptive_planning_enabled=True)
    rolled_back = Settings(
        environment="test", ai_provider="mock", progressive_planning_enabled=True
    )
    gateway = ai_runtime.build_model_gateway(rolled_back)

    class RepairOnce:
        def __init__(self) -> None:
            self.rejected = False
            self.repaired = False
            self.asked = False

        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            response = await gateway.generate_structured(request)
            if isinstance(response.parsed, (AdaptiveCreateDecision, AdaptiveRevisionDecision)):
                assert request.max_output_tokens is None
                assert request.limits is None
                response = replace(response, usage=ModelUsage(32_000, 5_000))
            if isinstance(response.parsed, AdaptiveRevisionDecision) and not self.asked:
                self.asked = True
                return replace(
                    response,
                    parsed=request.output_schema.model_validate(
                        {
                            "question": {
                                "id": "keep-format",
                                "text": "Should the rest of the title format stay unchanged?",
                                "purpose": "DECISIVE",
                                "blocking": True,
                                "decision_impact": "Confirm the limited edit.",
                            },
                        }
                    ),
                )
            if isinstance(response.parsed, AdaptiveCreateDecision) and not self.rejected:
                self.rejected = True
                content = response.parsed.model_dump(mode="json")
                content["draft"]["objective"]["source_refs"] = ["unverified"]
                return replace(response, parsed=request.output_schema.model_validate(content))
            if isinstance(response.parsed, AdaptiveCreateDecision) and not self.repaired:
                assert "SOURCE_NOT_PERMITTED" in request.messages[-1].content
                assert "objective.source_refs" in request.messages[-1].content
                assert "unverified" not in request.messages[-1].content
                self.repaired = True
            return response

    repair_once = RepairOnce()

    def build_repair_gateway(_: Settings) -> RepairOnce:
        return repair_once

    class StopAfterRepairCheckpoint(adaptive_runtime.AdaptivePersistence):
        async def record_repair(
            self,
            codes: tuple[str, ...],
            candidate_digest: str | None,
            *,
            feedback: tuple[PlanningRepairFeedback, ...] = (),
        ) -> None:
            await super().record_repair(codes, candidate_digest, feedback=feedback)
            raise RuntimeError("simulated worker interruption after recording feedback")

    monkeypatch.setattr(ai_runtime, "build_model_gateway", build_repair_gateway)
    monkeypatch.setattr(adaptive_runtime, "AdaptivePersistence", StopAfterRepairCheckpoint)
    engine = create_database_engine(enabled)
    sessions = create_session_factory(engine)
    transactions = PostgreSQLPlanningRunTransactionFactory(sessions)
    drafts = PlanningDraftService(transaction_factory=build_draft_transaction_factory(transactions))
    try:
        actor, _ = await seed(engine)
        resolver = CurrentActorResolver(
            CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        )
        worker = JobService(
            transaction_factory=transactions,
            handlers=ai_runtime.build_planning_job_handlers(rolled_back, transactions, resolver),
            organization_scopes={actor.organization_id},
        )
        adaptive_app = create_app(enabled)
        legacy_app = create_app(rolled_back)
        for app in (adaptive_app, legacy_app):
            app.dependency_overrides[get_authenticated_actor] = lambda: actor

        async def start(app: FastAPI, key: str) -> UUID:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http:
                response = await http.post(
                    "/api/v1/ai/planning-runs",
                    json={"message": "Plan a two-week course launch", "locale": "en"},
                    headers={"Idempotency-Key": key},
                )
                assert response.status_code == 202, response.text
                return UUID(response.json()["run_id"])

        async def draft_id(run_id: UUID) -> UUID:
            async with engine.connect() as connection:
                result = await connection.scalar(
                    text("SELECT id FROM planning_drafts WHERE workflow_run_id=:run"),
                    {"run": run_id},
                )
            assert isinstance(result, UUID)
            return result

        adaptive = await start(adaptive_app, "adaptive-start-test")
        legacy = await start(legacy_app, "progressive-start-test")
        historical_runtime = ai_runtime.PlanningAIRuntime()
        historical_runtime.workflow_version = "1.0.0"
        historical_runs = PlanningRunService(
            transaction_factory=transactions, runtime=historical_runtime
        )
        historical = (
            await historical_runs.create_planning_run(
                actor=actor,
                message="Plan a two-week course launch",
                locale="en",
                request_id="historical-start-test",
                idempotency_key="historical-start-test",
            )
        ).run.id
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE workflow_jobs SET available_at=clock_timestamp() "
                    "WHERE workflow_run_id=:run AND status='QUEUED'"
                ),
                {"run": adaptive},
            )
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        version_one = await drafts.get_snapshot(actor=actor, draft_id=await draft_id(adaptive))
        old_workflow = await drafts.get_snapshot(actor=actor, draft_id=await draft_id(legacy))
        assert version_one.content.content["schema_version"] == "planning-draft.v2"
        assert old_workflow.content.content["schema_version"] == "planning-draft.v1"
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT status FROM workflow_jobs WHERE workflow_run_id=:run"),
                    {"run": historical},
                )
                == "COMPLETED"
            )
        async with engine.connect() as connection:
            reservations = (
                await connection.scalars(
                    text(
                        "SELECT state FROM workflow_checkpoints "
                        "WHERE workflow_run_id=:run AND node='adaptive_model_call' "
                        "ORDER BY sequence"
                    ),
                    {"run": adaptive},
                )
            ).all()
        assert [reservation["model_calls_used"] for reservation in reservations] == [1, 2]
        assert all(
            {"input_tokens_reserved", "output_tokens_reserved"}.isdisjoint(reservation)
            for reservation in reservations
        )

        from work_management_ai.schemas.adaptive_planning import PlanningDraftV2

        plan = PlanningDraftV2.model_validate(version_one.content.content)
        target = str(plan.work_items[0].plan_item_id)
        edit_selection = {
            "binding": {
                "draft_id": str(version_one.draft_id),
                "draft_version": 1,
                "fingerprint": version_one.fingerprint,
            },
            "scope": {
                "target_ids": [target],
                "operations": ["update_item"],
                "field_masks": {target: ["title"]},
            },
        }
        edit = {"message": "Publish course landing page", "adaptive_edit": edit_selection}
        async with AsyncClient(
            transport=ASGITransport(app=legacy_app), base_url="http://test"
        ) as http:
            response = await http.post(
                f"/api/v1/workflow-runs/{adaptive}/messages",
                json=edit,
                headers={"Idempotency-Key": "adaptive-revision-test"},
            )
            assert response.status_code == 202, response.text
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        async with AsyncClient(
            transport=ASGITransport(app=legacy_app), base_url="http://test"
        ) as http:
            answer = await http.post(
                f"/api/v1/workflow-runs/{adaptive}/messages",
                json={"message": "Yes, keep the rest unchanged."},
                headers={"Idempotency-Key": "adaptive-answer-test"},
            )
            assert answer.status_code == 202, answer.text
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        latest = await drafts.get_snapshot(actor=actor, draft_id=version_one.draft_id)
        assert latest.draft_version == 2
        changed = PlanningDraftV2.model_validate(latest.content.content)
        assert changed.work_items[0].title == "Publish course landing page"
        assert changed.work_items[0].plan_item_id == plan.work_items[0].plan_item_id
        unchanged_edit = {
            **edit,
            "adaptive_edit": {
                **edit_selection,
                "binding": {
                    "draft_id": str(latest.draft_id),
                    "draft_version": latest.draft_version,
                    "fingerprint": latest.fingerprint,
                },
            },
        }
        async with AsyncClient(
            transport=ASGITransport(app=legacy_app), base_url="http://test"
        ) as http:
            response = await http.post(
                f"/api/v1/workflow-runs/{adaptive}/messages",
                json=unchanged_edit,
                headers={"Idempotency-Key": "adaptive-unchanged-test"},
            )
            assert response.status_code == 202, response.text
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT public_payload->>'fingerprint' FROM workflow_events "
                        "WHERE workflow_run_id=:run AND event_type='planning.draft.unchanged'"
                    ),
                    {"run": adaptive},
                )
                == latest.fingerprint
            )
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE workflow_jobs SET status='QUEUED',available_at=clock_timestamp() "
                    "WHERE workflow_run_id=:run AND job_type='planning.start'"
                ),
                {"run": adaptive},
            )
        assert await worker.run_once("pinned-planning-worker", actor.organization_id)
        after_replay = await drafts.get_snapshot(actor=actor, draft_id=version_one.draft_id)
        assert after_replay.fingerprint == latest.fingerprint
        abandoned = await start(adaptive_app, "adaptive-abandoned-test")
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE workflow_jobs SET status='RUNNING',locked_by_worker_id='lost-worker', "
                    "attempt_count=max_attempts,lease_until=clock_timestamp()-interval '1 second' "
                    "WHERE workflow_run_id IN (:finished,:abandoned) AND job_type='planning.start'"
                ),
                {"finished": adaptive, "abandoned": abandoned},
            )
        assert not await worker.run_once("pinned-planning-worker", actor.organization_id)
        async with engine.connect() as connection:
            statuses = (
                await connection.execute(
                    text(
                        "SELECT workflow_run_id,status FROM workflow_jobs "
                        "WHERE workflow_run_id IN (:finished,:abandoned) "
                        "AND job_type='planning.start'"
                    ),
                    {"finished": adaptive, "abandoned": abandoned},
                )
            ).tuples()
            assert dict(statuses.all()) == {adaptive: "COMPLETED", abandoned: "FAILED"}
            assert (
                await connection.scalar(
                    text("SELECT status FROM workflow_runs WHERE id=:run"), {"run": abandoned}
                )
                == "FAILED"
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM model_invocations WHERE workflow_run_id=:run"),
                    {"run": adaptive},
                )
                == 5
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_adaptive_worker_rechecks_owner_after_model_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import BaseModel

    from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
    from app.modules.identity.adapters.current_actor import CurrentActorResolver
    from app.modules.identity.application.current_actor_service import CurrentActorService
    from app.modules.planning_runs.adapters import ai_runtime
    from app.modules.planning_runs.application.job_service import JobService
    from work_management_ai.model_gateway.contracts import (
        StructuredModelRequest,
        StructuredModelResponse,
    )

    settings = Settings(environment="test", ai_provider="mock", adaptive_planning_enabled=True)
    engine = create_database_engine(settings)
    try:
        actor, _ = await seed(engine)
        gateway = ai_runtime.build_model_gateway(settings)

        class RevokeAfterResponse:
            async def generate_structured[T: BaseModel](
                self, request: StructuredModelRequest[T]
            ) -> StructuredModelResponse[T]:
                response = await gateway.generate_structured(request)
                async with engine.begin() as connection:
                    await connection.execute(
                        text("UPDATE memberships SET is_active=false WHERE id=:id"),
                        {"id": actor.membership_id},
                    )
                return response

        def build_revoking_gateway(_: Settings) -> RevokeAfterResponse:
            return RevokeAfterResponse()

        monkeypatch.setattr(ai_runtime, "build_model_gateway", build_revoking_gateway)
        sessions = create_session_factory(engine)
        transactions = PostgreSQLPlanningRunTransactionFactory(sessions)
        actors = CurrentActorResolver(
            CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        )
        worker = JobService(
            transaction_factory=transactions,
            handlers=ai_runtime.build_planning_job_handlers(settings, transactions, actors),
            organization_scopes={actor.organization_id},
        )
        app = create_app(settings)
        app.dependency_overrides[get_authenticated_actor] = lambda: actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            response = await http.post(
                "/api/v1/ai/planning-runs",
                json={"message": "Plan onboarding", "locale": "en"},
                headers={"Idempotency-Key": "adaptive-owner-revoked"},
            )
        assert response.status_code == 202, response.text
        run_id = UUID(response.json()["run_id"])
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE workflow_jobs SET max_attempts=1 WHERE workflow_run_id=:run"),
                {"run": run_id},
            )
        assert await worker.run_once("adaptive-revocation-worker", actor.organization_id)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(
                    text("SELECT status FROM workflow_runs WHERE id=:run"),
                    {"run": run_id},
                )
                == "FAILED"
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM planning_drafts WHERE workflow_run_id=:run"),
                    {"run": run_id},
                )
                == 0
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM model_invocations WHERE workflow_run_id=:run"),
                    {"run": run_id},
                )
                == 1
            )
    finally:
        await engine.dispose()
