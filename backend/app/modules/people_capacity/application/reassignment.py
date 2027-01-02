"""Rank safe one-task options without changing the workload."""

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.people_capacity.adapters.reassignment import (
    load_current_week,
    load_transfer_snapshot,
)
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.combined_balance import combine
from app.modules.people_capacity.application.decomposition import simulate_split, source_for_split
from app.modules.people_capacity.application.multi_split import select_sources, simulate_batch
from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.load_ranking import LoadProfile, LoadRank, ranking_reason
from app.modules.people_capacity.domain.reassignment import Candidate, TransferSnapshot, simulate
from app.modules.people_capacity.domain.workload_simulation import WorkloadSnapshot, allocations
from work_management_ai.agents.assignment.reassignment import (
    CombinedBlock,
    CombinedPlan,
    CurrentMemberLoad,
    CurrentWorkload,
    ReassignmentPlan,
    ReassignmentScope,
    StrategyComparison,
    StrategyImpact,
    StrategyName,
    TeamBalance,
    TeamComparison,
    TransferComparison,
)
from work_management_ai.agents.planning.decomposition import (
    BatchChoice,
    PreparedSplit,
    SplitAttempt,
    SplitChoice,
    SplitComparison,
)
from work_management_ai.runtime.contracts import ContextReference


def compare_options(data: TransferSnapshot, scope: ReassignmentScope) -> TransferComparison:
    if scope.team_balance:
        raise ValueError("TEAM_SCOPE_REQUIRES_COMBINED_COMPARISON")
    choices, reasons = simulate(data, scope)

    rows = [
        r
        for r in allocations(data.workload, ())
        if r.number == scope.week and not r.unknown_efforts and r.effective_hours is not None
    ]
    profile = LoadProfile(
        {r.member: r.allocated_hours for r in rows},
        {r.member: r.effective_hours or 0 for r in rows},
    )

    def rank(c: Candidate) -> tuple[LoadRank, int, UUID, UUID]:
        opt = c.option
        relief = min(opt.source_before - opt.source_capacity, opt.hours)
        impact = profile.measure(
            {
                c.task.member: opt.source_before - opt.hours,
                c.recipient: opt.target_before + opt.hours,
            }
        )
        return (
            impact.rank(-relief, int(opt.in_progress), scope.priority),
            opt.open_links,
            c.task.id,
            c.recipient,
        )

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
        priority=scope.priority,
        week=scope.week,
        eligible_count=len(choices),
        options=tuple(c.option for c in choices[:3]),
        blockers=reasons,
        review=plan,
    )


def compare_strategies(
    data: TransferSnapshot, scope: ReassignmentScope, split: SplitComparison, started: bool
) -> StrategyComparison:
    request = scope.split
    if not request or request.mode != "COMPARE" or scope.request_review:
        raise ValueError("EXPECTED_COMPARISON")

    def whole(target: int | None) -> TeamComparison:
        return compare_team(
            data,
            ReassignmentScope(
                week=scope.week,
                priority=scope.priority,
                team_balance=TeamBalance(
                    allow_transfers=target is None, target_week=target, max_options=1
                ),
            ),
        )

    rows = allocations(data.workload, ())
    result = StrategyComparison(
        **split.model_dump(),
        transfers=whole(None),
        schedule=whole(request.target_week) if request.target_week else None,
        overload_before=sum(row.overload_hours or 0 for row in rows if row.number == scope.week),
        split_started=started,
    )

    impacts = result.ranked()
    if len(impacts) < 2:
        return result
    # Only the backend has the complete comparison baseline, including unchanged weeks.
    names = {m.id: m.name for m in data.team}
    profile = LoadProfile(
        {(names[r.member], r.number): r.allocated_hours for r in rows},
        {(names[r.member], r.number): r.effective_hours or 0 for r in rows},
    )
    changes: dict[StrategyName, dict[tuple[str, int], int]] = {}
    whole_plans: dict[StrategyName, TeamComparison | None] = {
        "transfers": result.transfers,
        "schedule": result.schedule,
    }
    for method, plan in whole_plans.items():
        if plan and plan.options:
            changes[method] = {(r.member, r.week): r.after for r in plan.options[0].loads}
    if split.option:
        changes["split"] = {(r.member, scope.week): r.after for r in split.option.loads}

    def rank(item: StrategyImpact) -> tuple[LoadRank, int, int]:
        impact = profile.measure(changes[item.strategy])
        return (
            impact.rank(item.overload_after, item.started_tasks, scope.priority),
            item.changes,
            item.links,
        )

    ordered = sorted(impacts, key=rank)
    order = tuple(item.strategy for item in ordered)
    reason = ranking_reason(rank(ordered[0]), rank(ordered[1]))
    return result.model_copy(update={"strategy_order": order, "ranking_reason": reason})


def current_team_load(data: WorkloadSnapshot, week: int, count: int) -> CurrentWorkload | None:
    names = {w.member: w.display_name for w in data.weeks}
    if (
        not names
        or len(names) != len(data.weeks)
        or any(w.number != week or not w.display_name for w in data.weeks)
    ):
        return None
    return CurrentWorkload(
        week=week,
        project_tasks=count,
        rows=tuple(
            CurrentMemberLoad(
                member=names[r.member] or "",
                allocated=r.allocated_hours,
                capacity=r.effective_hours,
                unknown_efforts=r.unknown_efforts,
            )
            for r in allocations(data, ())
        ),
    )


