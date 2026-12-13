from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.modules.assistant.adapters.candidate_specialists import CandidateReferences
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.runtime.delegation import DelegationError
from work_management_ai.runtime.tool_loop_contracts import RunScope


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
