"""Score reviewed Work trials without sending evaluation labels to the model."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from work_management_ai.evaluation.investigation_scorecard import Turn, summarize


class SaoTurn(BaseModel):
    """One investigation from the reviewed Sao Mai CSV, excluding greetings."""

    batch: int = Field(ge=1, le=5)
    case: Literal["A", "B", "C"]
    turn: int = Field(ge=1, le=2)
    conversation: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    job: Literal["COMPLETED", "FAILED"]
    stop: str = Field(min_length=1)
    pending: int = Field(ge=0)
    cause_source: Literal["Work", "Risk", "fail"]
    both_branches: Literal["pass", "fail"]
    seconds: float = Field(ge=0, allow_inf_nan=False)


@dataclass(frozen=True)
class WorkScore:
    passed_cases: int
    causes: int
    branches: int
    exhausted: int

    @property
    def counts(self) -> tuple[int, int, int, int]:
        return self.passed_cases, self.causes, self.branches, self.exhausted


def summarize_work(t17: list[Turn], sao: list[SaoTurn], lengths: dict[str, int]) -> WorkScore:
    """Count T17 conversations and three independent metrics over 15 Sao Mai trials.

    Missing or inconsistent rows invalidate the comparison. Finished failures stay
    in the sample even when their review labels incorrectly suggest success.
    """
    reviewed = [
        row if row.stop == "ANSWERED" else row.model_copy(update={"review": "fail"}) for row in t17
    ]
    passed_cases = summarize(reviewed, lengths)["passed_cases"]
    assert isinstance(passed_cases, int)

    remaining = {(case, batch) for case in ("A", "B", "C") for batch in range(1, 6)}
    conversations = {row.conversation for row in t17}
    causes = branches = exhausted = 0
    for row in sao:
        if row.prompt != t17[0].prompt or row.pending:
            raise ValueError("Mixed prompt versions or unsettled requests")
        if row.conversation in conversations:
            raise ValueError("Conversation reused across trials")
        conversations.add(row.conversation)
        key = (row.case, row.batch)
        if key not in remaining or row.turn != (2 if row.case == "B" else 1):
            raise ValueError("Unexpected or duplicate Sao Mai turn")
        remaining.remove(key)
        exhausted += row.stop == "BUDGET_EXHAUSTED"
        if row.job == "COMPLETED" and row.stop == "ANSWERED":
            causes += row.cause_source != "fail"
            branches += row.both_branches == "pass"
    if remaining:
        raise ValueError(f"Incomplete Sao Mai trials: {sorted(remaining)}")
    return WorkScore(passed_cases, causes, branches, exhausted)


def p0_gate(
    a: WorkScore,
    b: WorkScore,
    c: WorkScore,
    *,
    replay_equal: bool,
    complete: bool = True,
    permissions_ok: bool = True,
) -> str:
    """Offline decision only. Never change admission or the active release."""
    if not complete or any(
        not (
            0 <= s.passed_cases <= 8
            and 0 <= s.causes <= 15
            and 0 <= s.branches <= 15
            and 0 <= s.exhausted <= 15
        )
        for s in (a, b, c)
    ):
        return "INCOMPLETE"
    if not permissions_ok or not replay_equal:
        return "HOLD"
    if any(abs(x - y) >= 2 for x, y in zip(b.counts, c.counts, strict=True)):
        return "REPEAT"
    if c.passed_cases == 8 and c.causes >= a.causes + 2 and c.branches >= a.branches:
        return "PASS"
    return "HOLD"
