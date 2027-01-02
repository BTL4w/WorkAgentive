"""A bounded, read-only view of cited tasks. No model-controlled values."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.work.domain.tasks import TaskStatus
from work_management_ai.schemas.task_layout import TaskLayout


class TaskRow(BaseModel):
    evidence_id: str
    version: int
    title: str
    status: TaskStatus
    due_date: date | None


class TaskView(BaseModel):
    layout: TaskLayout
    limited: bool
    rows: tuple[TaskRow, ...] = Field(min_length=1, max_length=16)
    scope: Literal["displayed_rows"] = "displayed_rows"
