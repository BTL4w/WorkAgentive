"""Live, tenant-scoped policy for pinned Specialist releases."""

import asyncio
import multiprocessing
import os
from collections.abc import AsyncIterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
from app.modules.assistant.adapters.skill_release import (
    WORK_AUTO_RELEASE,
    WORK_FORCED_RELEASE,
    resolve_release,
)
from app.modules.assistant.adapters.tool_loop_runtime import (
    DriverAdmission,
    ToolLoopTurnExecutor,
    build_candidate_artifacts,
)
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.driver_admission import PinnedDriver
from app.modules.assistant.application.execution_service import AssistantExecutionService
from app.modules.assistant.application.job_service import AssistantJobService
from app.modules.assistant.application.service import AssistantService
from app.modules.assistant.domain.session import SessionError
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
from app.worker import build_worker_registry
from tests.test_orchestrator_tool_loop_worker_integration import PlanningSnapshot, seed_manager
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest, ToolModelResponse
from work_management_ai.runtime.contracts import JsonValue

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]

BINDING = resolve_release(WORK_AUTO_RELEASE).bindings[0]
SKILL = BINDING.pins[0]


async def seed_operator(
    sessions: async_sessionmaker[AsyncSession], actor: AuthenticatedActor
) -> AuthenticatedActor:
    admin = replace(actor, user_id=uuid4(), membership_id=uuid4(), role=MembershipRole.ADMIN)
    async with sessions.begin() as session:
        await session.execute(
            text(
                "INSERT INTO users (id,email_normalized,email_display,display_name,password_hash) "
                "VALUES (:id,:email,:email,'Operator','test')"
            ),
            {"id": admin.user_id, "email": f"{admin.user_id}@example.test"},
        )
        await session.execute(
            text(
                "INSERT INTO memberships (id,organization_id,user_id,role) "
                "VALUES (:id,:org,:user,'ADMIN')"
            ),
            {"id": admin.membership_id, "org": actor.organization_id, "user": admin.user_id},
        )
    return admin


@dataclass
class Pilot:
    engine: AsyncEngine
    actor: AuthenticatedActor
    operator: AuthenticatedActor
    settings: Settings
    policy: PostgreSQLSkillPolicy
    admission: DriverAdmission

    async def admit(self) -> str:
        pin = self.admission.select(
            self.actor,
            verified_action=False,
            continuation_source=None,
            policy=await self.policy.read(self.actor),
        )
        assert pin
        return pin.contract_version


@pytest_asyncio.fixture
async def pilot() -> AsyncIterator[Pilot]:
    org = uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(org,),
        orchestrator_investigation_organizations=(org,),
    )
    engine = create_database_engine(settings)
    try:
        actor = await seed_manager(engine, org, uuid4())
        sessions = create_session_factory(engine)
        yield Pilot(
            engine,
            actor,
            await seed_operator(sessions, actor),
            settings,
            PostgreSQLSkillPolicy(PostgreSQLAssistantTransactionFactory(sessions)),
            DriverAdmission(
                settings, build_candidate_artifacts(), demo_release_id=WORK_AUTO_RELEASE
            ),
        )
    finally:
        await engine.dispose()


async def test_disable_vs_revoke(pilot: Pilot) -> None:
    policy, actor, operator = pilot.policy, pilot.actor, pilot.operator
    assert await pilot.admit() == "2.0"
    await policy.configure(
        operator,
        ref=SKILL.ref,
        expected_revision=0,
        release_id=WORK_AUTO_RELEASE,
        admit_new=True,
        reason_code="ENABLE",
    )
    assert await pilot.admit() == "2.1"
    await policy.configure(
        operator,
        ref=SKILL.ref,
        expected_revision=1,
        release_id=WORK_AUTO_RELEASE,
        admit_new=False,
        reason_code="PAUSE",
    )
    assert await pilot.admit() == "2.0"
    await policy.require_current(actor, BINDING, (SKILL.ref,))
    await policy.configure(
        operator,
        ref=SKILL.ref,
        expected_revision=2,
        release_id=WORK_AUTO_RELEASE,
        admit_new=True,
        blocked_digests=frozenset({SKILL.bundle_sha256}),
        reason_code="REVOKE",
    )
    assert await pilot.admit() == "2.0"
    with pytest.raises(SessionError, match="SKILL_REVOKED"):
        await policy.require_current(actor, BINDING, (SKILL.ref,))
    await policy.configure(
        operator,
        ref=SKILL.ref,
        expected_revision=3,
        release_id=WORK_AUTO_RELEASE,
        admit_new=False,
        reason_code="PAUSE",
    )
    with pytest.raises(SessionError, match="SKILL_REVOKED"):
        await policy.require_current(actor, BINDING, (SKILL.ref,))
    await policy.configure(
        operator,
        ref=SKILL.ref,
        expected_revision=4,
        release_id=WORK_AUTO_RELEASE,
        blocked_digests=frozenset(),
        admit_new=True,
        reason_code="RESTORE",
    )
    assert await pilot.admit() == "2.1"
    await policy.require_current(actor, BINDING, (SKILL.ref,))


