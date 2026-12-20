"""Exercise scoped reads against real application roles and row policies."""

import os
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.modules.progress.adapters.blocker_repository import SqlAlchemyBlockerTransactions
from app.modules.progress.application.blocker_service import BlockerService
from app.modules.work.adapters.task_repository import SqlAlchemyTaskTransactionFactory
from app.modules.work.application.task_service import TaskService
from app.modules.work.planning.adapters.manual_repository import (
    SqlAlchemyManualPlanningTransactionFactory,
)
from app.modules.work.planning.application.manual_service import ManualPlanningService
from tests.test_blocker_api_integration import apply, blocker_app
from tests.test_daily_update_api_integration import seed_task
from tests.test_evidence_api_integration import Harness, harness

__all__ = ["harness"]
pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


async def test_scoped_investigation(harness: Harness) -> None:
    h = harness
    sessions = async_sessionmaker(
        bind=h.connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )
    tasks = TaskService(SqlAlchemyTaskTransactionFactory(sessions))
    planning = ManualPlanningService(SqlAlchemyManualPlanningTransactionFactory(sessions))
    blockers = BlockerService(SqlAlchemyBlockerTransactions(sessions))
    root = UUID(await seed_task(h))
    await seed_task(h)
    project = (await tasks.get_task(actor=h.actor, task_id=root)).project_id
    a, b, c, d, hidden = [uuid4() for _ in range(5)]
    for node in (a, b, c, d, hidden):
        await h.sql(
            """INSERT INTO tasks
        (id,organization_id,project_id,title,assignee_membership_id,status,
        required_skill_labels,created_by_membership_id,updated_by_membership_id)
        VALUES (:id,:org,:p,:title,:owner,'TO_DO','[]',:m,:m)""",
            {
                "id": node,
                "org": h.actor.organization_id,
                "p": project,
                "title": "Prepare" if node in (a, hidden) else "Kiện 100%",
                "owner": h.peer.membership_id if node == hidden else h.actor.membership_id,
                "m": h.peer.membership_id,
            },
        )
    for src, dst in ((a, root), (b, root), (c, a), (c, b), (d, c), (hidden, root)):
        await h.sql(
            """INSERT INTO task_dependencies
        (id,organization_id,predecessor_task_id,successor_task_id,
        created_by_membership_id,updated_by_membership_id)
        VALUES (:id,:org,:src,:dst,:m,:m)""",
            {
                "id": uuid4(),
                "org": h.actor.organization_id,
                "src": src,
                "dst": dst,
                "m": h.peer.membership_id,
            },
        )

    async def count(title: str) -> int:
        return (
            await tasks.list_tasks(
                actor=h.actor,
                project_id=project,
                title=title,
                assignee_membership_id=None,
                status=None,
                page=1,
                page_size=1,
            )
        ).total

    assert await count("prepare") == 2
    assert await count("%") == 3
    await h.sql("UPDATE tasks SET title='Renamed',version=version+1 WHERE id=:id", {"id": a})
    assert await count("prepare") == 1
    edges, more, limited = await planning.dependency_graph(
        actor=h.actor,
        project_id=project,
        task_id=root,
        direction="UPSTREAM",
        max_depth=2,
        page=1,
        limit=5,
    )
    assert len(edges) == 4 and limited and not more
    pairs: set[tuple[UUID, UUID]] = set()
    for page in (1, 2, 3):
        edges, more, limited = await planning.dependency_graph(
            actor=h.actor,
            project_id=project,
            task_id=root,
            direction="BOTH",
            max_depth=6,
            page=page,
            limit=2,
        )
        assert more == (page < 3) and not limited
        pairs.update((e.predecessor_task_id, e.successor_task_id) for e in edges)
    assert pairs == {(a, root), (b, root), (c, a), (c, b), (d, c)}
    visible = await planning.list_dependencies(
        actor=h.actor, project_id=project, task_id=None, page=1, page_size=10
    )
    assert visible.total == len(pairs)
    assert (
        await planning.list_dependencies(
            actor=h.peer, project_id=project, task_id=None, page=1, page_size=10
        )
    ).total == len(pairs) + 1
    async with AsyncClient(
        transport=ASGITransport(app=blocker_app(h)), base_url="http://test"
    ) as client:
        current = None
        for action in ("CREATE", "RESOLVE", "REOPEN"):
            response = await apply(client, str(root), action, current)
            assert response.status_code == 200
            current = response.json()
    assert not await blockers.investigate(h.actor, task_id=root, status="RESOLVED")
    ((item, history),) = await blockers.investigate(h.actor, task_id=root, status="OPEN")
    assert [event.action for event in history] == ["REOPEN", "RESOLVE", "CREATE"]
    assert await blockers.investigate(h.actor, project_id=project) == ((item, history),)
    assert not await blockers.investigate(h.foreign, project_id=project)
    assert await blockers.investigate(h.actor, blocker_id=item.id) == ((item, history),)
    assert not await blockers.investigate(h.foreign, blocker_id=item.id)
    await h.sql(
        "UPDATE tasks SET assignee_membership_id=:m WHERE id=:id",
        {"m": h.peer.membership_id, "id": root},
    )
    assert not await blockers.investigate(h.actor, blocker_id=item.id)
    assert not await blockers.investigate(h.actor, project_id=project)
