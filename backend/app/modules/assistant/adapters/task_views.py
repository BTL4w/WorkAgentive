"""Bind one published answer to one live Work retrieval, then reauthorize in bulk."""

import logging
from collections import Counter, defaultdict
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.assistant.adapters.database_models import (
    AgentRunModel,
    AssistantConversationModel,
    AssistantTurnModel,
    OrchestrationRunModel,
)
from app.modules.assistant.adapters.work_tools import verified_tasks
from app.modules.assistant.application.ports import AssistantConversationSnapshot
from app.modules.assistant.domain.models import MessageRole
from app.modules.assistant.domain.task_view import TaskRow, TaskView
from app.modules.feedback.adapters.payload_repository import live_payload
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.work.adapters.actor_scope import activate_actor
from app.modules.work.application.task_service import TaskService
from work_management_ai.agents.work_intelligence.contracts import WorkReadCoverage
from work_management_ai.runtime.contracts import (
    AgentId,
    ContextReference,
    WorkEvidenceResponseBlock,
)
from work_management_ai.schemas.task_layout import TaskLayout

_log = logging.getLogger(__name__)
_references = TypeAdapter(list[ContextReference])
_coverage = TypeAdapter(list[WorkReadCoverage])


def match_citations(
    actor: AuthenticatedActor, block: WorkEvidenceResponseBlock, evidence: object
) -> tuple[ContextReference, ...]:
    citations = block.evidence
    if not isinstance(evidence, list) or not 1 <= len(citations) <= 16:
        return ()
    if len({c.resource_id for c in citations}) != len(citations):
        return ()
    try:
        refs = _references.validate_python(evidence)
    except ValidationError:
        return ()
    index = {str(ref.reference_id): ref for ref in refs}
    if len(index) != len(refs):
        return ()
    result: list[ContextReference] = []
    for citation in citations:
        ref = index.get(citation.evidence_id)
        if (
            not ref
            or ref.organization_id != actor.organization_id
            or ref.resource_type != "TASK"
            or citation.resource_type != "TASK"
            or citation.version is None
            or ref.version != citation.version
            or ref.resource_id != citation.resource_id
        ):
            return ()
        result.append(ref)
    return tuple(result)


