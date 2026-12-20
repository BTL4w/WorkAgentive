"""Work 1.3 reads are scoped, bounded and verifiable."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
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
            description=None,
            assignee_membership_id=None,
            status=TaskStatus.TO_DO,
        )
        self.tasks = AsyncMock()
        self.tasks.get_task.return_value = self.task
        self.projects = AsyncMock()
        self.planning = AsyncMock()
        self.blockers = AsyncMock()
        resolver = AsyncMock()
        resolver.resolve.return_value = self.actor
        self.history = AsyncMock()
        transactions = MagicMock()
        transactions.return_value.__aenter__.return_value.repository = self.history
        self.executor = WorkToolExecutor(
            evidence_transactions=transactions,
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
@pytest.mark.parametrize("assigned", [True, False])
async def test_assignment_flag_does_not_disclose_identity(assigned: bool) -> None:
    f = Fixture()
    member = uuid4()
    f.task.assignee_membership_id = member if assigned else None
    f.tasks.list_tasks.return_value = SimpleNamespace(items=[f.task], total=1)
    result = await f.call("read_project_tasks", project_id=str(f.project))
    rows = result.typed_output["evidence"]
    assert isinstance(rows, list) and isinstance(rows[0], dict)
    fields = rows[0]["fields"]
    assert isinstance(fields, dict) and fields["is_assigned"] is assigned
    assert str(member) not in str(result.typed_output)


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


def _stored(f: Fixture, result: ToolExecutionResult) -> SimpleNamespace:
    return SimpleNamespace(
        organization_id=f.actor.organization_id,
        typed_output=result.typed_output,
        context_references=[ref.model_dump(mode="json") for ref in result.evidence],
    )


@pytest.mark.asyncio
async def test_recall_pages_omissions_first_and_rechecks_fields() -> None:
    f = Fixture()
    tasks = [SimpleNamespace(**{**vars(f.task), "id": uuid4(), "title": str(i)}) for i in range(7)]
    other = SimpleNamespace(**{**vars(f.task), "id": uuid4(), "project_id": uuid4()})
    f.tasks.list_tasks.return_value = SimpleNamespace(items=[*tasks, other], total=8)
    snapshot = await f.call("read_project_tasks", project_id=str(f.project))
    kept = frozenset(f"TASK:{t.id}:1" for t in tasks[:6])
    f.history.recent_work_reads.return_value = [(_stored(f, snapshot), kept)] * 2

    def by_id(**kw: object) -> SimpleNamespace:
        return next(t for t in tasks if t.id == kw["task_id"])

    f.tasks.get_task.side_effect = by_id
    args: dict[str, JsonValue] = dict(
        scope_type="PROJECT", scope_id=str(f.project), resource_type="TASK"
    )
    first = await f.call("recall_evidence", **args)
    assert first.typed_output["next_page"] == 2
    assert first.evidence == (snapshot.evidence[6], *snapshot.evidence[:4])
    tasks[4].version += 1
    tasks[5].title = "changed without version bump"
    second = await f.call("recall_evidence", **args, page=2)
    assert not second.evidence and second.typed_output["resolution"] == "NOT_FOUND"
    assert f.tasks.list_tasks.await_count == 1
    before = f.history.recent_work_reads.await_count
    assert (
        await f.call("recall_evidence", **args, membership_id=str(uuid4()))
    ).status == "REJECTED"
    assert f.history.recent_work_reads.await_count == before


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["DEPENDENCY", "BLOCKER"])
async def test_recall_keeps_authorized_bundles_only(kind: str) -> None:
    f = Fixture()
    other = SimpleNamespace(**{**vars(f.task), "id": uuid4()})
    edge = SimpleNamespace(
        id=uuid4(), version=1, predecessor_task_id=other.id, successor_task_id=f.task.id
    )

    def endpoint(**kw: object) -> SimpleNamespace:
        return f.task if kw["task_id"] == f.task.id else other

    f.tasks.get_task.side_effect = endpoint
    f.planning.dependency_graph.return_value = ((edge,), False, False)
    f.planning.get_dependency.return_value = edge
    graph = await f.call("read_dependency_graph", task_id=str(f.task.id), direction="BOTH")
    blocker = SimpleNamespace(
        id=uuid4(),
        task_id=f.task.id,
        text="Bank",
        status="OPEN",
        version=1,
        severity="HIGH",
        archived=False,
    )
    f.blockers.investigate.return_value = ((blocker, ()),)
    blocked = await f.call("read_blockers", task_id=str(f.task.id))
    f.history.recent_work_reads.return_value = [
        (_stored(f, r), frozenset[str]()) for r in (blocked, graph)
    ]
    args: dict[str, JsonValue] = dict(
        scope_type="TASK", scope_id=str(f.task.id), resource_type=kind
    )
    result = await f.call("recall_evidence", **args)
    assert result.evidence[0].resource_type == kind
    assert len(result.evidence) == (3 if kind == "DEPENDENCY" else 2)
    assert f.task.id in {ref.resource_id for ref in result.evidence}
    f.task.version += 1
    assert not (await f.call("recall_evidence", **args)).evidence
    f.task.version -= 1
    f.history.recent_work_reads.return_value[-1][0].organization_id = uuid4()
    assert not (await f.call("recall_evidence", **args)).evidence


@pytest.mark.asyncio
async def test_project_links_include_disconnected_edges_and_recheck_endpoints() -> None:
    from datetime import UTC, datetime

    from app.modules.work.planning.domain.dependencies import TaskDependency

    f = Fixture()
    now = datetime.now(UTC)
    edges = tuple(
        TaskDependency(uuid4(), f.actor.organization_id, uuid4(), uuid4(), 1, now, now)
        for _ in range(2)
    )
    f.planning.list_dependencies.return_value = SimpleNamespace(items=edges, total=13)

    def endpoint(**kw: object) -> SimpleNamespace:
        return SimpleNamespace(**{**vars(f.task), "id": kw["task_id"]})

    f.tasks.get_task.side_effect = endpoint
    result = await f.call("read_project_dependencies", project_id=str(f.project))
    assert result.typed_output["next_page"] == 2
    assert {r.resource_id for r in result.evidence if r.resource_type == "DEPENDENCY"} == {
        e.id for e in edges
    }
    assert f.tasks.get_task.await_count == 4
    f.task.project_id = uuid4()
    denied = await f.call("read_project_dependencies", project_id=str(f.project))
    assert denied.typed_output["resolution"] == "NOT_FOUND" and not denied.evidence


@pytest.mark.asyncio
async def test_project_blocker_page_respects_actor_scope_and_empty_results() -> None:
    from app.modules.work.domain.projects import ProjectNotFoundError

    f = Fixture()
    f.blockers.investigate.return_value = ()
    result = await f.call("read_project_blockers", project_id=str(f.project))
    assert result.typed_output["resolution"] == "UNIQUE" and not result.evidence
    f.blockers.investigate.assert_awaited_once_with(
        f.actor, project_id=f.project, status="ALL", page=1
    )
    f.projects.get_project.side_effect = ProjectNotFoundError
    denied = await f.call("read_project_blockers", project_id=str(f.project))
    assert denied.typed_output["resolution"] == "NOT_FOUND" and not denied.evidence
    assert f.blockers.investigate.await_count == 1
    invalid = await f.call(
        "read_project_blockers", project_id=str(f.project), organization_id=str(uuid4())
    )
    assert invalid.status == "REJECTED"


@pytest.mark.asyncio
@pytest.mark.parametrize("length", [300, 301])
async def test_description_is_complete_or_explicitly_omitted(length: int) -> None:
    f = Fixture()
    f.task.description = "đ" * length
    f.tasks.list_tasks.return_value = SimpleNamespace(items=[f.task], total=1)
    result = await f.call("read_project_tasks", project_id=str(f.project))
    rows = result.typed_output["evidence"]
    assert isinstance(rows, list) and isinstance(rows[0], dict)
    fields = rows[0]["fields"]
    assert isinstance(fields, dict)
    if length == 300:
        assert fields["description"] == f.task.description
    else:
        assert fields["description_omitted"] is True and "description" not in fields