async def test_wrong_or_incomplete_release_and_lost_membership(pilot: Pilot) -> None:
    policy, actor = pilot.policy, pilot.actor
    await policy.configure(
        pilot.operator,
        ref="other@1",
        expected_revision=0,
        release_id=WORK_AUTO_RELEASE,
        admit_new=True,
        reason_code="OTHER",
    )
    assert await pilot.admit() == "2.0"
    with pytest.raises(SessionError, match="SKILL_POLICY_UNAVAILABLE"):
        await policy.require_current(actor, BINDING, (SKILL.ref,))
    await policy.configure(
        pilot.operator,
        ref=SKILL.ref,
        expected_revision=0,
        release_id=WORK_FORCED_RELEASE,
        admit_new=True,
        reason_code="MIXED",
    )
    assert (await policy.read(actor)).release_id is None
    assert await pilot.admit() == "2.0"
    await policy.require_current(actor, BINDING, (SKILL.ref,))
    with pytest.raises(SessionError, match="SKILL_POLICY_UNAVAILABLE"):
        await policy.require_current(actor, BINDING, ("other@1",))
    async with pilot.engine.begin() as conn:
        await conn.execute(
            text("UPDATE memberships SET is_active=false WHERE id=:id"), {"id": actor.membership_id}
        )
    with pytest.raises(SessionError, match="SKILL_POLICY_UNAVAILABLE"):
        await policy.require_current(actor, BINDING, (SKILL.ref,))


async def test_operator_cas_audit_and_tenant_isolation(pilot: Pilot) -> None:
    sessions = create_session_factory(pilot.engine)
    actor = pilot.actor
    other = await seed_manager(pilot.engine, uuid4(), uuid4())
    policy = pilot.policy

    async def write(admin: AuthenticatedActor, revision: int) -> int:
        return await policy.configure(
            admin,
            ref=SKILL.ref,
            expected_revision=revision,
            release_id=WORK_AUTO_RELEASE,
            admit_new=True,
            reason_code="ENABLE",
        )

    for denied in (
        actor,
        replace(actor, role=MembershipRole.ADMIN),
        replace(pilot.operator, organization_id=other.organization_id),
    ):
        with pytest.raises(SessionError, match="SKILL_POLICY_DENIED"):
            await write(denied, 0)
    assert await write(pilot.operator, 0) == 1
    assert (await policy.read(other)).revision == 0
    other_admin = await seed_operator(sessions, other)
    assert await write(other_admin, 0) == 1
    with pytest.raises(SessionError, match="SKILL_POLICY_CONFLICT"):
        await write(pilot.operator, 0)
    results = await asyncio.gather(
        write(pilot.operator, 1), write(pilot.operator, 1), return_exceptions=True
    )
    assert 2 in results and any(
        isinstance(r, SessionError) and str(r) == "SKILL_POLICY_CONFLICT" for r in results
    )
    assert (await policy.read(other)).revision == 1
    txs = PostgreSQLAssistantTransactionFactory(sessions)
    async with txs(actor) as tx:
        # Deliberately omit the tenant predicate to exercise RLS under app_runtime.
        assert await tx.session.scalar(text("SELECT count(*) FROM specialist_skill_policies")) == 1
        audit = (
            await tx.session.execute(
                text(
                    "SELECT organization_id, actor_membership_id, old_revision, new_revision, "
                    "reason_code, created_at IS NOT NULL FROM specialist_skill_policy_audit "
                    "ORDER BY new_revision"
                )
            )
        ).all()
        assert audit == [
            (actor.organization_id, pilot.operator.membership_id, n, n + 1, "ENABLE", True)
            for n in (0, 1)
        ]
    for sql in (
        "DELETE FROM specialist_skill_policy_audit",
        "UPDATE specialist_skill_policy_audit SET reason_code='FORGED'",
        "UPDATE specialist_skill_policies SET revision=revision+1, blocked=true",
    ):
        with pytest.raises(DBAPIError):
            async with txs(actor) as tx:
                await tx.session.execute(text(sql))
    assert (await policy.read(actor)).revision == 2


