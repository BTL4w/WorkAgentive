"""Public facts that must survive free-form synthesis of weekly simulations."""

from collections.abc import Iterator
from datetime import date
from string import punctuation

from work_management_ai.runtime.contracts import JsonValue


def _rows(value: JsonValue) -> Iterator[dict[str, JsonValue]]:
    if isinstance(value, list):
        yield from (item for item in value if isinstance(item, dict))


def _label(value: str) -> str:
    # Display untrusted names as literal Markdown text.
    return "".join("\\" + c if c in punctuation else c for c in " ".join(value.split()))


def _warning(due: str, locale: str) -> str:
    if locale == "vi":
        return (
            f"Hạn {date.fromisoformat(due):%d/%m/%Y} nằm trong tuần đích. "
            "Cần kiểm tra lịch từng ngày để xác nhận có thể hoàn thành đúng hạn."
        )
    return (
        f"The {due} deadline falls within the target week. "
        "Check the daily schedule to confirm on-time completion."
    )


def planning_notes(output: dict[str, JsonValue], locale: str) -> Iterator[str]:
    exploration = output.get("exploration")
    trials = list(_rows(exploration.get("trials"))) if isinstance(exploration, dict) else []
    simulation = output.get("simulation")
    if isinstance(simulation, dict):
        trials.append(simulation)
    for trial in trials:
        for check in _rows(trial.get("checks")):
            due = check.get("due")
            if check.get("deadline") == "WITHIN_WEEK" and isinstance(due, str):
                yield _warning(due, locale)


def assignment_notes(output: dict[str, JsonValue], locale: str) -> Iterator[str]:
    view = output.get("transfer")
    if not isinstance(view, dict):
        return
    vi = locale == "vi"
    plans: list[tuple[str, dict[str, JsonValue]]] = []
    if view.get("combined_plan"):
        plans.append(("", view))
        transfers: list[str] = []
        total = 0
        for change in _rows(view.get("changes")):
            if change.get("source_week") != change.get("target_week"):
                continue
            title, hours = change.get("task"), change.get("hours")
            if isinstance(title, str) and isinstance(hours, int):
                transfers.append(f"{_label(title)} ({hours} h)")
                total += hours
        if len(transfers) > 1:
            lead = "Mô phỏng đổi người nguyên việc" if vi else "Simulated whole-task transfers"
            yield f"{lead} · {total} h — " + ", ".join(transfers) + "."
    if view.get("decomposition"):
        split = view.get("option") or view.get("bundle")
        if isinstance(split, dict):
            plans.append(("Chia việc" if vi else "Split", split))
        for key, label in (
            ("transfers", "Đổi người" if vi else "Transfer"),
            ("schedule", "Dời tuần" if vi else "Week move"),
        ):
            comparison = view.get(key)
            if isinstance(comparison, dict):
                plans.extend((label, plan) for plan in _rows(comparison.get("options")))
    if view.get("team_balance"):
        for i, plan in enumerate(_rows(view.get("options")), 1):
            plans.append((f"Phương án {i}" if vi else f"Option {i}", plan))
    for label, plan in plans:
        prefix = f"{label} · " if label else ""
        for change in _rows(plan.get("changes")):
            due, end = change.get("due"), change.get("target_end")
            # review_plan has already checked that the due date is in the destination.
            if isinstance(due, str) and isinstance(end, str) and due < end:
                yield prefix + _warning(due, locale)
        full: list[str] = []
        for row in _rows(plan.get("loads")):
            capacity, name = row.get("capacity"), row.get("member")
            week = row.get("week", view.get("week"))
            if (
                isinstance(name, str)
                and isinstance(capacity, int)
                and capacity > 0
                and row.get("after") == capacity
                and isinstance(week, int)
            ):
                unit = "tuần" if vi else "week"
                full.append(f"{_label(name)} ({unit} {week}, {capacity}/{capacity} h)")
        if full:
            lead = "Hết giờ dự phòng sau mô phỏng" if vi else "No spare hours after simulation"
            yield prefix + lead + " — " + ", ".join(full) + "."
