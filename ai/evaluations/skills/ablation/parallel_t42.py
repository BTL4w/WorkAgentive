"""Standalone synthetic review repair using the T41 draft and verified route counts."""

import asyncio

from evaluations.skills.ablation import parallel_t41 as t41
from work_management_ai.agents.orchestrator.work_review import ReviewEditError, WorkReview

CASES = ("quote", "overlap")


def command(case: str, review: WorkReview) -> list[str]:
    if case not in CASES:
        raise ValueError("UNKNOWN_CASE")
    # Simulate an invalid decision locally. The model sees neither proposed
    # replacement nor the rejected quote. Reproduce the T42 command verbatim.
    first = dict(issue="PATH", call_id="work", quote=t41.DRAFT, replacement="Rejected")
    second = {**first, "quote": "Mọi đường" if case == "overlap" else "missing span"}
    try:
        review.apply(review.schema.model_validate({"corrections": [first, second]}))
    except ReviewEditError as error:
        if error.reason != case or not error.repair_hint:
            raise
        args = t41.command("counts", review)
        args[-1] += "\n\n" + error.repair_hint.replace(
            "using the supplied schema", "via the final function"
        )
        return args
    raise ValueError("EXPECTED_REJECTION")


def review_case(case: str) -> dict[str, object]:
    review = asyncio.run(t41.prepare("counts"))
    return t41.helium.run_decision(case, command(case, review), review.schema, review.apply)


if __name__ == "__main__":
    t41.helium.run_cli(__doc__, CASES, review_case)
