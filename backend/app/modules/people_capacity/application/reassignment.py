"""Rank safe one-task options without changing the workload."""

import hashlib
import json
from dataclasses import asdict, dataclass
from fractions import Fraction

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.people_capacity.adapters.reassignment import load_transfer_snapshot
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.domain.reassignment import Candidate, TransferSnapshot, simulate
from work_management_ai.agents.assignment.reassignment import (
    ReassignmentPlan,
    ReassignmentScope,
    TransferComparison,
)
from work_management_ai.runtime.contracts import ContextReference


def compare_options(data: TransferSnapshot, scope: ReassignmentScope) -> TransferComparison:
    choices, reasons = simulate(data, scope)

    def rank(c: Candidate) -> tuple[int, Fraction, Fraction, int, str, str]:
        opt = c.option
        relief = min(opt.source_before - opt.source_capacity, opt.hours)
        # Minimize the higher utilization. A zero-capacity source retains
        # infinite pressure unless all its work has been moved.
        remaining = opt.source_before - opt.hours
        pressure = max(
            Fraction(remaining, opt.source_capacity)
            if opt.source_capacity
            else Fraction(10**9 if remaining else 0),
            Fraction(opt.target_before + opt.hours, opt.target_capacity),
        )
        started = Fraction(int(opt.in_progress))
        first, second = (
            (started, pressure) if scope.priority == "CONTINUITY" else (pressure, started)
        )
        return (-relief, first, second, opt.open_links, str(c.task.id), str(c.recipient))

    choices.sort(key=rank)
    plan = None
    if scope.request_review and choices:
        chosen = choices[0]
        fingerprint = hashlib.sha256(
            json.dumps(asdict(data), default=str, sort_keys=True).encode()
        ).hexdigest()
        plan = ReassignmentPlan(
            project_id=data.workload.project_id,
            project_name=data.workload.project_name,
            project_version=data.workload.version,
            week_id=chosen.task.week,
            task_id=chosen.task.id,
            task_version=chosen.task.version,
            source_id=chosen.task.member,
            target_id=chosen.recipient,
            scope=scope,
            option=chosen.option,
            baseline_fingerprint=fingerprint,
        )
    return TransferComparison(
        week=scope.week,
        eligible_count=len(choices),
        options=tuple(c.option for c in choices[:3]),
        blockers=reasons,
        review=plan,
    )


@dataclass(frozen=True)
class ReassignmentService:
    actor: AuthenticatedActor
    repo: SimulationRepository

    async def compare(
        self, project: ContextReference, scope: ReassignmentScope
    ) -> TransferComparison | None:
        if (
            project.organization_id != self.actor.organization_id
            or project.resource_type.upper() != "PROJECT"
            or not project.version
        ):
            return None
        async with self.repo.authorized_read(self.actor, project, project.version) as db:
            if db is None:
                return None
            snapshot = await load_transfer_snapshot(
                self.repo,
                db,
                self.actor.organization_id,
                project.resource_id,
                project.version,
                scope.week,
            )
            return compare_options(snapshot, scope) if snapshot else None