async def submit_trial(
    transactions: PostgreSQLAssistantTransactionFactory,
    actor: AuthenticatedActor,
    admission: DriverAdmission,
    policy: PostgreSQLSkillPolicy,
) -> tuple[UUID, str]:
    api = AssistantService(
        transaction_factory=transactions,
        planning_snapshot=PlanningSnapshot(),
        orchestrator_version="1.0.0",
        orchestrator_fingerprint="legacy",
        driver_admission=admission,
        skill_policy=policy,
    )
    key = uuid4().hex
    conversation = await api.create_conversation(
        actor=actor, locale="en", title="Pilot", request_id=key, idempotency_key=key
    )
    submitted = await api.post_message(
        actor=actor,
        conversation_id=conversation.conversation.id,
        message="Check status",
        locale="en",
        card_action=None,
        if_match_version=None,
        request_id=key,
        idempotency_key=key,
    )
    pin = submitted.run.execution_plan["driver_pin"]
    return submitted.run.id, PinnedDriver.from_saved(pin).contract_version


async def test_database_failure_excludes_new_and_blocks_pinned(pilot: Pilot) -> None:
    failure = create_database_engine(
        Settings(
            environment="test",
            database_url="postgresql+psycopg://localhost:1/unavailable?connect_timeout=1",
        )
    )
    try:
        policy = PostgreSQLSkillPolicy(
            PostgreSQLAssistantTransactionFactory(create_session_factory(failure))
        )
        _, contract = await submit_trial(
            PostgreSQLAssistantTransactionFactory(create_session_factory(pilot.engine)),
            pilot.actor,
            pilot.admission,
            policy,
        )
        assert contract == "2.0"
        with pytest.raises(SessionError, match="SKILL_POLICY_UNAVAILABLE"):
            await policy.require_current(pilot.actor, BINDING, (SKILL.ref,))
    finally:
        await failure.dispose()


def _api_process(
    actor: AuthenticatedActor, operator: AuthenticatedActor, revoke: bool
) -> tuple[UUID, ...]:
    """Spawned separately so neither the engine nor the API's policy object is shared."""

    async def run() -> tuple[UUID, ...]:
        settings = Settings(
            environment="test",
            ai_provider="mock",
            orchestrator_driver="tool_loop",
            orchestrator_tool_loop_organizations=(actor.organization_id,),
            orchestrator_investigation_organizations=(actor.organization_id,),
        )
        engine = create_database_engine(settings)
        try:
            transactions = PostgreSQLAssistantTransactionFactory(create_session_factory(engine))
            policy = PostgreSQLSkillPolicy(transactions)
            if revoke:
                await policy.configure(
                    operator,
                    ref=SKILL.ref,
                    expected_revision=2,
                    release_id=WORK_AUTO_RELEASE,
                    admit_new=False,
                    blocked=True,
                    reason_code="EMERGENCY",
                )
                return ()
            admission = DriverAdmission(
                settings, build_candidate_artifacts(), demo_release_id=WORK_AUTO_RELEASE
            )
            await policy.configure(
                operator,
                ref=SKILL.ref,
                expected_revision=0,
                release_id=WORK_AUTO_RELEASE,
                admit_new=True,
                reason_code="ENABLE",
            )
            jobs: list[UUID] = []
            for _ in range(2):
                run_id, contract = await submit_trial(transactions, actor, admission, policy)
                assert contract == "2.1"
                jobs.append(run_id)
            await policy.configure(
                operator,
                ref=SKILL.ref,
                expected_revision=1,
                release_id=WORK_AUTO_RELEASE,
                admit_new=False,
                reason_code="PAUSE",
            )
            _, paused = await submit_trial(transactions, actor, admission, policy)
            assert paused == "2.0"
            return tuple(jobs)
        finally:
            await engine.dispose()

    return asyncio.run(run())