@dataclass(frozen=True)
class ReassignmentService:
    actor: AuthenticatedActor
    repo: SimulationRepository

    async def current_workload(
        self, project: ContextReference, week: int
    ) -> CurrentWorkload | None:
        if (
            project.organization_id != self.actor.organization_id
            or project.resource_type.upper() != "PROJECT"
            or not project.version
        ):
            return None
        async with self.repo.authorized_read(self.actor, project, project.version) as db:
            if db is None:
                return None
            result = await load_current_week(
                self.repo,
                db,
                self.actor.organization_id,
                project.resource_id,
                project.version,
                week,
            )
            return current_team_load(result[0], week, result[1]) if result else None

    async def split(
        self,
        project: ContextReference,
        scope: ReassignmentScope,
        attempt: SplitAttempt | None = None,
    ) -> PreparedSplit | SplitComparison | TeamComparison | CombinedPlan | None:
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
                req.target_week,
            )
            if data is None:
                return None
            return await self.simulate_split_in_session(db, data, scope, attempt)

    async def simulate_split_in_session(
        self,
        db: AsyncSession,
        data: TransferSnapshot,
        scope: ReassignmentScope,
        attempt: SplitAttempt | None,
    ) -> PreparedSplit | SplitComparison | TeamComparison | CombinedPlan:
        """The authorized caller owns the transaction and its exact two-week snapshot."""
        req = scope.split
        if req is None:
            raise ValueError("MISSING_SPLIT_REQUEST")
        if req.mode == "IF_NEEDED":
            whole = compare_team(
                data,
                ReassignmentScope(
                    week=scope.week, priority=scope.priority, team_balance=TeamBalance()
                ),
            )
            if whole.options and whole.options[0].overload_after == 0:
                return whole
        # A split can only consume capacity in the source week. Preserve the
        # full authorized snapshot separately for evaluating week moves.
        current = data
        if req.target_week:
            w = data.workload
            current = replace(
                data,
                workload=replace(
                    w, weeks=tuple(slot for slot in w.weeks if slot.number == scope.week)
                ),
            )
        if req.mode == "COMBINE":
            assert req.target_week is not None
            # A mandatory move can rule out the entire plan before asking for
            # decomposition evidence or spending a Planning call.
            dest = next((r for r in data.workload.weeks if r.number == req.target_week), None)
            if not dest or not dest.start or dest.start <= data.today:
                return CombinedBlock(
                    week=scope.week,
                    target_week=req.target_week,
                    blocker="DESTINATION_WEEK_UNAVAILABLE",
                )
            if len(data.workload.tasks) < 3:
                return CombinedBlock(
                    week=scope.week,
                    target_week=req.target_week,
                    blocker="NEED_THREE_DISTINCT_TASKS",
                )
            dates = [t.due for t in data.workload.tasks if t.due]
            if len(dates) == len(data.workload.tasks) and max(dates) < dest.start:
                return CombinedBlock(
                    week=scope.week,
                    target_week=req.target_week,
                    latest_due=max(dates),
                    task_count=len(dates),
                    target_start=dest.start,
                    blocker="ALL_TASKS_DUE_BEFORE_TARGET_WEEK",
                )
            if scope.task_title:
                source = await source_for_split(
                    db, self.actor.organization_id, current, scope.task_title, req
                )
            else:
                selected = await select_sources(db, self.actor.organization_id, current, req)
                source = selected if isinstance(selected, str) else selected.sources[0]
            if isinstance(source, str):
                return CombinedBlock(week=scope.week, target_week=req.target_week, blocker=source)
            return combine(data, source, scope, attempt)
        if req.max_tasks > 1:
            selection = await select_sources(db, self.actor.organization_id, current, req)
            if isinstance(selection, str):
                return SplitComparison(week=scope.week, blocker=selection)
            if len(selection.sources) != 1:
                if not attempt:
                    return PreparedSplit(
                        candidates=selection.planning_facts(current),
                        fingerprint=selection.fingerprint,
                    )
                if attempt.fingerprint != selection.fingerprint:
                    return SplitComparison(week=scope.week, blocker="STALE_TASK_CONTEXT")
                if not isinstance(attempt.choice, BatchChoice):
                    return SplitComparison(week=scope.week, blocker="INVALID_SPLIT_SCOPE")
                return simulate_batch(
                    current, selection, req, attempt.choice, priority=scope.priority
                )
            source = selection.sources[0]
        else:
            source = await source_for_split(
                db, self.actor.organization_id, current, scope.task_title, req
            )
        if isinstance(source, str):
            result = SplitComparison(week=scope.week, blocker=source)
        elif not attempt:
            return source.prepare()
        elif attempt.fingerprint != source.fingerprint:
            result = SplitComparison(week=scope.week, blocker="STALE_TASK_CONTEXT")
        elif not isinstance(attempt.choice, SplitChoice):
            result = SplitComparison(week=scope.week, blocker="INVALID_SPLIT_SCOPE")
        elif not attempt.choice.breakdown:
            result = SplitComparison(
                week=scope.week,
                blocker="NEEDS_CLARIFICATION",
                clarification=attempt.choice.clarification,
            )
        else:
            result = simulate_split(
                current, source, req, attempt.choice.breakdown, scope.request_review
            )
        if req.mode == "COMPARE":
            return compare_strategies(
                data, scope, result, not isinstance(source, str) and source.facts.started
            )
        return result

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
