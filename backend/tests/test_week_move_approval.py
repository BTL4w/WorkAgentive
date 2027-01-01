import pytest
from pydantic import ValidationError

from app.modules.assistant.domain.week_moves import WeekMoveDecision


@pytest.mark.parametrize("extra", ["actor", "target_week", "task_id", "role", "approved"])
def test_decision_cannot_change_identity_or_arguments(extra: str) -> None:
    with pytest.raises(ValidationError):
        WeekMoveDecision.model_validate({"decision": "APPROVE", extra: "override"})
