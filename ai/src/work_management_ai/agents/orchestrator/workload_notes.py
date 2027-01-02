"""Public facts that must survive free-form synthesis of weekly simulations."""

from collections.abc import Iterator, Sequence
from datetime import date
from string import punctuation

from work_management_ai.agents.assignment.reassignment import (
    CombinedBlock,
    CombinedPlan,
    TeamLoad,
    TeamOption,
)
from work_management_ai.agents.planning.decomposition import SplitAllocation, SplitLoad, SplitOption
from work_management_ai.agents.planning.exploration import exploration_summary
from work_management_ai.runtime.contracts import JsonValue
from work_management_ai.tools.planning.exploration import ExplorationResult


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


def _split_lines(split: SplitAllocation, vi: bool) -> Iterator[str]:
    label = "Chia việc" if vi else "Split"
    yield f"**{label} · {_label(split.task)}** ({split.remaining} h, {split.due:%d/%m/%Y})"
    for i, (part, owner) in enumerate(zip(split.parts, split.owners, strict=True), 1):
        dependencies = ", ".join(map(str, part.depends_on)) or ("không" if vi else "none")
        before = "Phần cần xong trước" if vi else "Prerequisites"
        yield (
            f"{i}. {_label(part.title)} · {_label(owner)} · {part.hours} h — "
            f"{_label(part.deliverable)} · {before} — {dependencies}."
        )


def _loads(rows: Sequence[TeamLoad | SplitLoad], week: int, vi: bool) -> Iterator[str]:
    for row in rows:
        w = row.week if isinstance(row, TeamLoad) else week
        label = "tuần" if vi else "week"
        spare = row.capacity - row.after
        status = ("dự phòng" if vi else "spare") if spare >= 0 else ("quá tải" if vi else "over")
        yield (
            f"- {_label(row.member)} · {label} {w} · {row.before} → {row.after}/{row.capacity} h"
            f" · {status} {abs(spare)} h"
        )


def _team_lines(plan: TeamOption, week: int, vi: bool) -> Iterator[str]:
    label = "Giờ quá tải" if vi else "Overload"
    yield f"{label} · {plan.overload_before} → {plan.overload_after} h"
    for change in plan.changes:
        move = change.source_week != change.target_week
        if change.in_progress or change.open_links or not change.due:
            # Retain the full synthesis for handoff risk and incomplete dates.
            raise ValueError("needs analysis")
        if move:
            unit = "tuần" if vi else "week"
            action = f"{_label(change.source)} · {unit} {change.source_week} → {change.target_week}"
        else:
            action = f"{_label(change.source)} → {_label(change.target)}"
        yield f"- {_label(change.task)} ({change.hours} h) · {action} · {change.due:%d/%m/%Y}"
    if isinstance(plan, CombinedPlan):
        yield from _split_lines(plan.split, vi)
    yield from _loads(plan.loads, week, vi)


def _assignment_lines(view: dict[str, JsonValue], vi: bool) -> Iterator[str]:
    if view.get("combined_plan") is True:
        if view.get("blocker") == "ALL_TASKS_DUE_BEFORE_TARGET_WEEK":
            block = CombinedBlock.model_validate(
                {k: v for k, v in view.items() if k in CombinedBlock.model_fields}
            )
            if not block.latest_due or not block.target_start:
                return
            if vi:
                yield (
                    f"Không thể kết hợp cả ba cách. Cả {block.task_count} việc đều có hạn "
                    f"chậm nhất {block.latest_due:%d/%m/%Y}, trước ngày bắt đầu tuần đích "
                    f"{block.target_start:%d/%m/%Y}."
                )
            else:
                yield (
                    f"Combined plan blocked. All {block.task_count} tasks are due by "
                    f"{block.latest_due}, before the target week starts on {block.target_start}."
                )
            return
        plan = CombinedPlan.model_validate(
            {k: v for k, v in view.items() if k in CombinedPlan.model_fields}
        )
        if plan.split_started or plan.split.external_links:
            return
        yield from _team_lines(plan, plan.week, vi)
    elif view.get("team_balance") is True:
        options = view.get("options")
        week = view.get("week")
        if not isinstance(options, list) or not isinstance(week, int) or view.get("summary_only"):
            return
        for i, option in enumerate(options, 1):
            if not isinstance(option, dict):
                raise ValueError("invalid option")
            team = TeamOption.model_validate(
                {k: v for k, v in option.items() if k in TeamOption.model_fields}
            )
            if i > 1:
                yield ""
            yield f"**Phương án {i}**" if vi else f"**Option {i}**"
            yield from _team_lines(team, week, vi)
    elif view.get("decomposition") and view.get("option") and "ranked_strategies" not in view:
        split = SplitOption.model_validate(view["option"])
        if split.external_links or split.total != split.remaining or not split.loads:
            return
        yield from _split_lines(split, vi)
        yield from _loads(split.loads, split.week, vi)
    else:
        return
    if view.get("search_limited"):
        yield ""
        yield "Phạm vi tìm kiếm có giới hạn." if vi else "The search was bounded."


def simulation_answer(output: dict[str, JsonValue], locale: str) -> str | None:
    """Render complete, verified projections only. Keep synthesis for richer cases."""
    vi = locale == "vi"
    try:
        view = output.get("transfer")
        if (
            isinstance(view, dict)
            and output.get("applied") is False
            and output.get("reassignment_pending") is False
        ):
            lines = list(_assignment_lines(view, vi))
            if lines:
                title = (
                    "Chỉ mô phỏng. Chưa áp dụng thay đổi."
                    if vi
                    else "Simulation only. No changes applied."
                )
                return title + "\n\n" + "\n".join(lines)
        if "exploration" in output and not output.get("week_move_review"):
            baseline = ExplorationResult.model_validate(output["exploration"])
            if baseline.trials and not baseline.incomplete:
                summary = exploration_summary(
                    baseline, list(baseline.trials), vi, bool(output.get("limited"))
                )
                return "\n\n".join(_label(line) for line in summary.splitlines())
    except (KeyError, ValueError):
        return None
    return None
