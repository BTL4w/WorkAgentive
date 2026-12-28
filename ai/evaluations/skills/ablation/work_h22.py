"""H22. Review synthetic H19 and H20 drafts using the v21 JSON and edit contract."""

from random import Random

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h18 as h18
from evaluations.skills.ablation import work_h20 as h20
from evaluations.skills.ablation.work_h13_cases import prepare
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.tools.delegation.contracts import WorkAnswerRequest

# H19 includes the four unchanged date controls originally recorded in H17/H18.
MATCHED = {**h18.CASES, **{k: v for k, v in h20.CASES.items() if k != h20.CONTROL}}
COMPACT = {"compact-date": h20.CASES[h20.CONTROL], "compact-forecast": h20.CASES["forecast"]}
CASES = {**MATCHED, **COMPACT}


def schedule() -> list[tuple[int, str]]:
    rng = Random(22)
    return [
        (trial, key)
        for trial in (1, 2, 3)
        for key in [*rng.sample(list(MATCHED), len(MATCHED)), *COMPACT]
    ]


def prepare_case(key: str) -> WorkReview:
    if key in COMPACT:
        forecast = key == "compact-forecast"
        request = WorkAnswerRequest(
            assignment_status=False,
            risk_scores=forecast,
            delay_cause=forecast,
            finish_date=forecast,
            dependency_paths=False,
            user_assumptions=False,
            other_requested=not forecast,
        )
        return prepare(COMPACT[key], compact_request=request)
    return h18.prepare_case(key) if key in h18.CASES else h20.prepare_case(key)


def review_case(key: str, *, baseline: bool = False) -> dict[str, object]:
    review = prepare_case(key)
    case = CASES[key]
    items = review.items(case.question, focused=True, inline_dates=True)
    if baseline:
        # H21 annotated the data but still used the original focused instructions.
        system, _ = review.items(case.question, focused=True)
        items = (system, items[1])
    args = helium.structured_command(items, review.schema)
    return helium.run_decision(key, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, CASES, review_case)
