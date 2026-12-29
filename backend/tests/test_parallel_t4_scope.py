"""Task-bound Risk checks reject scope changes before reading evidence."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assistant.adapters.risk_tools import RiskToolAdapter
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.adapters import review_signals
from app.modules.progress.domain.blockers import BlockerError
from work_management_ai.runtime.contracts import (
    ActorReference,
    ContextReference,
    JsonValue,
    ToolExecutionRequest,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["task", "title", "tenant", "batch", "fingerprint", "version", "tool_version", "both"]
)
async def test_locked_risk_cannot_expand_scope(case: str) -> None:
    actor = ActorReference(organization_id=uuid4(), membership_id=uuid4())
    actors, tasks, reads = AsyncMock(), AsyncMock(), AsyncMock()
    actors.resolve.return_value = actor
    adapter = RiskToolAdapter(actors=actors, tasks=tasks, reads=reads)
    task = uuid4()
    lock = ContextReference(
        resource_type="RISK_CONTEXT" if case == "fingerprint" else "TASK",
        reference_id=uuid4(),
        resource_id=task,
        version=1,
        fingerprint="a" * 64 if case == "fingerprint" else None,
        organization_id=uuid4() if case == "tenant" else actor.organization_id,
        observed_at=datetime.now(UTC),
    )
    data: dict[str, JsonValue] = {"task_reference": str(task)}
    if case == "task":
        data["task_reference"] = str(uuid4())
    if case == "title":
        data["task_reference"] = "A1"
    if case == "batch":
        data = {"task_ids": [str(task), str(uuid4())]}
    if case == "fingerprint":
        data["expected_fingerprint"] = "b" * 64
    if case == "version":
        reads.read.return_value = MagicMock(task_id=task, task_version=2)
    result = await adapter.execute(
        ToolExecutionRequest(
            actor=actor,
            locked_task=lock,
            locked_project=lock if case == "both" else None,
            agent_run_id=uuid4(),
            tool_id="risk.read",
            tool_version="1.0.1" if case == "tool_version" else "1.0.0",
            call_id="risk",
            idempotency_key="key",
            typed_input=data,
        )
    )
    assert result.status == "REJECTED" and not result.typed_output
    tasks.find_visible_tasks_by_title.assert_not_awaited()
    reads.read_many.assert_not_awaited()
    if case == "version":
        reads.read.assert_awaited_once_with(actor, task, None)
        reads.read.return_value.model_dump.assert_not_called()
    else:
        reads.read.assert_not_awaited()


@pytest.mark.asyncio
async def test_review_fences_job_before_membership(monkeypatch: pytest.MonkeyPatch) -> None:
    actor = MagicMock(role=MembershipRole.MANAGER, organization_id=uuid4())
    transactions = MagicMock()
    session = AsyncMock(spec=AsyncSession)
    transactions.return_value.__aenter__.return_value.session = session
    fence = AsyncMock()
    monkeypatch.setattr(review_signals, "assert_execution_fence", fence)

    async def authenticate() -> None:
        fence.assert_awaited_once_with(session)
        raise BlockerError("FORBIDDEN", 403)

    repository = MagicMock()
    repository.return_value.authenticate = AsyncMock(side_effect=authenticate)
    monkeypatch.setattr(review_signals, "RiskRepository", repository)
    ref = ContextReference(
        reference_id=uuid4(),
        organization_id=actor.organization_id,
        resource_type="RISK_CONTEXT",
        resource_id=uuid4(),
        version=1,
        observed_at=datetime.now(UTC),
        fingerprint="a" * 64,
    )
    signals = review_signals.PlanningRiskReviewSignals(transactions, "UTC")
    result = await signals.from_risk_reference(actor, ref)
    assert result.status == "UNKNOWN"
    repository.return_value.authenticate.assert_awaited_once()
