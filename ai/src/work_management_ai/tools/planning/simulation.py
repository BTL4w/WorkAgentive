"""Scoped read contract for Adaptive Planning."""

from datetime import date
from typing import Annotated, Literal, Protocol, runtime_checkable
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt, StrictInt

from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.week_move import WeekMovePlan

SIMULATE = "planning.simulate_week_moves@1"


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SimulationMove(_Contract):
    task_title: str = Field(min_length=1, max_length=200)
    target_week: Annotated[StrictInt, Field(ge=1, le=2147483647)] | Literal["NEXT"]


class SimulationInput(_Contract):
    project_ref: UUID
    baseline_version: StrictInt = Field(ge=1, le=2147483647)
    moves: tuple[SimulationMove, ...] = Field(min_length=1, max_length=5)


class WeeklyChange(_Contract):
    display_name: str | None = None
    membership_id: UUID
    week_id: UUID
    week_number: PositiveInt
    move_indices: tuple[int, ...] = Field(min_length=1, max_length=5)
    capacity: int | None = Field(ge=0)
    before: int = Field(ge=0)
    after: int = Field(ge=0)
    unknown_before: int = Field(ge=0)
    unknown_after: int = Field(ge=0)
    overload_before: int | None = Field(ge=0)
    overload_after: int | None = Field(ge=0)


class MoveCheck(_Contract):
    due: date | None
    start: date | None
    end: date | None
    deadline: Literal["UNKNOWN", "LATE", "WITHIN_WEEK", "AFTER_WEEK", "CLEAR"]
    blocked_by: int = Field(ge=0)
    blocks: int = Field(ge=0)
    uncertain_links: int = Field(ge=0)
    checked_links: int = Field(ge=0)

    @property
    def clear(self) -> bool:
        return self.deadline == "CLEAR" and not (
            self.blocked_by or self.blocks or self.uncertain_links
        )

    def summary(self, vi: bool) -> str:
        reasons = {
            "LATE": ("sẽ trễ hạn nếu dời", "would be past deadline if moved"),
            "UNKNOWN": ("chưa rõ hạn", "deadline unknown"),
            "AFTER_WEEK": ("hạn giao sau tuần đích", "due date after target week"),
            "CLEAR": ("trong hạn", "within deadline"),
        }
        if self.deadline == "WITHIN_WEEK":
            timing = (
                f"Hạn {self.due} nằm trong tuần {self.start} - {self.end}, "
                "cần kiểm tra ngày hoàn thành"
                if vi
                else f"Due date {self.due} falls within {self.start} - {self.end}, "
                "verify completion day"
            )
        else:
            timing = (
                f"{self.start} - {self.end}, "
                f"{reasons[self.deadline][0 if vi else 1]} ({self.due or '?'})"
            )
        parts = [timing]
        for count, label_vi, label_en in (
            (self.blocked_by, "việc tiên quyết ở tuần sau", "later prerequisites"),
            (self.blocks, "việc phụ thuộc bị ảnh hưởng", "successors at risk"),
            (self.uncertain_links, "quan hệ chưa rõ thứ tự", "unresolved dependencies"),
        ):
            if count:
                parts.append(f"{count} {label_vi if vi else label_en}")
        if not (self.blocks or self.blocked_by or self.uncertain_links):
            parts.append(
                "không thấy xung đột trong chuỗi phụ thuộc"
                if vi
                else "no dependency chain conflict found"
            )
        return ", ".join(parts)


class SimulationResult(_Contract):
    review: WeekMovePlan | None = Field(default=None, exclude=True)
    checks: tuple[MoveCheck, ...] = ()
    observed_at: AwareDatetime
    baseline_fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    changes: tuple[WeeklyChange, ...] = Field(min_length=2, max_length=10)

    def summary(self, vi: bool) -> str:
        lines = [
            (
                "Mô phỏng, chưa đổi lịch. Giờ đã biết / khả dụng, vượt tải (giờ)."
                if vi
                else "Simulation only. Known / available hours, overload (hours)."
            )
        ]
        members = list(dict.fromkeys(c.membership_id for c in self.changes))
        for c in self.changes:
            who = members.index(c.membership_id) + 1
            name = c.display_name or (f"Người {who}" if vi else f"Member {who}")
            label = f"{name}, tuần {c.week_number}" if vi else f"{name}, week {c.week_number}"
            capacity = c.capacity if c.capacity is not None else "?"
            before = c.overload_before if c.overload_before is not None else "?"
            after = c.overload_after if c.overload_after is not None else "?"
            lines.append(
                f"{label}: {c.before}/{capacity} → {c.after}/{capacity}, {before} → {after}"
            )
        if any(c.capacity is None or c.unknown_before or c.unknown_after for c in self.changes):
            lines.append(
                "Thiếu giờ khả dụng hoặc ước lượng công việc. Dấu ? nghĩa là chưa rõ."
                if vi
                else "Missing capacity or effort. ? means unknown."
            )
        else:
            total_before = sum(c.overload_before or 0 for c in self.changes)
            total_after = sum(c.overload_after or 0 for c in self.changes)
            label = (
                "Tổng số giờ vượt tải ở các tuần liên quan"
                if vi
                else "Total excess hours across affected weeks"
            )
            lines.append(f"{label} {total_before} → {total_after}")
        for index, check in enumerate(self.checks, 1):
            lines.append(f"#{index} · {check.summary(vi)}")
        if any(not check.clear for check in self.checks):
            lines.append(
                "Chưa khuyến nghị dời lịch." if vi else "Do not recommend applying this move."
            )
        return "\n".join(lines)


@runtime_checkable
class SimulationPort(Protocol):
    def can_simulate(self) -> bool: ...
    async def simulate(
        self, ref: ContextReference, request: SimulationInput
    ) -> SimulationResult | None: ...
