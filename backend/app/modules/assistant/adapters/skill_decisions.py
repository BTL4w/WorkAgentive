"""Durable Specialist selection within a fenced child allocation."""

import json
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.assistant.adapters.database_models import (
    AgentRunModel,
    SkillDecisionModel,
    SkillInvocationModel,
)
from app.modules.assistant.adapters.session_repository import PostgreSQLSessionTransactionFactory
from app.modules.assistant.adapters.session_usage_models import OrchestrationUsageModel as Usage
from app.modules.assistant.adapters.skill_policy import read_snapshot
from app.modules.assistant.adapters.skill_release import approved_release, release_pin
from app.modules.assistant.adapters.tool_loop_recorder import session_lease, session_scope
from app.modules.assistant.application.driver_admission import SkillRelease
from app.modules.assistant.application.session_service import SessionService
from app.modules.assistant.application.skill_policy import SkillPolicyError
from app.modules.assistant.domain.session import SessionError
from app.modules.identity.domain.auth import AuthenticatedActor
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.runtime.run_budget import CandidateBudget
from work_management_ai.runtime.specialist_skills import DecisionClaim, SkillBinding, SkillDecision


class PostgreSQLSkillDecisions:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        actor: AuthenticatedActor,
        budget: CandidateBudget,
        agent_run_id: UUID,
        release: SkillRelease,
    ) -> None:
        if (
            release != approved_release(release.release_id)
            or budget.allocation_id is None
            or budget.scope != budget.lease.scope
            or (actor.organization_id, actor.membership_id)
            != (budget.scope.organization_id, budget.scope.membership_id)
        ):
            raise SessionError("SKILL_SCOPE_MISMATCH")
        self._transactions = PostgreSQLSessionTransactionFactory(sessions)
        self._actor, self._budget, self._run = actor, budget, agent_run_id
        self._release = release
        (self._binding,) = release.bindings
        self._key = (
            actor.organization_id,
            agent_run_id,
            self._binding.operation,
            self._binding.catalog_sha256,
        )

    @asynccontextmanager
    async def _locked(
        self, *, accounting: bool = False
    ) -> AsyncGenerator[tuple[AsyncSession, int]]:
        # SessionService locks the job and run in ledger order. Serialize claim, load
        # and dispatch with lease takeover, never holding a lock over model I/O.
        scope, lease = session_scope(self._budget.scope), session_lease(self._budget.lease)
        async with self._transactions(self._actor) as tx:
            repo = tx.repository
            if not await repo.authorize(scope, self._actor):
                raise SessionError("SESSION_NOT_FOUND")
            await SessionService.locked(repo, scope, lease)
            session = repo.session
            child = await session.scalar(
                select(AgentRunModel.id).where(
                    AgentRunModel.organization_id == scope.organization_id,
                    AgentRunModel.orchestration_run_id == scope.orchestration_run_id,
                    AgentRunModel.id == self._run,
                    AgentRunModel.agent_id == self._binding.agent_id.value,
                    AgentRunModel.agent_version == self._binding.agent_version,
                    AgentRunModel.manifest_fingerprint
                    == release_pin(self._release.release_id).fingerprint,
                    AgentRunModel.capability == "orchestration.goal",
                    AgentRunModel.status == "RUNNING",
                )
            )
            interval = await session.get(
                Usage, (scope.organization_id, scope.orchestration_run_id, self._budget.interval_id)
            )
            if (
                child is None
                or interval is None
                or interval.fence != lease.fencing_token
                or interval.closed
                or interval.kind != "INTERVAL"
                or interval.allocation_id != self._budget.allocation_id
            ):
                raise SessionError("SKILL_SCOPE_MISMATCH")
            revision = 0
            if not accounting:
                snapshot = await read_snapshot(session, self._actor, lock=True)
                self._release.check_policy(self._actor, snapshot)
                revision = snapshot.revision
            yield session, revision
            await session.flush()
            await SessionService.locked(repo, scope, lease)
            await tx.commit()

    def _validate(self, row: SkillDecisionModel, decision: SkillDecision) -> None:
        pins = tuple(pin.ref for pin in self._binding.pins)
        if (
            decision.operation != row.step
            or decision.catalog_sha256 != row.catalog_sha256
            or decision.revision != row.revision
            or decision.visible_refs
            or decision.proposed_refs
            or decision.reason
            != ("FORCED" if self._release.mode == "forced" else "SELECTION_DISABLED")
            or decision.accepted_refs != (pins if self._release.mode == "forced" else ())
        ):
            raise SessionError("SKILL_DECISION_INVALID")

    def _saved(self, row: SkillDecisionModel) -> SkillDecision:
        if row.status != "SETTLED" or row.decision is None:
            raise SessionError("SKILL_DECISION_UNAVAILABLE")
        decision = SkillDecision.model_validate_json(json.dumps(row.decision))
        self._validate(row, decision)
        return decision

    def _check_scope(self, row: SkillDecisionModel) -> None:
        budget = self._budget
        if (
            row.orchestration_run_id != budget.scope.orchestration_run_id
            or row.job_id != budget.lease.job_id
            or row.allocation_id != budget.allocation_id
            or row.interval_id != budget.interval_id
            or row.release_id != self._release.release_id
        ):
            raise SessionError("SKILL_SCOPE_MISMATCH")

    async def _current(self, session: AsyncSession) -> SkillDecisionModel:
        row = await session.get(SkillDecisionModel, self._key)
        lease = self._budget.lease
        if row is None or (row.lease_id, row.fence) != (lease.lease_id, lease.fencing_token):
            raise SessionError("SKILL_CLAIM_LOST")
        self._check_scope(row)
        return row

    async def claim(self, step: str, binding: SkillBinding) -> DecisionClaim:
        if binding != self._binding or step != binding.operation:
            raise SessionError("SKILL_SCOPE_MISMATCH")
        budget = self._budget
        lease = budget.lease
        async with self._locked() as (session, revision):
            row = await session.get(SkillDecisionModel, self._key)
            if row is None:
                row = SkillDecisionModel(
                    organization_id=self._actor.organization_id,
                    agent_run_id=self._run,
                    step=step,
                    catalog_sha256=binding.catalog_sha256,
                    release_id=self._release.release_id,
                    orchestration_run_id=budget.scope.orchestration_run_id,
                    job_id=lease.job_id,
                    allocation_id=budget.allocation_id,
                    interval_id=budget.interval_id,
                    lease_id=lease.lease_id,
                    fence=lease.fencing_token,
                    revision=revision,
                    reservation_id=uuid4(),
                    status="CLAIMED",
                )
                session.add(row)
                return DecisionClaim(
                    status="OWNED", reservation_id=row.reservation_id, revision=revision
                )
            self._check_scope(row)
            if row.fence < lease.fencing_token:
                # The parent reclaims only the original interval. Never repeat a physical
                # attempt when its response or Work's ephemeral observations were lost.
                used = await session.scalar(
                    select(Usage.operation_id)
                    .where(
                        Usage.organization_id == row.organization_id,
                        Usage.orchestration_run_id == row.orchestration_run_id,
                        Usage.allocation_id == row.allocation_id,
                        Usage.kind.in_(("MODEL", "TOOL")),
                        Usage.operation_id != row.reservation_id
                        if row.status == "SETTLED"
                        else true(),
                    )
                    .limit(1)
                )
                row.lease_id, row.fence = lease.lease_id, lease.fencing_token
                if used is not None:
                    row.safe_error_code = "SKILL_ATTEMPT_UNCERTAIN"
                    if row.status == "CLAIMED":
                        row.status = "FAILED"
                    return DecisionClaim(
                        status="FAILED", reservation_id=row.reservation_id, revision=row.revision
                    )
                if row.status == "CLAIMED":
                    row.reservation_id = uuid4()
                    row.revision = revision
                    return DecisionClaim(
                        status="OWNED", reservation_id=row.reservation_id, revision=revision
                    )
            if (row.lease_id, row.fence) != (lease.lease_id, lease.fencing_token):
                raise SessionError("SKILL_CLAIM_LOST")
            if row.status == "FAILED" or row.safe_error_code:
                return DecisionClaim(
                    status="FAILED", reservation_id=row.reservation_id, revision=row.revision
                )
            if row.status == "SETTLED":
                return DecisionClaim(
                    status="SETTLED",
                    decision=self._saved(row),
                    reservation_id=row.reservation_id,
                    revision=row.revision,
                )
            return DecisionClaim(
                status="BUSY", reservation_id=row.reservation_id, revision=row.revision
            )

    async def settle(self, claim: DecisionClaim, decision: SkillDecision) -> None:
        async with self._locked() as (session, _):
            row = await self._current(session)
            if (
                claim.status != "OWNED"
                or row.status != "CLAIMED"
                or row.reservation_id != claim.reservation_id
                or row.revision != claim.revision
            ):
                raise SessionError("SKILL_CLAIM_LOST")
            self._validate(row, decision)
            row.status = "SETTLED"
            row.decision = decision.model_dump(mode="json")
            row.settled_at = await session.scalar(select(func.clock_timestamp()))

    async def require_current(self, refs: tuple[str, ...]) -> None:
        async with self._locked() as (session, _):
            row = await self._current(session)
            if row.safe_error_code or not set(refs) <= set(self._saved(row).accepted_refs):
                raise SessionError("SKILL_DECISION_UNAVAILABLE")

    def _load_key(self, row: SkillDecisionModel, ref: str, resource_id: str) -> str:
        if (
            row.safe_error_code
            or ref not in self._saved(row).accepted_refs
            or resource_id != "SKILL.md"
        ):
            raise SessionError("SKILL_NOT_AVAILABLE")
        pin = next(pin for pin in self._binding.pins if pin.ref == ref)
        return sha256(
            json.dumps(
                [row.step, ref, pin.model_dump(mode="json"), resource_id], sort_keys=True
            ).encode()
        ).hexdigest()

    async def _receipt(self, session: AsyncSession, key: str) -> SkillInvocationModel | None:
        return await session.scalar(
            select(SkillInvocationModel).where(
                SkillInvocationModel.organization_id == self._actor.organization_id,
                SkillInvocationModel.agent_run_id == self._run,
                SkillInvocationModel.dedupe_key == key,
            )
        )

    async def begin_load(self, ref: str, resource_id: str) -> UUID:
        async with self._locked() as (session, _):
            row = await self._current(session)
            key = self._load_key(row, ref, resource_id)
            receipt = await self._receipt(session, key)
            if receipt is None:
                pin = next(pin for pin in self._binding.pins if pin.ref == ref)
                receipt = SkillInvocationModel(
                    id=uuid4(),
                    organization_id=row.organization_id,
                    agent_run_id=self._run,
                    skill_id=ref.partition("@")[0],
                    skill_version=pin.version,
                    dedupe_key=key,
                    status="RUNNING",
                    typed_input={
                        "step": row.step,
                        "resource_id": resource_id,
                        "pin": pin.model_dump(mode="json"),
                    },
                )
                session.add(receipt)
            if receipt.status not in {"RUNNING", "SUCCEEDED"}:
                raise SessionError("SKILL_LOAD_FAILED")
            return receipt.id

    async def finish_load(
        self, receipt: UUID, status: Literal["SUCCEEDED", "REJECTED", "FAILED"], digest: str | None
    ) -> None:
        denied = None
        async with self._locked(accounting=True) as (session, _):
            snapshot = await read_snapshot(session, self._actor, lock=True)
            try:
                self._release.check_policy(self._actor, snapshot)
            except SkillPolicyError as error:
                # Close an in-flight read without authorizing its bytes.
                denied = error
                status, digest = "REJECTED", None
            row = await self._current(session)
            (ref,) = self._saved(row).accepted_refs
            item = await self._receipt(session, self._load_key(row, ref, "SKILL.md"))
            if (
                item is None
                or item.id != receipt
                or (status == "SUCCEEDED" and not re.fullmatch("[0-9a-f]{64}", digest or ""))
            ):
                raise SessionError("SKILL_RECEIPT_MISMATCH")
            if item.status != "RUNNING":
                if denied is not None:
                    raise denied
                if item.status != status or (digest and item.typed_output != {"digest": digest}):
                    raise SessionError("SKILL_RECEIPT_MISMATCH")
                return
            item.status = status
            if status == "SUCCEEDED":
                item.typed_output = {"digest": digest}
            else:
                item.safe_error_code = denied.safe_error_code if denied else "SKILL_LOAD_" + status
            item.completed_at = await session.scalar(select(func.clock_timestamp()))
        if denied is not None:
            raise denied

    async def dispatch(self, operation_id: UUID, refs: tuple[str, ...]) -> None:
        async with self._locked() as (session, _):
            row = await self._current(session)
            usage = await session.get(
                Usage, (row.organization_id, row.orchestration_run_id, operation_id)
            )
            if (
                row.safe_error_code
                or row.status != "SETTLED"
                or usage is None
                or usage.closed
                or usage.kind != "MODEL"
                or usage.interval_id != row.interval_id
                or usage.fence != row.fence
                or any(r["operation_id"] == str(operation_id) for r in row.requests)
            ):
                raise SessionError("SKILL_REQUEST_INVALID")
            digests: dict[str, str] = {}
            for ref in refs:
                receipt = await self._receipt(session, self._load_key(row, ref, "SKILL.md"))
                if receipt is None or receipt.status != "SUCCEEDED" or not receipt.typed_output:
                    raise SessionError("SKILL_RECEIPT_MISMATCH")
                digests[ref] = receipt.typed_output["digest"]
            row.requests = [
                *row.requests,
                {
                    "operation_id": str(operation_id),
                    "digests": digests,
                    "started_at": usage.started_at.isoformat(),
                    "status": "DISPATCHING",
                },
            ]

    async def finish_request(
        self, operation_id: UUID, usage: ModelUsage | None, safe_code: str | None
    ) -> None:
        # Record the cost even if a revocation during the call makes the result unusable.
        async with self._locked(accounting=True) as (session, _):
            row = await self._current(session)
            if (
                not row.requests
                or row.requests[-1]["operation_id"] != str(operation_id)
                or row.requests[-1]["status"] != "DISPATCHING"
            ):
                raise SessionError("SKILL_REQUEST_INVALID")
            if safe_code and not re.fullmatch("[A-Z][A-Z0-9_]{0,63}", safe_code):
                safe_code = "MODEL_FAILED"
            end = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            row.requests = [
                *row.requests[:-1],
                {
                    **row.requests[-1],
                    "status": "FAILED" if safe_code else "SUCCEEDED",
                    "completed_at": end.isoformat(),
                    "usage": asdict(usage) if usage else None,
                    "safe_code": safe_code,
                },
            ]
