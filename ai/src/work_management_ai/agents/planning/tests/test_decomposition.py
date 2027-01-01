import pytest
from pydantic import ValidationError

from work_management_ai.agents.planning.decomposition import Breakdown, Part, SplitChoice


def part(name: str, *dependencies: int) -> Part:
    return Part(
        title=name, hours=2, skills=("sql",), deliverable="Check totals", depends_on=dependencies
    )


def test_ordered_parts() -> None:
    result = Breakdown(parts=(part("A"), part("B", 1)))
    assert SplitChoice(breakdown=result, clarification=None).breakdown == result
    for invalid in (
        (part("A"),),
        (part("A"), part("a")),
        (part("A", 2), part("B", 1)),
        (part("A"), part("B", 2)),
    ):
        with pytest.raises(ValidationError):
            Breakdown(parts=invalid)
    with pytest.raises(ValidationError):
        SplitChoice(breakdown=result, clarification="why?")
