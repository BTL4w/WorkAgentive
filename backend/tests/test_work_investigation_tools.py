"""Work 1.3 reads are scoped, bounded and verifiable."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.assistant.adapters.agent_runtime import build_agent_registry
from app.modules.assistant.adapters.work_tools import WorkToolExecutor
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.work.domain.tasks import TaskStatus
from work_management_ai.runtime.contracts import (
    ActorReference,
    JsonValue,
    ToolExecutionRequest,
    ToolExecutionResult,
)


class Fixture:
    def __init__(self) -> None:
        self.actor = AuthenticatedActor(
            user_id=uuid4(),
            email="a@example.test",
            display_name="a",
            organization_name="Tenant",
            role=MembershipRole.MANAGER,
            organization_id=uuid4(),
            membership_id=uuid4(),
        )
        self.project = uuid4()
        self.task = SimpleNamespace(
            id=uuid4(),
            project_id=self.project,
            title="Kiện 500",
            version=1,
            due_date=None,
            status=TaskStatus.TO_DO,
        )
        self.tasks = AsyncMock()
        self.tasks.get_task.return_value = self.task
        self.projects = AsyncMock()
        self.planning = AsyncMock()
        self.blockers = AsyncMock()
        resolver = AsyncMock()
        resolver.resolve.return_value = self.actor
        self.executor = WorkToolExecutor(
            actor_resolver=resolver,
            tool_registry=build_agent_registry()[1],
            blocker_service=self.blockers,
            task_service=self.tasks,
            project_service=self.projects,
            planning_service=self.planning,
        )

    async def call(self, name: str, **args: JsonValue) -> ToolExecutionResult:
        return await self.executor.execute(
            ToolExecutionRequest(
                agent_run_id=uuid4(),
                tool_id="work." + name,
                tool_version="1.0.0",
                call_id="read",
                actor=ActorReference(
                    membership_id=self.actor.membership_id,
                    organization_id=self.actor.organization_id,
                ),
                typed_input=args,
                idempotency_key="read",
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("total", [0, 1, 2, 11])
async def test_search_scopes_before_pagination(total: int) -> None:
    f = Fixture()
    f.tasks.list_tasks.return_value = SimpleNamespace(items=[f.task] if total else [], total=total)
    result = await f.call(
        "search_tasks", project_id=str(f.project), title="Kiện 500", assigned_to_me=True
    )
    assert result.status == "SUCCEEDED"
    args = f.tasks.list_tasks.call_args.kwargs
    assert args["project_id"] == f.project and args["title"] == "Kiện 500"
    assert args["assignee_membership_id"] == f.actor.membership_id
    assert result.typed_output["resolution"] == (
        "NOT_FOUND" if not total else "UNIQUE" if total == 1 else "AMBIGUOUS"
    )
    assert result.typed_output["next_page"] == (2 if total > 10 else None)
    if total:
        assert await f.executor.verify_reference(f.actor, result.evidence[0])
    assert (
        await f.call("search_tasks", project_id=str(f.project), title="  ")
    ).status == "REJECTED"


@pytest.mark.asyncio
async def test_graph_page_and_changed_edge() -> None:
    f = Fixture()
    edge = SimpleNamespace(
        id=uuid4(), version=1, predecessor_task_id=uuid4(), successor_task_id=f.task.id
    )
    f.planning.dependency_graph.return_value = ((edge,), True, False)
    f.planning.get_dependency.return_value = edge

    def endpoint(**kw: object) -> SimpleNamespace:
        return SimpleNamespace(**{**vars(f.task), "id": kw["task_id"]})

    f.tasks.get_task.side_effect = endpoint
    result = await f.call("read_dependency_graph", task_id=str(f.task.id), direction="UPSTREAM")
    assert result.typed_output["next_page"] == 2
    ref = next(r for r in result.evidence if r.resource_type == "DEPENDENCY")
    assert await f.executor.verify_reference(f.actor, ref)
    edge.version = 2
    assert not await f.executor.verify_reference(f.actor, ref)
    assert (
        await f.call("read_dependency_graph", task_id=str(f.task.id), direction="BOTH", limit=6)
    ).status == "REJECTED"


@pytest.mark.asyncio
async def test_blocker_history_and_reopen() -> None:
    f = Fixture()
    b = SimpleNamespace(
        id=uuid4(),
        task_id=f.task.id,
        text="QR",
        status="RESOLVED",
        version=2,
        severity="HIGH",
        archived=False,
    )
    f.blockers.investigate.return_value = ((b, ()),)
    result = await f.call("read_blockers", task_id=str(f.task.id), status="RESOLVED")
    assert result.status == "SUCCEEDED"
    assert "MISSING" in str(result.typed_output)
    assert await f.executor.verify_reference(f.actor, result.evidence[0])
    b.version = 3
    b.status = "OPEN"
    assert not await f.executor.verify_reference(f.actor, result.evidence[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("page,records,expected", [(1, 4, 2), (2, 0, None), (1000, 4, None)])
async def test_blocker_page_preserves_limit_and_current_status(
    page: int, records: int, expected: int | None
) -> None:
    f = Fixture()
    rows = tuple(
        (
            SimpleNamespace(
                id=uuid4(),
                task_id=f.task.id,
                text="QR",
                status="OPEN",
                version=1,
                severity="MEDIUM",
                archived=False,
            ),
            (),
        )
        for _ in range(records)
    )
    f.blockers.investigate.return_value = rows
    result = await f.call("read_blockers", task_id=str(f.task.id), page=page, status="OPEN")
    f.blockers.investigate.assert_awaited_once_with(
        f.actor, task_id=f.task.id, page=page, status="OPEN"
    )
    assert len(result.evidence) == min(3, records)
    assert result.typed_output["next_page"] == expected
    assert result.typed_output.get("page_limited", False) == (page == 1000)


@pytest.mark.asyncio
async def test_revoked_resources_do_not_reveal_counts_or_versions() -> None:
    from app.modules.progress.domain.blockers import BlockerError
    from app.modules.work.domain.projects import ProjectNotFoundError
    from app.modules.work.domain.tasks import TaskNotFoundError

    f = Fixture()
    f.projects.get_project.side_effect = ProjectNotFoundError()
    f.tasks.get_task.side_effect = TaskNotFoundError()
    f.blockers.investigate.side_effect = BlockerError("RESOURCE_NOT_FOUND", 404)
    for result in (
        await f.call("search_tasks", project_id=str(f.project), title="Kiện"),
        await f.call("read_dependency_graph", task_id=str(f.task.id), direction="DOWNSTREAM"),
        await f.call("read_blockers", task_id=str(f.task.id)),
    ):
        assert result.typed_output["resolution"] == "NOT_FOUND"
        assert not result.evidence and not result.typed_output["evidence"]
        assert not result.typed_output.get("next_page")
    f.tasks.list_tasks.assert_not_called()
    f.planning.dependency_graph.assert_not_called()
