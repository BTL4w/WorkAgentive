"""H19. Put unchecked completion dates beside task deadlines in H18 reviews."""

from random import Random

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h18 as h18


def schedule() -> list[tuple[int, str]]:
    """Reuse H18 decisions only when the complete command is unchanged."""
    changed: list[str] = []
    for key, probe in h18.CASES.items():
        review = h18.prepare_case(key)
        baseline = helium.review_command(review, probe.question)
        if helium.review_command(review, probe.question, arm="H19") != baseline:
            changed.append(key)
    rng = Random(19)
    return [(trial, key) for trial in (1, 2, 3) for key in rng.sample(changed, len(changed))]


def review_case(key: str) -> dict[str, object]:
    return helium.run_review(key, h18.prepare_case(key), h18.CASES[key].question, arm="H19")


if __name__ == "__main__":
    helium.run_cli(__doc__, h18.CASES, review_case)
