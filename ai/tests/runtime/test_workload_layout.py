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


def test_shared_browser_contract() -> None:
    import json
    from pathlib import Path

    cases = (
        Path(__file__).resolve().parents[3]
        / "frontend/src/features/assistant/generative-ui/layout-cases.json"
    )
    for valid, raw in json.loads(cases.read_text()):
        assert (WorkloadLayout.read(raw) is not None) == valid, raw


def test_task_charts_require_the_correct_axes_and_verified_table() -> None:
    from work_management_ai.schemas.task_layout import TaskLayout

    for chart in ("pie", "donut", "bars"):
        raw = {"blocks": [chart, "line", "table"], "columns": ["status"]}
        assert TaskLayout.read(raw) is None
        assert TaskLayout.read({**raw, "group_by": "status"})
    assert TaskLayout.read({"blocks": ["area", "table"], "columns": ["due_date"]})
    assert TaskLayout.read({"blocks": ["line"], "columns": ["due_date"]}) is None
    assert TaskLayout.read({"blocks": ["stacked", "table"], "columns": ["status"]}) is None


@pytest.mark.parametrize(
    ("capacity", "unknown", "expected"),
    [(None, 0, {}), (40, 1, {}), (0, 0, {"spare": 0, "excess": 8, "net": -8})],
)
def test_capacity_totals_need_complete_rows(
    capacity: int | None, unknown: int, expected: dict[str, int]
) -> None:
    from work_management_ai.agents.assignment.reassignment import CurrentMemberLoad, CurrentWorkload

    member = CurrentMemberLoad(
        member="Lan", allocated=8, capacity=capacity, unknown_efforts=unknown
    )
    assert CurrentWorkload(week=1, project_tasks=1, rows=(member,)).capacity_totals() == expected


def test_layout_selection_uses_existing_delegation_and_drops_invalid_tree() -> None:
    from uuid import uuid4

    from work_management_ai.tools.delegation.contracts import DelegateAgentInputV2

    request = {
        "agent_id": "assignment",
        "objective": "Show shares and utilization",
        "expected_result": "Weekly load",
        "current_workload_week": 2,
        "context_ref_ids": [str(uuid4())],
    }
    for weights in ([1, 2], [0, 2]):
        args = DelegateAgentInputV2.model_validate(
            {
                **request,
                "workload_layout": {
                    "version": "2",
                    "blocks": ["donut", "bars"],
                    "root": {"type": "row", "weights": weights, "children": ["donut", "bars"]},
                },
            }
        )
        assert bool(args.workload_layout) == (weights == [1, 2])
        assert args.current_workload_week == 2
