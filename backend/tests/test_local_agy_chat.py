"""Offline checks for the explicit single-user Antigravity worker."""

from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from app.scripts import local_agy_chat as chat
from work_management_ai.agents.orchestrator.contracts import (
    ActiveConversationContext,
    OrchestratorInput,
    OrchestratorStatus,
)
from work_management_ai.runtime.contracts import ActorReference


def request(org: UUID, member: UUID) -> OrchestratorInput:
    return OrchestratorInput(
        conversation_id=uuid4(),
        turn_id=uuid4(),
        message="Hello",
        locale="en",
        actor=ActorReference(organization_id=org, membership_id=member),
        active_context=ActiveConversationContext(recent_messages=()),
    )


@pytest.mark.asyncio
async def test_cli_conversations_are_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    org, member, session = uuid4(), uuid4(), uuid4()
    worker = chat.LocalChat("/tmp", org, member)
    ask = AsyncMock(
        return_value=chat.Reply(status="SUCCESS", conversation_id=session, response="Hi")
    )
    monkeypatch.setattr(chat, "ask", ask)
    for foreign in (request(uuid4(), member), request(org, uuid4())):
        with pytest.raises(PermissionError):
            await worker.run_turn(foreign)
    ask.assert_not_awaited()
    first = request(org, member)
    assert (await worker.run_turn(first)).status == OrchestratorStatus.COMPLETED
    ask.assert_awaited_with("/tmp", "Hello", None)
    await worker.run_turn(first.model_copy(update={"turn_id": uuid4()}))
    ask.assert_awaited_with("/tmp", "Hello", session)
    await worker.run_turn(request(org, member))
    ask.assert_awaited_with("/tmp", "Hello", None)


@pytest.mark.asyncio
async def test_cli_error_is_terminal_and_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    org, member = uuid4(), uuid4()
    ask = AsyncMock(side_effect=TimeoutError("private CLI details"))
    monkeypatch.setattr(chat, "ask", ask)
    result = await chat.LocalChat("/tmp", org, member).run_turn(request(org, member))
    assert result.status == OrchestratorStatus.FAILED
    assert "private CLI details" not in result.model_dump_json()
    ask.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalid_reply_and_cli_permissions(monkeypatch: pytest.MonkeyPatch) -> None:
    process = AsyncMock(returncode=0)
    process.communicate.return_value = (b'{"status":"ERROR","response":"partial"}', None)
    launch = AsyncMock(return_value=process)
    monkeypatch.setattr(chat.asyncio, "create_subprocess_exec", launch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-for-cli")
    with pytest.raises(ValueError):
        await chat.ask("/tmp", "test", None)
    assert launch.await_args is not None
    args, kwargs = launch.await_args.args, launch.await_args.kwargs
    assert args[:3] == ("agy", "--model", "gemini-helium-low")
    assert "--disable-slash-commands" in args
    assert "command(*)" in args[args.index("--settings") + 1]
    assert "OPENROUTER_API_KEY" not in kwargs["env"]
