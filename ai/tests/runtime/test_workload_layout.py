import pytest

from work_management_ai.schemas.workload_layout import WorkloadLayout


def test_table_keeps_requested_order() -> None:
    layout = WorkloadLayout.read(
        {"blocks": ["table", "metrics"], "columns": ["spare", "after"], "group_by": "member"}
    )
    assert layout and layout.columns == ("spare", "after")
    assert layout.blocks == ("table", "metrics")
    assert WorkloadLayout.read(layout.model_dump(mode="json")) == layout


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"blocks": ["bars"], "action": "approve"},
        {"blocks": ["bars"], "version": "2"},
        {"blocks": ["bars", "bars"]},
        {"blocks": ["table"]},
        {"blocks": ["metrics", "comparison"]},
        {"blocks": ["table"], "columns": ["before", "before"]},
        {"blocks": ["table"], "columns": ["salary"]},
        {"blocks": ["metrics"], "data": [42]},
    ],
)
def test_unusable_layout_is_absent(raw: object) -> None:
    assert WorkloadLayout.read(raw) is None


def test_ranked_options_can_show_both_exact_hours_and_a_chart() -> None:
    layout = WorkloadLayout.read(
        {
            "blocks": ["recommendation", "comparison", "table", "bars"],
            "columns": ["before", "after", "spare"],
        }
    )
    assert layout and layout.blocks == ("recommendation", "comparison", "table", "bars")
