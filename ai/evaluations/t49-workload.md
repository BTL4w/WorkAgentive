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
