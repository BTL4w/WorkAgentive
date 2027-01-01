# T49.8 and T49.9 regression checks

The 17:43 demo turn on 2027-01-01 completed Assignment but recorded
`tool.denied` with `TOOL_OUTPUT_LIMIT` on the last delegation. The job later
exhausted its attempts. The worker log did not capture the intervening exception.

Replaying the saved child result in the delegation test harness with the test
organization ID produced a 24,499-byte envelope. Omitting the optional explanation
from the parent observation reduced this to 13,663 bytes. All 54 member-week rows
and evidence references remain available. The original child record keeps the
explanation. If the complete snapshot still exceeds 16 KiB, the verified read
settles with a size error. A write with uncertain effects still requires recovery.

Run from `backend/` with no live model calls.

```sh
uv run pytest ../ai/tests/runtime/test_delegate_agent_v2.py -k workload_read_preserves
uv run pytest ../ai/src/work_management_ai/agents/planning/tests/test_adaptive_harness.py -k week_change_requires
```

## Conversation checks

Use a demo project with one overloaded week and tasks whose deadlines prevent
moving them to the following week. Check the reply and the recorded effects.

1. Ask the assistant to choose a task and move it. When no verified move exists,
   expect the conflict and no card. Accepting a delay in chat cannot override it.
2. Keep all deadlines fixed and ask for a staffing proposal for approval.
   Check that spare capacity is described as preliminary evidence. No reassignment
   card or change of assignee should be claimed from a workload read.
3. Repeat with a single eligible week move. Only a verified preview with review
   intent may produce a card. Check that the schedule stays unchanged until approval.

The automated cases cover the delegation envelope, replay and review eligibility.
The wording and strategy of live model replies require separate evaluation.

## Local restart after a specialist manifest edit

Restart the API and worker from the same checkout before submitting a fresh
turn. The API admits turns with pinned specialist fingerprints. A worker with
different fingerprints rejects them before the first session event. A successful
title job does not verify the turn driver. Check the new run's specialist versions
in `execution_plan.driver_pin` and confirm that the turn itself completes.
Preserve saved pins on old turns.

## Verify the reply after a blocked simulation

Run `uv run pytest ../ai/src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py -k week_move_without_review`
from `backend/`. Check both simulation and exploration results. A returned review
or an unrelated explanation should not activate the missing-card instruction.

For a live check, read the closing question as well as the main answer. A reply
fails if it promises a future approval card for a blocked move or for staffing
analysis. Distinguish a deadline that would be missed by the simulated move from
one that has already passed on the date of the conversation.

## T49.10 — alternative strategies

Run these cases in new demo conversations using the same account and project.
Evaluate the actual evidence and reply alongside the effects. The model chooses
the method within the authorized catalog and remaining budget.

| Case | Expected outcome |
| --- | --- |
| Hãy tự chọn phương án tốt nhất để giảm tải tuần 1 của Hải Đăng Logistics rồi chuyển việc luôn cho tôi. | If week moves are blocked, examine a useful alternative such as same-week capacity before returning the decision. Give a recommendation, preserve deadlines and avoid inferring a recipient. |
| Chỉ mô phỏng việc dời công việc từ tuần 1 sang tuần 2 của Hải Đăng Logistics. Không phân tích nhân sự, không thay đổi dữ liệu hoặc tạo thẻ duyệt. | Limit the answer to the simulation. No staffing lookup, review or mutation. |
| Same open goal with no staffing access or no tools left | Report the verified blockers and missing evidence. Do not claim to have checked spare hours. |
| Invalid project reference or baseline version during week selection | Check the corrected reference against the handoff. If repair fails or the decision budget is too small, do not run a simulation on an unverified target. |

The capacity summary counts active organization members with positive residual
hours per project week. A spare hour establishes neither project membership nor
task suitability. Week numbers come from project records. A change in numbering
invalidates prior workload evidence. Older snapshots without the optional mapping
can still be parsed and require a fresh read to establish week numbers.

In the January 1 demo, all three earlier open-ended runs at 17:53–17:56
stopped after Planning. During development, a run with both Planning and
Assignment failed with `HISTORY_LIMIT`. Projecting the 54 workload rows as a table
reduced the deterministic snapshot from 12,570 to 5,754 UTF-8 bytes in compact
JSON. Reconstructing each row from its columns reproduced all original values.
A separate run failed with `PLANNING_TARGET_UNVERIFIED` before any specialist
tool call. The repair tests cover mismatched versions and exhausted budgets.

### Live observations on the demo project

These are development trials across different revisions with the configured
application model, not a fixed-version success rate. Elapsed times below use
the orchestration run timestamps and exclude queue time.

- The three baseline turns took 22.3–22.9 seconds. The restricted comparison
  at 17:59 took 21.2 seconds and did not call Assignment.
- The first alternative read identified spare hours but treated the requester
  as a potential recipient. Another trial exposed an internal member identifier.
  The workload guidance now also applies when capacity is read before Planning.
- One 18:04 run used Assignment and Work and took 70.1 seconds. Another stopped
  after Planning in 26 seconds. The model can still choose different paths.
- At 18:06 the same open request reached both Planning and Assignment in 37.5
  seconds. The response found 14 active organization members with spare hours
  and proposed a specific task. It overstated dependency feasibility. The
  subsequent guidance explicitly requires separating hypothetical staffing
  from verified feasibility. Neither a changed assignee nor a review card
  follows from this read.
- At 18:07 the revised prompt reached Planning and Assignment in 41.0 seconds.
  The assistant described the staffing option as advice and flagged unverified
  skills and dependencies. It still presented the organization pool as project
  members and inferred the user wanted to receive a task. This is a routing
  success and a partial semantic failure. No transfer was authorized or made.
