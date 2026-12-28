"""Paired H15 C reviews of synthetic completion dates. One live CLI task per invocation."""

from dataclasses import replace
from typing import Literal

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation.work_h13_cases import Case, prepare
from work_management_ai.agents.orchestrator.work_review import WorkReview

BASE = helium.CASES["unknown-date"]
type State = Literal["unchecked", "absent", "recorded"]
STATES: tuple[State, ...] = ("unchecked", "absent", "recorded")
DRAFTS = {
    "due": BASE.draft,
    "unchecked": "Chốt sơ đồ đã xong. Ngày hoàn tất thực tế chưa được kiểm tra.",
    "absent": "Chốt sơ đồ đã xong. Hệ thống chưa ghi nhận ngày hoàn tất thực tế.",
    "recorded": "Chốt sơ đồ đã xong vào ngày 22/12/2026.",
}
CASES: dict[str, tuple[State, str]] = {
    f"{state}-{draft}": (state, draft) for draft in DRAFTS for state in STATES
}
CONTROL = "unchecked-due"


def prepare_case(key: str) -> WorkReview:
    state, draft = CASES[key]
    if key == CONTROL:
        return prepare(BASE)
    return prepare_date(replace(BASE, key=key, draft=DRAFTS[draft]), state, "2026-12-22")


def prepare_date(case: Case, state: State, date: str) -> WorkReview:
    """Extend a fresh fixture with a single completed task."""
    review = prepare(case)
    if state == "unchecked":
        return review

    # Only this fresh fixture is extended. Production reads still cover due dates only.
    (obs,) = review.observations.values()
    assert isinstance(obs, dict)
    coverage, output = obs["work_coverage"], obs["typed_output"]
    assert isinstance(coverage, dict) and isinstance(output, dict)
    if coverage.pop("completion_dates") != "NOT_CHECKED_DUE_DATES_ONLY":
        raise ValueError("UNEXPECTED_COMPLETION_COVERAGE")
    rows = output["evidence"]
    assert isinstance(rows, list)
    (task,) = (
        fields
        for row in rows
        if isinstance(row, dict)
        and row["resource_type"] == "TASK"
        and isinstance(fields := row["fields"], dict)
        and fields["status"] == "DONE"
    )
    task["completion_date_status"] = "CHECKED_NOT_RECORDED" if state == "absent" else "RECORDED"
    task["completion_date"] = None if state == "absent" else date
    return review


def review_case(key: str) -> dict[str, object]:
    return helium.run_review(key, prepare_case(key), BASE.question)


if __name__ == "__main__":
    helium.run_cli(__doc__, CASES, review_case)
