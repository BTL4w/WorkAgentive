"""Verified facts for comparing same-week changes of assignee."""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from app.modules.people_capacity.domain.workload_simulation import WorkloadSnapshot


@dataclass(frozen=True)
class TeamMember:
    id: UUID
    name: str
    skills: tuple[str, ...]


@dataclass(frozen=True)
class TaskRequirements:
    id: UUID
    skills: tuple[str, ...]
    in_progress: bool


@dataclass(frozen=True)
class TransferSnapshot:
    workload: WorkloadSnapshot
    team: tuple[TeamMember, ...]
    requirements: tuple[TaskRequirements, ...]
    today: date
