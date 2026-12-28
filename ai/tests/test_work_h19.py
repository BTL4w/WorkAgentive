"""H19 changes only the placement of explicit date coverage in a single Work result."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h18 as h18
from evaluations.skills.ablation import work_h19 as h19
from evaluations.skills.ablation.work_h13 import request_for

GAP = "NOT_CHECKED_DUE_DATES_ONLY"


def test_h19_moves_only_date_coverage_and_preserves_every_other_cell() -> None:
    changed = set(h19.schedule())
    assert len(changed) == 72
    for key, probe in h18.CASES.items():
        review = h18.prepare_case(key)
        original = deepcopy(review)
        baseline = request_for(review, probe.question, "H15C")
        variant = request_for(review, probe.question, "H19")
        assert review == original
        assert baseline.items[0] == variant.items[0]
        assert baseline.response_schema is variant.response_schema
        assert not variant.tools
        before, after = baseline.items[1].content, variant.items[1].content
        assert isinstance(before, str) and isinstance(after, str)
        if probe.scenario.topic == "date" and probe.state != "unchecked":
            assert before == after
            assert all((trial, key) not in changed for trial in (1, 2, 3))
            continue
        assert all((trial, key) in changed for trial in (1, 2, 3))
        # Compare raw cells before decoding escaped pipes in task titles.
        prefix, tasks = before.split("<tasks>")
        old_table, suffix = tasks.split("</tasks>")
        new_prefix, new_tasks = after.split("<tasks>")
        new_table, new_suffix = new_tasks.split("</tasks>")
        assert prefix == new_prefix
        assert new_suffix == suffix.replace(f"completion_dates: {GAP}\n", "")
        rows = new_table.strip().splitlines()
        header = rows[0].split("|")
        index = header.index(" Due ") + 1
        old_rows = old_table.strip().splitlines()
        for i, (line, previous) in enumerate(zip(rows, old_rows, strict=True)):
            cells = line.split("|")
            expected_cell = ("task.completion_date_status", "---")[i] if i < 2 else "UNCHECKED"
            assert cells.pop(index).strip() == expected_cell
            assert "|".join(cells) == previous


@pytest.mark.parametrize("marker", [None, "VERIFIED"])
def test_missing_task_fields_do_not_imply_unchecked_dates(marker: str | None) -> None:
    key = "kho-date-direct-unchecked-due"
    review = h18.prepare_case(key)
    (obs,) = review.observations.values()
    assert isinstance(obs, dict) and isinstance(obs["work_coverage"], dict)
    coverage = obs["work_coverage"]
    if marker is None:
        del coverage["completion_dates"]
    else:
        coverage["completion_dates"] = marker
    question = h18.CASES[key].question
    assert helium.review_command(review, question, arm="H19") == helium.review_command(
        review, question
    )


@pytest.mark.parametrize("state", ["absent", "recorded"])
def test_conflicting_coverage_never_overwrites_a_task_or_calls_the_model(state: str) -> None:
    key = f"may-date-direct-{state}-value"
    review = h18.prepare_case(key)
    (obs,) = review.observations.values()
    assert isinstance(obs, dict) and isinstance(obs["work_coverage"], dict)
    obs["work_coverage"]["completion_dates"] = GAP
    original = deepcopy(review)
    with (
        patch("subprocess.run") as run,
        pytest.raises(ValueError, match="CONFLICTING_COMPLETION_COVERAGE"),
    ):
        helium.run_review(key, review, h18.CASES[key].question, arm="H19")
    run.assert_not_called()
    assert review == original
