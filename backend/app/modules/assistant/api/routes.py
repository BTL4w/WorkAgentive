"""Assistant conversation REST API and persisted SSE endpoints — Task 6.

Routes:
  POST   /api/v1/ai/conversations
  GET    /api/v1/ai/conversations
  GET    /api/v1/ai/conversations/{conversation_id}
  POST   /api/v1/ai/conversations/{conversation_id}/messages
  GET    /api/v1/ai/conversations/{conversation_id}/events   (SSE)

Security:
  - All endpoints require authenticated session.
  - Owner-only: non-disclosing 404 for foreign resources.
  - No Agent/Tool ID, role flag or approval flag in the public API.

Idempotency:
  - POST /conversations: requires Idempotency-Key (16..128 chars).
  - POST /conversations/{id}/messages: requires Idempotency-Key.
  - If-Match: FORBIDDEN for plain messages, optional for PLANNING_INPUT,
    REQUIRED for PLANNING_REVISE.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable
from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.api.errors import ADMISSION_ERROR_RESPONSES, ApplicationError, ErrorResponse
from app.core.database import create_session_factory
from app.modules.assistant.adapters.task_views import task_views
from app.modules.assistant.adapters.week_moves import TaskReviewService
from app.modules.assistant.adapters.workload_reviews import SelectionConflict, WorkloadReviews
from app.modules.assistant.api.dependencies import (
    AssistantEventServiceDependency,
    AssistantServiceDependency,
)
from app.modules.assistant.api.schemas import (
    AssistantResponseRef,
    AssistantTurnAcceptedResponse,
    ContextUsageResponse,
    ConversationListResponse,
    ConversationResponse,
    ConversationSnapshotResponse,
    CreateConversationRequest,
    MessageResponse,
    PostAssistantMessageRequest,
    UpdateConversationRequest,
)
from app.modules.assistant.application.service import (
    AssistantServiceError,
    IdempotencyConflictError,
    ResourceNotFoundError,
)
from app.modules.assistant.domain.schedule_preview import SchedulePreview
from app.modules.assistant.domain.week_moves import (
    ReassignmentCard,
    SplitCard,
    TeamCard,
    WeekMoveCard,
    WeekMoveDecision,
)
from app.modules.assistant.domain.workload_view import (
    DeadlineView,
    SelectWorkloadOption,
    WorkloadReview,
    WorkloadView,
)
from app.modules.identity.api.dependencies import ActorDependency
from app.modules.work.domain.tasks import TaskError
from work_management_ai.agents.assignment.reassignment import CurrentWorkload
from work_management_ai.agents.planning.decomposition import SplitOption

router = APIRouter(tags=["AI assistant"])

IdempotencyKeyHeader = Annotated[
    str, Header(alias="Idempotency-Key", min_length=16, max_length=128)
]
IfMatchHeader = Annotated[str | None, Header(alias="If-Match")]

_VERSION_ETAG = re.compile(r'^"([1-9][0-9]*)"$')

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 409, 412, 422, 428)
}


def _expected_version_optional(value: str | None) -> int | None:
    """Parse optional If-Match header → version integer or None."""
    if value is None:
        return None
    match = _VERSION_ETAG.fullmatch(value)
    if match is None:
        raise ApplicationError(
            status_code=400,
            code="INVALID_REQUEST",
            message_key="common.error.invalidRequest",
        )
    return int(match.group(1))


def _raise_assistant_error(error: Exception) -> NoReturn:
    if isinstance(error, ResourceNotFoundError):
        raise ApplicationError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message_key="common.error.notFound",
        ) from error
    if isinstance(error, IdempotencyConflictError):
        raise ApplicationError(
            status_code=409,
            code="IDEMPOTENCY_KEY_REUSED",
            message_key="common.error.idempotencyKeyReused",
        ) from error
    if isinstance(error, AssistantServiceError):
        code = error.code
        if code in {"INVALID_REQUEST", "CONVERSATION_BUSY"}:
            raise ApplicationError(
                status_code=409 if code == "CONVERSATION_BUSY" else 400,
                code=code,
                message_key="common.error.invalidRequest",
            ) from error
        if code == "IF_MATCH_FORBIDDEN":
            raise ApplicationError(
                status_code=400,
                code="IF_MATCH_FORBIDDEN",
                message_key="common.error.invalidRequest",
            ) from error
        if code == "IF_MATCH_REQUIRED":
            raise ApplicationError(
                status_code=428,
                code="PRECONDITION_REQUIRED",
                message_key="common.error.preconditionRequired",
            ) from error
        if code == "RESOURCE_VERSION_MISMATCH":
            raise ApplicationError(
                status_code=412,
                code="RESOURCE_VERSION_MISMATCH",
                message_key="common.error.resourceVersionMismatch",
            ) from error
        if code in {"PROPOSAL_ID_REQUIRED", "RECOMMENDATION_ID_REQUIRED"}:
            raise ApplicationError(
                status_code=400,
                code=code,
                message_key="common.error.invalidRequest",
            ) from error
        raise ApplicationError(
            status_code=503,
            code="ASSISTANT_UNAVAILABLE",
            message_key="ai.error.assistantUnavailable",
        ) from error
    raise error


# ---------------------------------------------------------------------------
# POST /ai/conversations
# ---------------------------------------------------------------------------


@router.post(
    "/ai/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_ERROR_RESPONSES,
)
async def create_conversation(
    payload: CreateConversationRequest,
    request: Request,
    response: Response,
    actor: ActorDependency,
    service: AssistantServiceDependency,
    idempotency_key: IdempotencyKeyHeader,
) -> ConversationResponse:
    try:
        result = await service.create_conversation(
            actor=actor,
            locale=payload.locale,
            title=payload.title,
            request_id=str(request.state.request_id),
            idempotency_key=idempotency_key,
        )
    except (AssistantServiceError, Exception) as error:
        _raise_assistant_error(error)
    response.headers["Location"] = f"/api/v1/ai/conversations/{result.conversation.id}"
    response.headers["ETag"] = f'"{result.conversation.version}"'
    if result.replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return ConversationResponse.from_domain(result.conversation)


# ---------------------------------------------------------------------------
# GET /ai/conversations
# ---------------------------------------------------------------------------


@router.get(
    "/ai/conversations",
    response_model=ConversationListResponse,
    responses=_ERROR_RESPONSES,
)
async def list_conversations(
    actor: ActorDependency,
    service: AssistantServiceDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ConversationListResponse:
    try:
        conversations = await service.list_conversations(actor=actor, limit=limit)
    except AssistantServiceError as error:
        _raise_assistant_error(error)
    return ConversationListResponse(
        items=[ConversationResponse.from_domain(c) for c in conversations]
    )


# ---------------------------------------------------------------------------
# GET /ai/conversations/{conversation_id}
# ---------------------------------------------------------------------------


@router.get(
    "/ai/conversations/{conversation_id}",
    response_model=ConversationSnapshotResponse,
    responses=_ERROR_RESPONSES,
)
async def get_conversation(
    conversation_id: UUID,
    actor: ActorDependency,
    service: AssistantServiceDependency,
    request: Request,
    response: Response,
    include_task_view: bool = False,
    include_response_refs: bool = False,
    include_week_moves: bool = False,
    include_reassignments: bool = False,
    include_context_usage: Annotated[
        bool,
        Query(description="Include the latest measured token counts for the Orchestrator."),
    ] = False,
) -> ConversationSnapshotResponse:
    try:
        snapshot = await service.get_conversation(
            actor=actor,
            conversation_id=conversation_id,
            include_context_usage=include_context_usage,
        )
    except AssistantServiceError as error:
        _raise_assistant_error(error)
    response.headers["ETag"] = f'"{snapshot.conversation.version}"'
    messages = [MessageResponse.from_domain(message) for message in snapshot.messages]
    if include_task_view:
        response.headers["Cache-Control"] = "private, no-store"
        if actor.organization_id in request.app.state.settings.generative_ui_work_organizations:
            views = await task_views(
                create_session_factory(request.app.state.database_engine),
                request.app.state.task_service,
                actor,
                snapshot,
            )
            for message in messages:
                message.task_view = views.get(message.id)
    for transfer, enabled in ((False, include_week_moves), (True, include_reassignments)):
        if not enabled:
            continue
        moves = TaskReviewService(
            create_session_factory(request.app.state.database_engine), transfer=transfer
        )
        cards, tables = await moves.cards(actor, conversation_id)
        selections = (
            await WorkloadReviews(create_session_factory(request.app.state.database_engine)).cards(
                actor, conversation_id
            )
            if transfer
            else {}
        )
        for original, message in reversed(list(zip(snapshot.messages, messages, strict=True))):
            if (
                original.turn_id
                and message.role == "ASSISTANT"
                and any(b.kind != "activity" for b in message.content_blocks)
            ):
                if transfer:
                    message.workload_review = selections.pop(original.turn_id, None)
                table, layout = tables.pop(original.turn_id, (None, None))
                if transfer:
                    message.workload_layout = layout
                else:
                    message.schedule_layout = layout
                if isinstance(table, CurrentWorkload):
                    message.current_workload = table
                elif isinstance(table, SchedulePreview):
                    message.schedule_preview = table
                elif isinstance(table, SplitOption):
                    message.split_preview = table
                elif isinstance(table, (WorkloadView, DeadlineView)):
                    message.workload_view = table
                elif table and table.options:
                    message.team_comparison = table
                card = cards.pop(original.turn_id, None)
                if not card:
                    continue
                if isinstance(card, (ReassignmentCard, TeamCard, SplitCard)):
                    message.reassignment = card
                else:
                    message.week_move = card
    refs: list[AssistantResponseRef] | None = None
    if include_response_refs:
        responses = {
            str(message.id): message.id
            for message in messages
            if message.role == "ASSISTANT"
            and any(block.kind != "activity" for block in message.content_blocks)
        }
        refs = []
        for event in snapshot.events:
            if (
                event.event_type != "assistant.turn.response.v1"
                or not event.turn_id
                or not event.orchestration_run_id
            ):
                continue
            message_id = event.public_payload.get("message_id")
            canonical_id = responses.pop(message_id, None) if isinstance(message_id, str) else None
            if canonical_id is not None:
                refs.append(
                    AssistantResponseRef(
                        turn_id=event.turn_id,
                        orchestration_run_id=event.orchestration_run_id,
                        message_id=canonical_id,
                    )
                )
    usage = snapshot.context_usage if include_context_usage else None
    context_usage = None
    if usage is not None:
        limits = request.app.state.settings.ai_model_context_windows
        context_usage = ContextUsageResponse(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            context_window_tokens=limits.get(usage.model_ref),
        )
    return ConversationSnapshotResponse(
        conversation=ConversationResponse.from_domain(snapshot.conversation),
        messages=messages,
        response_refs=refs,
        context_usage=context_usage,
    )


# ---------------------------------------------------------------------------
# POST /ai/conversations/{conversation_id}/messages
# ---------------------------------------------------------------------------


@router.post(
    "/ai/conversations/{conversation_id}/messages",
    response_model=AssistantTurnAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={**_ERROR_RESPONSES, **ADMISSION_ERROR_RESPONSES},
)
async def post_message(
    conversation_id: UUID,
    payload: PostAssistantMessageRequest,
    request: Request,
    response: Response,
    actor: ActorDependency,
    service: AssistantServiceDependency,
    idempotency_key: IdempotencyKeyHeader,
    if_match: IfMatchHeader = None,
) -> AssistantTurnAcceptedResponse:
    if_match_version = _expected_version_optional(if_match)
    card_dict = (
        payload.card_action.model_dump(mode="json", exclude_none=True)
        if payload.card_action
        else None
    )
    try:
        result = await service.post_message(
            actor=actor,
            conversation_id=conversation_id,
            message=payload.message,
            locale=payload.locale,
            card_action=card_dict,
            if_match_version=if_match_version,
            request_id=str(request.state.request_id),
            idempotency_key=idempotency_key,
        )
    except (AssistantServiceError, Exception) as error:
        _raise_assistant_error(error)
    if result.replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return AssistantTurnAcceptedResponse(
        conversation_id=conversation_id,
        message_id=result.message.id,
        turn_id=result.turn.id,
        orchestration_run_id=result.run.id,
        status="QUEUED",
    )


# ---------------------------------------------------------------------------
# GET /ai/conversations/{conversation_id}/events  (SSE)
# ---------------------------------------------------------------------------


@router.get(
    "/ai/conversations/{conversation_id}/events",
    responses={
        **_ERROR_RESPONSES,
        200: {"content": {"text/event-stream": {}}},
    },
)
async def stream_conversation_events(
    conversation_id: UUID,
    actor: ActorDependency,
    service: AssistantEventServiceDependency,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    after_sequence = 0
    if last_event_id is not None:
        try:
            after_sequence = int(last_event_id)
        except ValueError as error:
            raise ApplicationError(
                status_code=400,
                code="INVALID_LAST_EVENT_ID",
                message_key="ai.error.invalidLastEventId",
            ) from error
        if after_sequence < 0:
            raise ApplicationError(
                status_code=400,
                code="INVALID_LAST_EVENT_ID",
                message_key="ai.error.invalidLastEventId",
            )

    try:
        await service.authorize(actor=actor, conversation_id=conversation_id)
    except ResourceNotFoundError as error:
        _raise_assistant_error(error)

    return StreamingResponse(
        service.stream(
            actor=actor,
            conversation_id=conversation_id,
            after_sequence=after_sequence,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-store, no-transform", "X-Accel-Buffering": "no"},
    )


async def _manage_conversation(
    conversation_id: UUID,
    changes: dict[str, object],
    request: Request,
    response: Response,
    actor: ActorDependency,
    service: AssistantServiceDependency,
    idempotency_key: str,
    if_match: str | None,
) -> ConversationResponse:
    version = _expected_version_optional(if_match)
    try:
        if version is None:
            raise AssistantServiceError("IF_MATCH_REQUIRED")
        result = await service.manage_conversation(
            actor=actor,
            conversation_id=conversation_id,
            changes=changes,
            expected_version=version,
            request_id=str(request.state.request_id),
            idempotency_key=idempotency_key,
        )
    except Exception as error:
        _raise_assistant_error(error)
    response.headers["ETag"] = f'"{result.conversation.version}"'
    if result.replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return ConversationResponse.from_domain(result.conversation)


@router.patch(
    "/ai/conversations/{conversation_id}",
    response_model=ConversationResponse,
    responses=_ERROR_RESPONSES,
)
async def update_conversation(
    conversation_id: UUID,
    payload: UpdateConversationRequest,
    request: Request,
    response: Response,
    actor: ActorDependency,
    service: AssistantServiceDependency,
    idempotency_key: IdempotencyKeyHeader,
    if_match: IfMatchHeader = None,
) -> ConversationResponse:
    return await _manage_conversation(
        conversation_id,
        payload.model_dump(exclude_unset=True),
        request,
        response,
        actor,
        service,
        idempotency_key,
        if_match,
    )


@router.delete(
    "/ai/conversations/{conversation_id}",
    response_model=ConversationResponse,
    responses=_ERROR_RESPONSES,
)
async def delete_conversation(
    conversation_id: UUID,
    request: Request,
    response: Response,
    actor: ActorDependency,
    service: AssistantServiceDependency,
    idempotency_key: IdempotencyKeyHeader,
    if_match: IfMatchHeader = None,
) -> ConversationResponse:
    return await _manage_conversation(
        conversation_id,
        {"status": "ARCHIVED"},
        request,
        response,
        actor,
        service,
        idempotency_key,
        if_match,
    )


@router.post(
    "/ai/conversations/{conversation_id}/week-moves/{card_id}/decision",
    response_model=WeekMoveCard,
    responses=_ERROR_RESPONSES,
)
async def decide_week_move(
    conversation_id: UUID,
    card_id: UUID,
    payload: WeekMoveDecision,
    request: Request,
    actor: ActorDependency,
) -> WeekMoveCard:
    card = await _decide_review(conversation_id, card_id, payload, request, actor, transfer=False)
    assert isinstance(card, WeekMoveCard)
    return card


@router.post(
    "/ai/conversations/{conversation_id}/reassignments/{card_id}/decision",
    response_model=ReassignmentCard | TeamCard | SplitCard,
    responses=_ERROR_RESPONSES,
)
async def decide_reassignment(
    conversation_id: UUID,
    card_id: UUID,
    payload: WeekMoveDecision,
    request: Request,
    actor: ActorDependency,
) -> ReassignmentCard | TeamCard | SplitCard:
    card = await _decide_review(conversation_id, card_id, payload, request, actor, transfer=True)
    assert isinstance(card, (ReassignmentCard, TeamCard, SplitCard))
    return card


async def _decide_review(
    conversation_id: UUID,
    card_id: UUID,
    payload: WeekMoveDecision,
    request: Request,
    actor: ActorDependency,
    *,
    transfer: bool,
) -> WeekMoveCard | ReassignmentCard | TeamCard | SplitCard:
    service = TaskReviewService(
        create_session_factory(request.app.state.database_engine), transfer=transfer
    )
    try:
        card = await service.decide(
            actor, conversation_id, card_id, payload, str(request.state.request_id)
        )
    except (TaskError, DBAPIError) as error:
        if isinstance(error, DBAPIError) and getattr(error.orig, "sqlstate", None) not in (
            "40001",
            "23505",
            "40P01",
        ):
            raise
        raise ApplicationError(
            status_code=409,
            code="RESOURCE_VERSION_MISMATCH",
            message_key="common.error.versionMismatch",
        ) from error
    if card is None:
        raise ApplicationError(
            status_code=404, code="RESOURCE_NOT_FOUND", message_key="common.error.notFound"
        )
    return card


@router.post(
    "/ai/conversations/{conversation_id}/messages/{message_id}/workload-review",
    response_model=WorkloadReview,
    responses=_ERROR_RESPONSES,
)
async def prepare_workload_review(
    conversation_id: UUID,
    message_id: UUID,
    payload: SelectWorkloadOption,
    request: Request,
    actor: ActorDependency,
) -> WorkloadReview:
    service = WorkloadReviews(create_session_factory(request.app.state.database_engine))
    return await _workload_result(
        service.prepare(actor, conversation_id, message_id, payload.option)
    )


@router.post(
    "/ai/conversations/{conversation_id}/workload-reviews/{card_id}/decision",
    response_model=WorkloadReview,
    responses=_ERROR_RESPONSES,
)
async def decide_workload_review(
    conversation_id: UUID,
    card_id: UUID,
    payload: WeekMoveDecision,
    request: Request,
    actor: ActorDependency,
) -> WorkloadReview:
    service = WorkloadReviews(create_session_factory(request.app.state.database_engine))
    return await _workload_result(
        service.decide(actor, conversation_id, card_id, payload, str(request.state.request_id))
    )


async def _workload_result(operation: Awaitable[WorkloadReview | None]) -> WorkloadReview:
    try:
        card = await operation
    except (TaskError, DBAPIError, SelectionConflict, ValidationError, KeyError) as error:
        if isinstance(error, DBAPIError) and getattr(error.orig, "sqlstate", None) not in (
            "40001",
            "23505",
            "40P01",
        ):
            raise
        raise ApplicationError(
            status_code=409,
            code="RESOURCE_VERSION_MISMATCH",
            message_key="common.error.versionMismatch",
        ) from error
    if card is None:
        raise ApplicationError(
            status_code=404, code="RESOURCE_NOT_FOUND", message_key="common.error.notFound"
        )
    return card
