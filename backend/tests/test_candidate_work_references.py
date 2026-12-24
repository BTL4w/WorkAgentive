from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.modules.assistant.adapters.candidate_specialists import CandidateReferences
from app.modules.assistant.adapters.tool_loop_runtime import ToolLoopTurnExecutor
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.runtime.delegation import DelegationError
from work_management_ai.runtime.session_history import MessagePayload
from work_management_ai.runtime.tool_loop_contracts import RunScope
from work_management_ai.runtime.tool_pipeline import ToolPolicyError


@pytest.mark.parametrize(
    "kind", ["TASK", "PROJECT", "DEPENDENCY", "ACCEPTANCE_CRITERION", "RISK_CONTEXT"]
)
def test_work_repeat_preserves_original_ref_and_rejects_drift(kind: str) -> None:
    scope = RunScope(
        organization_id=uuid4(),
        membership_id=uuid4(),
        conversation_id=uuid4(),
        turn_id=uuid4(),
        orchestration_run_id=uuid4(),
    )
    refs = CandidateReferences(Mock(), Mock(scope=scope, current=None))
    first = ContextReference(
        reference_id=uuid4(),
        organization_id=scope.organization_id,
        resource_type=kind,
        resource_id=uuid4(),
        version=1,
        observed_at=datetime.now(UTC),
        fingerprint="verified" if kind == "RISK_CONTEXT" else None,
    )
    refs.observe((first,))
    later = first.model_copy(update={"observed_at": first.observed_at + timedelta(seconds=1)})
    refs.observe((later,))
    assert refs.recorded(scope, (first.reference_id,))[0] is first
    for change in (
        {"version": 2},
        {"fingerprint": "different"},
        {"resource_id": uuid4()},
        {"freshness_required": False},
        {"resource_type": "other"},
    ):
        with pytest.raises(DelegationError, match="DELEGATION_CONTEXT_CONFLICT"):
            refs.observe((later.model_copy(update=change),))
    with pytest.raises(DelegationError, match="DELEGATION_CONTEXT_DENIED"):
        refs.observe((later.model_copy(update={"organization_id": uuid4()}),))
    for unverified in (
        first.model_copy(update={"version": None, "fingerprint": None}),
        first.model_copy(update={"resource_type": "draft"}),
    ):
        other = CandidateReferences(Mock(), Mock(scope=scope, current=None))
        other.observe((unverified,))
        with pytest.raises(DelegationError, match="DELEGATION_CONTEXT_CONFLICT"):
            other.observe((unverified.model_copy(update={"observed_at": later.observed_at}),))


@pytest.mark.asyncio
async def test_publication_recovery_checks_inherited_sources_before_returning_answer() -> None:
    scope = RunScope(**{name: uuid4() for name in RunScope.model_fields})
    inherited = ContextReference(
        reference_id=uuid4(),
        organization_id=scope.organization_id,
        resource_type="TASK",
        resource_id=uuid4(),
        version=2,
        observed_at=datetime.now(UTC),
    )
    direct = inherited.model_copy(update={"reference_id": uuid4(), "resource_id": uuid4()})
    saved = MessagePayload(
        role="assistant",
        text="Saved answer",
        references=(direct,),
        inherited_references=(inherited,),
        verified_publication={"output": {"blocks": []}},
    )
    job_id = uuid4()
    record = Mock(kind="turn.completed", correlation_id=job_id, payload_ref=uuid4())
    log = Mock(
        read=AsyncMock(return_value=(record,)),
        get_payload=AsyncMock(return_value=saved.model_dump(mode="json")),
    )
    check = AsyncMock(side_effect=ToolPolicyError("CONTEXT_STALE", stop_segment=True))
    with pytest.raises(ToolPolicyError, match="CONTEXT_STALE"):
        await ToolLoopTurnExecutor._recover_publication(  # pyright: ignore[reportPrivateUsage]
            Mock(),
            Mock(),
            scope,
            log,
            Mock(job_id=job_id),
            Mock(sequence=1),
            Mock(assert_refs=check),
        )
    check.assert_awaited_once_with(scope, (direct, inherited))
    log.checkpoint.assert_not_called()


@pytest.mark.asyncio
async def test_risk_snapshot_cannot_disambiguate_an_unresolved_task() -> None:
    scope = RunScope(**{name: uuid4() for name in RunScope.model_fields})
    risk = ContextReference(
        reference_id=uuid4(),
        organization_id=scope.organization_id,
        resource_type="RISK_CONTEXT",
        resource_id=uuid4(),
        version=2,
        fingerprint="verified",
        observed_at=datetime.now(UTC),
    )
    projector = Mock(scope=scope)
    projector.unresolved_resources.return_value = {("task", risk.resource_id)}
    policy = Mock(assert_refs=AsyncMock())
    refs = CandidateReferences(policy, projector)
    with pytest.raises(DelegationError, match="DELEGATION_CLARIFICATION_REQUIRED"):
        await refs.revalidate(scope, (risk,))
    policy.assert_refs.assert_not_called()
    projector.unresolved_resources.return_value = {("task", uuid4())}
    await refs.revalidate(scope, (risk,))
    policy.assert_refs.assert_awaited_once_with(scope, (risk,), retain=False)
