"""Compare same-week search against CP-SAT on synthetic cases. See README.md."""

from dataclasses import dataclass
from datetime import date
from statistics import median
from time import perf_counter
from uuid import UUID

from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.reassignment import (
    TaskRequirements,
    TeamMember,
    TransferSnapshot,
)
from app.modules.people_capacity.domain.workload_simulation import (
    SimulationTask,
    WeekLoad,
    WorkloadSnapshot,
)
from ortools.sat.python import cp_model

from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance


@dataclass(frozen=True)
class Case:
    name: str
    fixed: tuple[int, ...]
    # source, hours, qualified destinations. All capacities are 40 hours.
    work: tuple[tuple[int, int, tuple[int, ...]], ...]
    limit: int = 5

    def snapshot(self):
        start, end = date(2030, 1, 7), date(2030, 1, 13)
        project, week = UUID(int=1001), UUID(int=1002)
        team = tuple(
            TeamMember(
                UUID(int=i + 1),
                f"Member {i}",
                tuple(f"s{j}" for j, (_, _, dst) in enumerate(self.work) if i in dst),
            )
            for i in range(len(self.fixed))
        )
        tasks = tuple(
            SimulationTask(
                UUID(int=2000 + j), project, 1, team[src].id, week, h, True, end, f"Task {j}"
            )
            for j, (src, h, _) in enumerate(self.work)
        )
        weeks = tuple(
            WeekLoad(m.id, week, 1, 40, 0, (h,) if h else (), start, end)
            for m, h in zip(team, self.fixed, strict=True)
        )
        return TransferSnapshot(
            WorkloadSnapshot(project, 1, tasks, weeks, project_name="Demo"),
            team,
            tuple(TaskRequirements(t.id, (f"s{j}",), False) for j, t in enumerate(tasks)),
            start,
        )

    def solve(self):
        model = cp_model.CpModel()
        x = {
            (j, d): model.new_bool_var(f"x{j}_{d}")
            for j, (_, _, dst) in enumerate(self.work)
            for d in dst
        }
        for j, (_, _, dst) in enumerate(self.work):
            model.add_at_most_one(x[j, d] for d in dst)
        count = sum(x.values())
        model.add(count <= self.limit)
        total = sum(self.fixed) + sum(h for _, h, _ in self.work)
        excess = []
        squares = []
        for i, base in enumerate(self.fixed):
            load = model.new_int_var(0, total, f"hours{i}")
            incoming = [(v, self.work[j][1]) for (j, d), v in x.items() if d == i]
            outgoing = [(v, self.work[j][1]) for (j, _), v in x.items() if self.work[j][0] == i]
            model.add(
                load
                == base
                + sum(h for src, h, _ in self.work if src == i)
                + sum(v * h for v, h in incoming)
                - sum(v * h for v, h in outgoing)
            )
            for v, _ in incoming:
                model.add(load <= 40).only_enforce_if(v)
            over = model.new_int_var(0, total, f"excess{i}")
            model.add_max_equality(over, [0, load - 40])
            excess.append(over)
            square = model.new_int_var(0, total**2, f"square{i}")
            model.add_multiplication_equality(square, [load, load])
            squares.append(square)
        model.minimize((sum(excess) * (total**2 + 1) + sum(squares)) * (self.limit + 1) + count)
        solver = cp_model.CpSolver()
        solver.parameters.num_workers = 1
        solver.parameters.random_seed = 1
        solver.parameters.max_time_in_seconds = 1
        status = solver.solve(model)
        return solver.status_name(status), solver.value(sum(excess)) if status in (
            cp_model.OPTIMAL,
            cp_model.FEASIBLE,
        ) else None


def run(case: Case):
    data = case.snapshot()
    scope = ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=case.limit))
    initial = sum(
        max(0, h + sum(e for src, e, _ in case.work if src == i) - 40)
        for i, h in enumerate(case.fixed)
    )
    beam = []
    cp = []
    for _ in range(3):
        t = perf_counter()
        result = compare_team(data, scope)
        beam.append((perf_counter() - t) * 1000)
        t = perf_counter()
        status, exact = case.solve()
        cp.append((perf_counter() - t) * 1000)
        print(
            case.name,
            initial,
            result.options[0].overload_after if result.options else initial,
            status,
            exact,
            flush=True,
        )
    print(f"{case.name} median ms: beam={median(beam):.2f} cp={median(cp):.2f}", flush=True)


if __name__ == "__main__":
    for case in (
        Case("direct", (34, 10), ((0, 14, (1,)), (0, 10, (1,)))),
        Case("chain", (40, 20, 20), ((0, 20, (1,)), (1, 10, (2,)))),
        Case("swap", (30, 20), ((0, 20, (1,)), (1, 10, (0,)))),
        Case("medium", (0,) * 8, tuple((0, 4, tuple(range(1, 8))) for _ in range(20))),
        Case("dense", (0,) * 100, tuple((0, 2, tuple(range(1, 100))) for _ in range(40))),
    ):
        run(case)
