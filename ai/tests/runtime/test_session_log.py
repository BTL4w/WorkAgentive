"""Journal envelopes cannot smuggle raw context or incomplete invocation state."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from work_management_ai.evaluation.tool_loop_harness import FIXTURE_TIME, InMemorySessionLog
from work_management_ai.runtime.session_log import (
    EventDraft,
    InvalidJournal,
    SegmentJournal,
    SessionRecord,
)
from work_management_ai.runtime.tool_loop_contracts import RunScope


def test_tool_requested_requires_recoverable_invocation() -> None:
    with pytest.raises(ValidationError):
        EventDraft(event_id=uuid4(), kind="tool.requested")


@pytest.mark.parametrize("field", ["thought", "raw_prompt", "metadata", "approved"])
def test_event_header_has_no_arbitrary_authority_or_context_fields(field: str) -> None:
    with pytest.raises(ValidationError):
        EventDraft.model_validate(
            {"event_id": uuid4(), "kind": "turn.started", field: {"secret": "not-stored"}}
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["gap", "duplicate", "scope"])
async def test_suffix_is_accepted_atomically_and_new_segment_replays_from_zero(
    fault: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope = RunScope(
        organization_id=uuid4(),
        membership_id=uuid4(),
        conversation_id=uuid4(),
        turn_id=uuid4(),
        orchestration_run_id=uuid4(),
    )
    store = InMemorySessionLog()
    records = tuple(
        SessionRecord(
            scope=scope,
            sequence=i,
            occurred_at=FIXTURE_TIME,
            event_id=uuid4(),
            kind="tool.observed",
        )
        for i in (1, 2, 3)
    )
    view = SegmentJournal(store, scope)
    store.records.append(records[0])
    assert await view.refresh() == records[:1]
    store.records.extend(records[1:])
    cursors: list[int] = []
    read = store.read

    async def read_suffix(scope: RunScope, *, after_sequence: int) -> tuple[SessionRecord, ...]:
        cursors.append(after_sequence)
        if len(cursors) == 1:
            if fault == "scope":
                other = scope.model_copy(update={"organization_id": uuid4()})
                return records[1], records[2].model_copy(update={"scope": other})
            return records[1], records[2].model_copy(
                update={"sequence": 4 if fault == "gap" else 2}
            )
        return await read(scope, after_sequence=after_sequence)

    monkeypatch.setattr(store, "read", read_suffix)
    with pytest.raises(InvalidJournal, match="HISTORY_INVALID"):
        await view.refresh()
    assert await view.refresh() == records
    assert await view.refresh() == records
    assert await SegmentJournal(store, scope).refresh() == records
    assert cursors == [1, 1, 3, 0]