async def task_views(
    sessions: async_sessionmaker[AsyncSession],
    tasks: TaskService,
    actor: AuthenticatedActor,
    snapshot: AssistantConversationSnapshot,
) -> dict[UUID, TaskView]:
    org, member = actor.organization_id, actor.membership_id
    conversation = snapshot.conversation
    if conversation.organization_id != org or conversation.owner_membership_id != member:
        return {}
    published: dict[tuple[UUID, str], set[UUID]] = defaultdict(set)
    for event in snapshot.events:
        message_id = event.public_payload.get("message_id")
        if (
            event.event_type == "assistant.turn.response.v1"
            and event.organization_id == org
            and event.conversation_id == conversation.id
            and event.turn_id
            and event.orchestration_run_id
            and isinstance(message_id, str)
        ):
            published[event.turn_id, message_id].add(event.orchestration_run_id)
    candidates: dict[UUID, tuple[UUID, UUID, WorkEvidenceResponseBlock]] = {}
    for message in snapshot.messages:
        if (
            not message.turn_id
            or message.role is not MessageRole.ASSISTANT
            or message.organization_id != org
            or message.conversation_id != conversation.id
        ):
            continue
        runs = published.get((message.turn_id, str(message.id)))
        if not runs or len(runs) != 1:
            continue
        (run_id,) = runs
        blocks = [b for b in message.content_blocks if b.get("kind") == "work_evidence"]
        if len(blocks) != 1:
            continue
        try:
            block = WorkEvidenceResponseBlock.model_validate(blocks[0])
        except ValidationError:
            continue
        candidates[run_id] = (message.id, message.turn_id, block)
    if not candidates:
        return {}

    a, r, t, c = (
        AgentRunModel,
        OrchestrationRunModel,
        AssistantTurnModel,
        AssistantConversationModel,
    )
    async with sessions() as db:
        await activate_actor(db, actor)
        sources = (
            await db.execute(
                select(
                    r.id,
                    t.id,
                    a.version_metadata["task_layout"],
                    a.typed_output["evidence"],
                    a.typed_output["typed_output"]["read_coverage"],
                    r.project_id,
                )
                .select_from(a)
                .join(r, r.id == a.orchestration_run_id)
                .join(t, t.id == r.turn_id)
                .join(c, c.id == t.conversation_id)
                .where(
                    r.id.in_(tuple(candidates)),
                    c.id == conversation.id,
                    c.status == "ACTIVE",
                    c.organization_id == org,
                    c.owner_membership_id == member,
                    active_actor_scope(actor),
                    t.organization_id == org,
                    r.organization_id == org,
                    a.organization_id == org,
                    t.actor_membership_id == member,
                    r.actor_membership_id == member,
                    t.status == "COMPLETED",
                    r.status == "COMPLETED",
                    a.status == "COMPLETED",
                    a.agent_id == AgentId.WORK_INTELLIGENCE.value,
                    live_payload(a, "agent_runs"),
                    live_payload(r, "orchestration_runs"),
                    live_payload(t, "assistant_turns"),
                )
            )
        ).all()
    counts = Counter(row[0] for row in sources)
    pending: dict[UUID, tuple[TaskLayout, tuple[ContextReference, ...], UUID | None, bool]] = {}
    for run_id in candidates:
        if counts[run_id] != 1:
            _log.debug("task_view fallback=source_count count=%d", counts[run_id])
    for run_id, turn_id, raw, evidence, coverage, project in sources:
        message_id, expected_turn, block = candidates[run_id]
        layout = TaskLayout.read(raw)
        if turn_id != expected_turn or counts[run_id] != 1:
            continue
        if not layout:
            _log.debug("task_view fallback=no_layout")
            continue
        try:
            pages = _coverage.validate_python(coverage)
            projects = {
                UUID(str(page.filters["project_id"]))
                for page in pages
                if page.filters.get("project_id") is not None
            }
        except ValueError:
            _log.debug("task_view fallback=invalid_coverage")
            continue
        if project is not None:
            projects.add(project)
        if (
            len(projects) > 1
            or not pages
            or not all(
                page.resolution == "UNIQUE"
                and page.tool
                in ("work.read_my_tasks", "work.read_project_tasks", "work.search_tasks")
                and (page.tool != "work.read_project_tasks" or page.filters.get("project_id"))
                for page in pages
            )
        ):
            _log.debug("task_view fallback=unsupported_scope")
            continue
        project = next(iter(projects), None)
        refs = match_citations(actor, block, evidence)
        if refs:
            limited = any(page.page_limited or page.next_page or page.omitted for page in pages)
            pending[message_id] = (layout, refs, project, limited)
        else:
            _log.debug("task_view fallback=unmatched_citation")
    if not pending:
        return {}
    current = await verified_tasks(
        tasks, actor, tuple(ref for _, refs, _, _ in pending.values() for ref in refs)
    )
    views: dict[UUID, TaskView] = {}
    for message_id, (layout, refs, project, limited) in pending.items():
        if all(
            ref in current and (project is None or current[ref].project_id == project)
            for ref in refs
        ):
            views[message_id] = TaskView(
                layout=layout,
                limited=limited,
                rows=tuple(
                    TaskRow(
                        evidence_id=str(ref.reference_id),
                        version=current[ref].version,
                        title=current[ref].title,
                        status=current[ref].status,
                        due_date=current[ref].due_date,
                    )
                    for ref in refs
                ),
            )
            _log.debug(
                "task_view version=%s blocks=%d rows=%d",
                layout.version,
                len(layout.blocks),
                len(refs),
            )
        else:
            _log.debug("task_view fallback=stale_or_inaccessible")
    return views
