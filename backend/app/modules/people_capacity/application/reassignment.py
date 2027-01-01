"""Rank safe one-task options without changing the workload."""

import hashlib
import json
from dataclasses import asdict, dataclass
from math import inf

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.people_capacity.adapters.reassignment import load_transfer_snapshot
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.decomposition import simulate_split, source_for_split
from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.reassignment import Candidate, TransferSnapshot, simulate
from work_management_ai.agents.assignment.reassignment import (
    ReassignmentPlan,
    ReassignmentScope,
    TeamBalance,
    TeamComparison,
    TransferComparison,
)
from work_management_ai.agents.planning.decomposition import (
    PreparedSplit,
    SplitAttempt,
    SplitComparison,
)
from work_management_ai.runtime.contracts import ContextReference


def compare_options(data: TransferSnapshot, scope: ReassignmentScope) -> TransferComparison:
    if scope.team_balance:
        raise ValueError("TEAM_SCOPE_REQUIRES_COMBINED_COMPARISON")
    choices, reasons = simulate(data, scope)

    def rank(c: Candidate) -> tuple[int, float, float, int, str, str]:
        opt = c.option
        relief = min(opt.source_before - opt.source_capacity, opt.hours)
        # Minimize the higher utilization. A zero-capacity source retains
        # infinite pressure unless all its work has been moved.
        remaining = opt.source_before - opt.hours
        pressure = max(
            remaining / opt.source_capacity if opt.source_capacity else (inf if remaining else 0),
            (opt.target_before + opt.hours) / opt.target_capacity,
        )
        started = int(opt.in_progress)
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

    async def split(
        self,
        project: ContextReference,
        scope: ReassignmentScope,
        attempt: SplitAttempt | None = None,
    ) -> PreparedSplit | SplitComparison | TeamComparison | None:
        req = scope.split
        if (
            not req
            or project.organization_id != self.actor.organization_id
            or project.resource_type.upper() != "PROJECT"
            or not project.version
        ):
            return None
        async with self.repo.authorized_read(self.actor, project, project.version) as db:
            if db is None:
                return None
            data = await load_transfer_snapshot(
                self.repo,
                db,
                self.actor.organization_id,
                project.resource_id,
                project.version,
                scope.week,
            )
            if data is None:
                return None
            if req.mode == "IF_NEEDED":
                whole = compare_team(
                    data,
                    ReassignmentScope(
                        week=scope.week, priority=scope.priority, team_balance=TeamBalance()
                    ),
                )
                if whole.options and whole.options[0].overload_after == 0:
                    return whole
            source = await source_for_split(
                db, self.actor.organization_id, data, scope.task_title, req
            )
            if isinstance(source, str):
                return SplitComparison(week=scope.week, blocker=source)
            if not attempt:
                return source.prepare()
            if attempt.fingerprint != source.fingerprint:
                return SplitComparison(week=scope.week, blocker="STALE_TASK_CONTEXT")
            if not attempt.choice.breakdown:
                return SplitComparison(
                    week=scope.week,
                    blocker="NEEDS_CLARIFICATION",
                    clarification=attempt.choice.clarification,
                )
            return simulate_split(data, source, req, attempt.choice.breakdown, scope.request_review)

    async def compare(
        self, project: ContextReference, scope: ReassignmentScope
    ) -> TransferComparison | TeamComparison | None:
        if (
            scope.split is not None
            or project.organization_id != self.actor.organization_id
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
                scope.team_balance.target_week if scope.team_balance else None,
            )
            if snapshot is None:
                return None
            if scope.team_balance:
                return compare_team(snapshot, scope)
            return compare_options(snapshot, scope)
