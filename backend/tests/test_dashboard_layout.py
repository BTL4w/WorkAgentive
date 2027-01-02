from app.modules.assistant.domain.workload_view import present
from work_management_ai.agents.assignment.reassignment import CurrentWorkload
from work_management_ai.schemas.task_layout import TaskLayout


def test_weekly_dashboard_rejects_simulation_charts_without_losing_data() -> None:
    view = CurrentWorkload.model_validate(
        {
            "week": 2,
            "project_tasks": 1,
            "rows": [{"member": "Lan", "allocated": 8, "capacity": 40, "unknown_efforts": 0}],
        }
    )
    for name in ("line", "area", "grouped", "stacked", "bars"):
        raw = {"version": "2", "blocks": [name], "root": {"type": "column", "children": [name]}}
        snapshot, layout = present(view, raw)
        assert snapshot == view
        assert bool(layout) == (name in ("grouped", "stacked", "bars"))
        task = TaskLayout.read(
            {
                **raw,
                "blocks": [name, "table"],
                "columns": ["status"],
                "root": {"type": "column", "children": [name, "table"]},
            }
        )
        assert bool(task) == (name in ("line", "area"))