@pytest.mark.parametrize("during_model", [True, False], ids=["model", "publication"])
async def test_api_and_worker_recheck_after_model_before_publication(
    pilot: Pilot, during_model: bool
) -> None:
    sessions = create_session_factory(pilot.engine)
    txs = PostgreSQLAssistantTransactionFactory(sessions)
    actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
    artifacts = build_candidate_artifacts()
    specialists, _ = build_worker_registry(
        RetrievalActivationPolicy(lambda: pilot.settings).context(), work_skill_candidate=True
    )
    loop = asyncio.get_running_loop()
    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as api:
        accepted, revoked = await loop.run_in_executor(
            api, _api_process, pilot.actor, pilot.operator, False
        )
        calls: list[str] = []

        class Gateway(MockModelGateway):
            async def generate_step[OutputT: BaseModel](
                self, request: ToolModelRequest[OutputT]
            ) -> ToolModelResponse[OutputT]:
                response = await super().generate_step(request)
                if during_model and len(self.step_requests) == 2:
                    await loop.run_in_executor(api, _api_process, pilot.actor, pilot.operator, True)
                return response

        class Projector:
            async def prepare_for_storage(
                self,
                actor: AuthenticatedActor,
                blocks: tuple[dict[str, object], ...],
            ) -> tuple[dict[str, object], ...]:
                calls.append(str(blocks[0]["text"]))
                if not during_model and len(calls) == 2:
                    await loop.run_in_executor(api, _api_process, actor, pilot.operator, True)
                return blocks

            async def recover_retrieval_answer(
                self,
                actor: AuthenticatedActor,
                value: dict[str, JsonValue],
            ) -> dict[str, JsonValue]:
                raise AssertionError("Unexpected retrieval")

        gateway = Gateway(
            fixtures={},
            usage_fixtures={
                f"orchestrator.tool_loop:{revoked}": ModelUsage(input_tokens=31, output_tokens=7)
            },
            tool_sequence_fixtures={
                f"orchestrator.tool_loop:{run}": (
                    {"final": ModelFinalResponse.from_markdown(answer).model_dump(mode="json")},
                )
                for run, answer in ((accepted, "Allowed"), (revoked, "Discard me"))
            },
        )
        runtime = ToolLoopTurnExecutor(
            sessions=sessions,
            transactions=txs,
            actors=actors,
            admission=DriverAdmission(pilot.settings, artifacts),
            artifacts=artifacts,
            specialist_registry=specialists,
            gateway=gateway,
            skill_policy=PostgreSQLSkillPolicy(txs),
            block_projector=Projector(),
        )
        worker = AssistantJobService(
            transaction_factory=txs,
            handler=AssistantExecutionService(actor_resolver=actors, runtime=runtime).execute,
            organization_scopes={pilot.actor.organization_id},
        )
        for _ in range(2):
            assert await worker.run_once(
                worker_id="policy-worker", organization_id=pilot.actor.organization_id
            )
    assert calls == (["Allowed"] if during_model else ["Allowed", "Discard me"])
    gateway.assert_complete()
    async with pilot.engine.connect() as conn:
        usage = await conn.execute(
            text(
                "SELECT settled->>'input_tokens', settled->>'output_tokens' "
                "FROM orchestration_usage WHERE orchestration_run_id=:run AND kind='MODEL'"
            ),
            {"run": revoked},
        )
        assert usage.all() == [("31", "7")]
        rows = (
            await conn.execute(
                text(
                    "SELECT j.orchestration_run_id, j.status, j.safe_error_code, m.content_blocks "
                    "FROM assistant_jobs j LEFT JOIN assistant_messages m ON j.turn_id=m.turn_id "
                    "AND m.role='ASSISTANT' WHERE j.job_type='assistant.turn.execute' "
                    "AND j.orchestration_run_id IN (:accepted,:revoked) ORDER BY j.created_at"
                ),
                {"accepted": accepted, "revoked": revoked},
            )
        ).all()
    first, second = rows
    assert tuple(first) == (accepted, "COMPLETED", None, [{"kind": "text", "text": "Allowed"}])
    assert second.status == "FAILED" and second.safe_error_code == "SKILL_REVOKED"
    assert second.content_blocks == [
        {"kind": "safe_error", "code": "SKILL_REVOKED", "message_key": "assistant.manual_fallback"}
    ]
