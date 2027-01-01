# T54 same-week workload comparison

Run from the repository root. OR-Tools is installed only in the temporary uv environment.

```sh
cd backend
PYTHONPATH=. uv run --with ortools==9.15.6755 python ../ai/evaluations/t54/compare.py
```

Each synthetic case runs three times. The columns give the case, initial overloaded
hours, remaining hours in the best application plan (initial if none), solver status
and solver remaining hours. To reproduce the baseline use the same script against
the backend and AI package from 8d5aec0.

All members have 40 hours of capacity. Each task can remain in place or go to
one qualified destination. Any recipient must finish within capacity. There are
at most five changes. Tasks share an eligible deadline and have no dependencies
or work in progress. Under these conditions the BALANCE objective minimizes
overload first, then squared loads, then changes. CP-SAT uses one worker, seed 1
and a one-second solve limit. Timings include building each comparison.

## Recorded run

All three runs per case agreed on remaining hours. Times are medians in ms on
the local development host. Only the primary objective is compared below.

| Case | Initial h | T52 h | T54 h | CP-SAT h | CP-SAT status | T54 ms | CP-SAT ms |
|---|---:|---:|---:|---:|---|---:|---:|
| Direct | 18 | 0 | 0 | 0 | OPTIMAL | 0.37 | 4.49 |
| Chain | 20 | 20 | 0 | 0 | OPTIMAL | 0.38 | 2.56 |
| Swap | 10 | 10 | 0 | 0 | OPTIMAL | 0.35 | 3.38 |
| 20 tasks, 8 members | 40 | 20 | 20 | 20 | OPTIMAL | 41.56 | 14.97 |
| 40 tasks, 100 members | 40 | 30 | 30 | 30 | FEASIBLE | 516.60 | 1103.81 |

The previous individual capacity check discarded both directions of the swap.
The team search now allows intermediate overload if remaining work can free
space and validates every receiving slot on the complete plan. Individual
transfers still need immediate capacity. No partial changes may be approved.

Keep CP-SAT as an evaluation dependency for now. Five cases do not establish
global optimality. The application limits expansion work to 100,000 attempts
for the supported roster and narrows the beam from 16 when necessary. A pruned
search can miss feasible plans and returns search_limited. Larger requests can
ask for up to 40 changes and 10 alternatives (defaults 5 and 3). Counts are upper
bounds unless min_changes also specifies a minimum. The benchmark excludes
week moves, task splitting, heterogeneous capacity and approval latency.

## Manager advice checks (T54.1)

Use the same simulated workload for BALANCE and CONTINUITY. With equal overload
relief and an in-progress task due today, confirm the response explains how
utilization and handoff disruption differ. The first option follows the selected
priority. An alternative with fewer started tasks is identified only among the
returned options with identical relief. Check that facts-only requests stay
factual, a blocked mixed request has no recommendation, and no alternate plan
is described as pending. Repeat using compact observations. Counts of open
links alone do not establish a risk level. Dates are relative to the snapshot.

## Mixed-plan latency check (T54.1.5)

On the local demo, run the same read-only week 1 request in fresh conversations.
Require both a transfer and a move to week 2 with unchanged due dates. Record
elapsed UI time, completed specialists and the resulting facts. The original
41.62 s run used Assignment and Planning. An intermediate Planning-only run
took 37.00 s and only examined overloaded assignees. The joint comparison
checks all scoped open tasks. For this case all three deadlines precede
January 4. The service can skip all three week-move simulations. Current load
is 48/40 hours for Vũ Bảo Quân. There is no valid combined option or card.
No conclusion about transfer-only relief follows from this result.

The regression test in backend/tests/test_team_balance.py counts calls to
review_plan and keeps undated tasks eligible for the full check. UI times
include generation and provider variability. Record multiple trials and
inspect advice separately from the presence of an approval card.

Two final trials on January 1, 2027 took 15.32 s and 14.55 s. Both delegated
only to Assignment and correctly gave the date range and blocked outcome.
The first still offered to analyze transfers separately. Neither ran that
extra simulation or created a card.

## Local demo with five and ten options (T54.1.6)

The dated January 2027 demo has a separate planned week 4, January 18–24.
To reproduce it on a fresh copy of that demo, run the following from the
repository root. The seed checks the database name, project, active assignee
and week 3 before inserting. It refuses an occupied week and leaves an existing
seed untouched. Run only against the local demo. These are persistent inserts.

```sh
docker exec -i ai-native-work-management-postgres-1 sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d work_management_demo_20270101' \
  < ai/evaluations/t54/seed_demo_week4.sql
```

In separate manager conversations, use this request with 5 and then 10 options.

> Hãy so sánh tối đa 5 phương án cân bằng tải trong tuần 4 cho cả đội Hải Đăng
> Logistics, tối đa 5 việc mỗi phương án. Chỉ đổi người trong tuần, giữ nguyên
> hạn giao. Chỉ mô phỏng, không tạo thẻ. Khuyến nghị ngắn gọn phương án tốt nhất.

Eight tasks total 64 hours for Vũ Bảo Quân (40 available). Đặng Mai Trang
has 36 available. Expect 24 hours of overload before and zero after the first
option. The preferred transfer totals 30 hours across three tasks. Tied task
sets can vary by ID. Verify 5 and 10 rows respectively, no approval card,
and the last row expands on desktop and mobile. A bounded search can omit
other alternatives. Phase out the dated fixture once the deadlines pass.
