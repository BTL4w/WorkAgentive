"""Own short transactions; reserve before I/O and never refund unknown attempts."""

import hashlib
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.retrieval.application.ports import (
    RetrievalActivationPort,
    RetrievalRepository,
    RetrievalTransactions,
)
from app.modules.retrieval.application.query_policy import (
    ensure_public_values,
    validate_search_requests,
)
from app.modules.retrieval.application.query_policy import (
    validate_public_query as validate_intent,
)
from app.modules.retrieval.domain.models import (
    PublicPageRequest,
    PublicSearchRequest,
    RetrievalPolicyError,
    RetrievalReservation,
    RetrievedSource,
)
from app.modules.retrieval.domain.public_urls import validate_public_url
from app.modules.retrieval.domain.state import (
    HARD_CAPS,
    LEGACY_HARD_CAPS,
    PARENT_KEYS,
    RetrievalAttempt,
    RetrievalBudgetState,
    RetrievalLease,
    RetrievalRunScope,
    RetrievalSnapshot,
    charge_for,
    request_hash,
)
from work_management_ai.agents.retrieve.contracts import RetrieveInput, SourceFilters
from work_management_ai.agents.retrieve.versions import RETRIEVE_LIVE_VERSION


def _normalized(value: str) -> str:
    return " ".join(value.casefold().split())


def _search_hash(request: PublicSearchRequest) -> str:
    # Keep the representation used by existing budget scopes.
    return request_hash(
        PublicSearchRequest(_normalized(request.query), request.validated_filters, 1)
    )


def _public_scope(scope: RetrievalRunScope) -> dict[str, Any]:
    if not scope.user_text.strip():
        raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
    searches: tuple[PublicSearchRequest, ...] = ()
    if scope.agent_version == "1.0.0":
        value = RetrieveInput.model_validate(scope.typed_input)
        if value.source_mode in {"DOCUMENTS", "BOTH"}:
            raise RetrievalPolicyError("DOCUMENTS_NOT_READY")
        searches = validate_search_requests(
            value.search_queries or (value.query,), value.filters, scope.protected_terms
        )
    explicit_url_hashes: list[str] = []
    if not scope.specialist_child:
        for raw in re.findall(r"https?://\S+", scope.user_text):
            try:
                explicit_url_hashes.append(
                    request_hash(PublicPageRequest(validate_public_url(raw)))
                )
            except ValueError:
                continue
    if not scope.uses_tool_loop and len(explicit_url_hashes) > 3:
        raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
    limits = scope.typed_input.get("limits", {})
    result: dict[str, Any] = {
        "explicit_url_hashes": list(dict.fromkeys(explicit_url_hashes)),
        "message_hash": hashlib.sha256(scope.user_text.encode()).hexdigest(),
        "limits": limits,
    }
    if scope.uses_tool_loop:
        # A page snapshot must still fit after all permitted searches have returned.
        result["max_snapshots"] = limits.get("max_queries", HARD_CAPS["queries"]) * limits.get(
            "results_per_query", 5
        ) + limits.get("max_page_reads", HARD_CAPS["page_reads"])
    else:
        result["search_scope_hashes"] = [_search_hash(request) for request in searches]
    return result


def _run_deadline(scope: RetrievalRunScope, state: RetrievalBudgetState) -> datetime:
    return min(
        state.deadline,
        scope.specialist_deadline or state.deadline,
        scope.started_at + timedelta(seconds=scope.timeout_ceiling),
    )


def _accepts_lease(
    scope: RetrievalRunScope,
    state: RetrievalBudgetState,
    lease: RetrievalLease,
    *,
    allow_terminal: bool,
) -> bool:
    # bind() already validated this live claim. Terminal replay may read the
    # same job's completed child without reopening its reservations or deadline.
    return state.lease == lease or (
        allow_terminal
        and scope.allows_completed_replay
        and state.lease.job_id == lease.job_id
        and state.lease.attempt_no < lease.attempt_no
        and state.scope["message_hash"] == hashlib.sha256(scope.user_text.encode()).hexdigest()
    )


def _parent_remaining(scope: RetrievalRunScope) -> dict[str, int]:
    remaining: dict[str, int] = {}
    for key, (maximum, used) in PARENT_KEYS.items():
        limit = scope.parent_budget.get(maximum)
        consumed = scope.parent_usage.get(used)
        if type(limit) is not int or type(consumed) is not int or limit < 0 or consumed < 0:
            raise RetrievalPolicyError("PARENT_BUDGET_UNAVAILABLE")
        remaining[key] = max(0, limit - consumed)
    return remaining


def _metadata(value: dict[str, Any]) -> dict[str, Any]:
    if set(value) - {
        "safe_code",
        "retryable",
        "provider_requests",
        "input_tokens",
        "output_tokens",
        "cost_usd",
    }:
        raise RetrievalPolicyError("RETRIEVAL_METADATA_INVALID")
    code = value.get("safe_code")
    if code is not None and (
        not isinstance(code, str) or re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code) is None
    ):
        raise RetrievalPolicyError("RETRIEVAL_METADATA_INVALID")
    for key in ("provider_requests", "input_tokens", "output_tokens"):
        amount = value.get(key)
        if amount is not None and (type(amount) is not int or amount < 0):
            raise RetrievalPolicyError("RETRIEVAL_METADATA_INVALID")
    if "retryable" in value and type(value["retryable"]) is not bool:
        raise RetrievalPolicyError("RETRIEVAL_METADATA_INVALID")
    result = dict(value)
    if value.get("cost_usd") is not None:
        try:
            cost = Decimal(str(value["cost_usd"]))
        except InvalidOperation:
            raise RetrievalPolicyError("RETRIEVAL_METADATA_INVALID") from None
        if not cost.is_finite() or cost < 0:
            raise RetrievalPolicyError("RETRIEVAL_METADATA_INVALID")
        result["cost_usd"] = str(cost)
    return result


class RetrievalBudgetService:
    def __init__(
        self, *, transactions: RetrievalTransactions, activation: RetrievalActivationPort
    ) -> None:
        self._transactions, self._activation = transactions, activation

    @asynccontextmanager
    async def _transaction(
        self, actor: AuthenticatedActor, run_id: UUID | None
    ) -> AsyncGenerator[RetrievalRepository]:
        try:
            self._activation.ensure_enabled()
            async with self._transactions(actor) as repository:
                yield repository
                self._activation.ensure_enabled()
        except RetrievalPolicyError as error:
            async with self._transactions(actor) as repository:
                await repository.audit("RETRIEVAL_REJECTED", run_id, code=str(error))
            raise

    async def start_run(
        self, actor: AuthenticatedActor, run_id: UUID, lease: RetrievalLease
    ) -> RetrievalBudgetState:
        async with self._transaction(actor, run_id) as repo:
            scope = await repo.bind(run_id, lease)
            state = await repo.get_budget(run_id)
            if state is not None:
                if scope.now >= _run_deadline(scope, state):
                    raise RetrievalPolicyError("RETRIEVAL_DEADLINE_EXCEEDED")
                if state.lease != lease:
                    await repo.mark_unknown(run_id)
                    state = replace(
                        state, lease=lease, fencing_token=uuid4(), version=state.version + 1
                    )
                    await repo.save_budget(state)
                return state
            parent = _parent_remaining(scope)
            limits = scope.typed_input.get("limits", {})
            caps = dict(HARD_CAPS if scope.uses_tool_loop else LEGACY_HARD_CAPS)
            limit_keys = {
                "queries": "max_queries",
                "page_reads": "max_page_reads",
                "provider_requests": "max_provider_requests",
                "nodes": "max_iterations",
            }
            for key in caps:
                declared = limits.get(limit_keys.get(key, f"max_{key}"), caps[key])
                if type(declared) is not int or declared < 0:
                    raise RetrievalPolicyError("RETRIEVAL_BUDGET_INVALID")
                caps[key] = min(caps[key], declared)
                if key in PARENT_KEYS:
                    caps[key] = min(
                        caps[key],
                        parent[key],
                        scope.handoff_budget.get(PARENT_KEYS[key][0], caps[key]),
                    )
            timeout = min(
                scope.timeout_ceiling,
                scope.handoff_budget.get("timeout_seconds", scope.timeout_ceiling),
                limits.get("timeout_seconds", scope.timeout_ceiling),
            )
            parent_timeout = scope.parent_budget.get("timeout_seconds")
            if type(parent_timeout) is not int:
                raise RetrievalPolicyError("PARENT_BUDGET_UNAVAILABLE")
            deadline = min(
                scope.started_at + timedelta(seconds=timeout),
                scope.parent_started_at + timedelta(seconds=parent_timeout),
            )
            if scope.agent_version != RETRIEVE_LIVE_VERSION:
                deadline = min(deadline, scope.lease_until or scope.now)
            if scope.specialist_deadline is not None:
                deadline = min(deadline, scope.specialist_deadline)
            if deadline <= scope.now:
                raise RetrievalPolicyError("RETRIEVAL_DEADLINE_EXCEEDED")
            state = RetrievalBudgetState(
                actor.organization_id,
                run_id,
                actor.membership_id,
                scope.orchestration_run_id,
                lease,
                uuid4(),
                _public_scope(scope),
                caps,
                dict.fromkeys(HARD_CAPS, 0),
                scope.started_at,
                deadline,
                scope.started_at + timedelta(days=30),
            )
            await repo.insert_budget(state)
            await repo.audit("RETRIEVAL_RUN_STARTED", run_id)
            return state

    async def validate_run(
        self,
        actor: AuthenticatedActor,
        run_id: UUID,
        lease: RetrievalLease,
        *,
        allow_terminal: bool = False,
        expected_agent_version: str | None = None,
        require_budget: bool = True,
    ) -> None:
        async with self._transaction(actor, run_id) as repo:
            if require_budget:
                scope, _ = await self._state(repo, run_id, lease, allow_terminal=allow_terminal)
            else:
                scope = await repo.bind(
                    run_id, lease, allow_terminal=allow_terminal, allow_no_evidence_outcome=True
                )
            if expected_agent_version is not None and scope.agent_version != expected_agent_version:
                raise RetrievalPolicyError("RETRIEVAL_RESULT_INVALID")

    async def _state(
        self,
        repo: RetrievalRepository,
        run_id: UUID,
        lease: RetrievalLease,
        *,
        allow_terminal: bool = False,
    ) -> tuple[RetrievalRunScope, RetrievalBudgetState]:
        scope = await repo.bind(run_id, lease, allow_terminal=allow_terminal)
        state = await repo.get_budget(run_id)
        if state is None or not _accepts_lease(scope, state, lease, allow_terminal=allow_terminal):
            raise RetrievalPolicyError("RETRIEVAL_JOB_CLAIM_LOST")
        if state.scope["message_hash"] != hashlib.sha256(scope.user_text.encode()).hexdigest():
            raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
        if allow_terminal and scope.specialist_child and await repo.has_unknown(run_id):
            raise RetrievalPolicyError("RETRIEVAL_RESULT_UNKNOWN")
        if scope.now >= _run_deadline(scope, state) and not (
            allow_terminal and scope.allows_completed_replay
        ):
            raise RetrievalPolicyError("RETRIEVAL_DEADLINE_EXCEEDED")
        return scope, state

    @staticmethod
    async def _intake_completed_at(repo: RetrievalRepository, run_id: UUID) -> datetime:
        intake = await repo.get_attempt(run_id, "intake", 1)
        if (
            intake is None
            or intake.status != "COMPLETED"
            or intake.receipt.kind != "MODEL"
            or intake.metadata.get("safe_code") is not None
            or intake.completed_at is None
        ):
            raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
        return intake.completed_at

    async def _retrieval_deadline(
        self, repo: RetrievalRepository, scope: RetrievalRunScope, state: RetrievalBudgetState
    ) -> datetime:
        if scope.uses_tool_loop:
            started_at = scope.now
        elif scope.agent_version == "1.1.0":
            started_at = await self._intake_completed_at(repo, state.agent_run_id)
        else:
            started_at = state.started_at
        seconds = state.scope.get("limits", {}).get("retrieval_timeout_seconds", 8)
        return min(_run_deadline(scope, state), started_at + timedelta(seconds=seconds))

    @staticmethod
    def _goal_requests(
        checkpoint: dict[str, Any] | None,
        scope: RetrievalRunScope,
        state: RetrievalBudgetState,
    ) -> tuple[PublicSearchRequest, ...]:
        if not checkpoint or checkpoint.get("goal_message_hash") != state.scope["message_hash"]:
            raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
        try:
            value = RetrieveInput.model_validate(checkpoint.get("goal_input"))
        except ValueError:
            raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED") from None
        if value.source_mode not in {"WEB", "AUTO"}:
            raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
        return validate_search_requests(value.search_queries, value.filters, scope.protected_terms)

    async def _request_allowed(
        self,
        repo: RetrievalRepository,
        scope: RetrievalRunScope,
        state: RetrievalBudgetState,
        request: PublicSearchRequest | PublicPageRequest | None,
        kind: str,
    ) -> None:
        hashes = state.scope.get("search_scope_hashes", ())
        if scope.agent_version == "1.1.0" and kind in {"SEARCH", "PAGE_READ"}:
            checkpoint = await repo.load_checkpoint(state.agent_run_id)
            hashes = [
                _search_hash(value) for value in self._goal_requests(checkpoint, scope, state)
            ]
        if kind == "SEARCH":
            if not isinstance(request, PublicSearchRequest):
                raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
            if scope.specialist_child:
                topic = scope.typed_input["query"]
                if scope.uses_tool_loop:
                    # Constrain egress to terms in the authorized public quote. The model
                    # can choose which terms to retain, their order, and search filters.
                    allowed = set(topic.casefold().split())
                    if not set(request.query.casefold().split()) <= allowed:
                        raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
                elif request.query != topic:
                    raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
            filters = request.validated_filters
            if scope.uses_tool_loop:
                if not await repo.has_completed_model_step(state.agent_run_id):
                    raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
                validate_search_requests(
                    (request.query,),
                    SourceFilters(
                        include_domains=filters.include_domains,
                        exclude_domains=filters.exclude_domains,
                        published_after=filters.published_after,
                        published_before=filters.published_before,
                    ),
                    scope.protected_terms,
                )
            else:
                if _search_hash(request) not in hashes:
                    raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
                ensure_public_values(
                    (request.query, *filters.include_domains, *filters.exclude_domains),
                    scope.protected_terms,
                )
            if request.limit > state.scope.get("limits", {}).get("results_per_query", 5):
                raise RetrievalPolicyError("RETRIEVAL_BUDGET_EXCEEDED")
        elif kind == "PAGE_READ":
            if (
                (scope.specialist_child and not scope.uses_tool_loop)
                or not isinstance(request, PublicPageRequest)
                or (
                    request_hash(request) not in state.scope["explicit_url_hashes"]
                    and not await repo.source_url_allowed(state.agent_run_id, request.url.value)
                )
            ):
                raise RetrievalPolicyError("PUBLIC_URL_PROVENANCE_REQUIRED")
            ensure_public_values((request.url.value,), scope.protected_terms)

    async def reserve_attempt(
        self,
        actor: AuthenticatedActor,
        agent_run_id: UUID,
        operation_key: str,
        attempt_no: int,
        kind: str,
        *,
        lease: RetrievalLease,
        request: PublicSearchRequest | PublicPageRequest | None = None,
        token_bounds: tuple[int, int] = (0, 0),
    ) -> RetrievalReservation:
        async with self._transaction(actor, agent_run_id) as repo:
            scope, state = await self._state(repo, agent_run_id, lease)
            await self._request_allowed(repo, scope, state, request, kind)
            if (
                type(attempt_no) is not int
                or not 1 <= attempt_no <= 2
                or not 1 <= len(operation_key) <= 200
                or (
                    scope.uses_tool_loop
                    and kind == "MODEL"
                    and re.fullmatch(r"step:[1-5]", operation_key) is None
                )
            ):
                raise RetrievalPolicyError("RETRIEVAL_OPERATION_INVALID")
            if await repo.has_unknown(agent_run_id) and kind in {"SEARCH", "PAGE_READ", "MODEL"}:
                raise RetrievalPolicyError("RETRIEVAL_RESULT_UNKNOWN")
            existing = await repo.get_attempt(agent_run_id, operation_key, attempt_no)
            if existing is not None:
                raise RetrievalPolicyError(
                    "RETRIEVAL_ATTEMPT_IN_PROGRESS"
                    if existing.status == "RESERVED"
                    else "RETRIEVAL_ATTEMPT_ALREADY_USED"
                )
            charge = charge_for(kind, token_bounds)
            limits = state.scope.get("limits", {})
            if kind == "MODEL" and token_bounds[1] > limits.get(
                "max_output_tokens_per_attempt", 1600
            ):
                raise RetrievalPolicyError("RETRIEVAL_TOKEN_BUDGET_EXCEEDED")
            if attempt_no == 2:
                previous = await repo.get_attempt(agent_run_id, operation_key, 1)
                if (
                    previous is None
                    or previous.status != "COMPLETED"
                    or not previous.metadata.get("retryable")
                    or previous.receipt.kind != kind
                    or previous.request_hash != request_hash(request)
                ):
                    raise RetrievalPolicyError("RETRIEVAL_RETRY_FORBIDDEN")
                charge["queries"] = charge["page_reads"] = 0
            if any(state.reserved[key] + charge[key] > state.caps[key] for key in HARD_CAPS):
                raise RetrievalPolicyError("RETRIEVAL_BUDGET_EXCEEDED")
            remaining = _parent_remaining(scope)
            if any(charge[key] > remaining[key] for key in PARENT_KEYS):
                raise RetrievalPolicyError("PARENT_BUDGET_EXCEEDED")
            state = replace(
                state,
                reserved={key: state.reserved[key] + charge[key] for key in HARD_CAPS},
                version=state.version + 1,
            )
            deadline = _run_deadline(scope, state)
            if kind in {"SEARCH", "PAGE_READ"}:
                deadline = await self._retrieval_deadline(repo, scope, state)
            elif kind == "MODEL":
                deadline = min(
                    deadline,
                    scope.now + timedelta(seconds=limits.get("synthesis_timeout_seconds", 20)),
                )
            if scope.agent_version == RETRIEVE_LIVE_VERSION and kind in {
                "SEARCH",
                "PAGE_READ",
                "MODEL",
            }:
                # Each external reservation remains fenced by the current renewable claim.
                deadline = min(deadline, scope.lease_until or scope.now)
            if deadline <= scope.now:
                raise RetrievalPolicyError("RETRIEVAL_DEADLINE_EXCEEDED")
            receipt = RetrievalReservation(
                uuid4(),
                actor.organization_id,
                actor.membership_id,
                agent_run_id,
                operation_key,
                attempt_no,
                state.fencing_token,
                deadline,
                kind,
            )
            await repo.save_budget(state)
            await repo.charge_parent(scope, charge)
            await repo.insert_attempt(RetrievalAttempt(receipt, request_hash(request), charge))
            await repo.audit("RETRIEVAL_ATTEMPT_RESERVED", agent_run_id)
            return receipt

    async def _receipt(
        self,
        repo: RetrievalRepository,
        actor: AuthenticatedActor,
        receipt: RetrievalReservation,
        lease: RetrievalLease,
        *,
        recording_timeout: bool = False,
    ) -> tuple[RetrievalRunScope, RetrievalBudgetState, RetrievalAttempt]:
        scope, state = await self._state(repo, receipt.agent_run_id, lease)
        if receipt.deadline <= scope.now and not (scope.uses_tool_loop and recording_timeout):
            raise RetrievalPolicyError("RETRIEVAL_DEADLINE_EXCEEDED")
        stored = await repo.get_attempt(
            receipt.agent_run_id, receipt.operation_key, receipt.attempt_no
        )
        if (
            stored is None
            or stored.receipt != receipt
            or state.fencing_token != receipt.fencing_token
            or actor.organization_id != receipt.organization_id
            or actor.membership_id != receipt.membership_id
            or stored.status != "RESERVED"
        ):
            raise RetrievalPolicyError("RETRIEVAL_RECEIPT_INVALID")
        return scope, state, stored

    async def authorize(
        self,
        actor: AuthenticatedActor,
        reservation: RetrievalReservation,
        request: PublicSearchRequest | PublicPageRequest,
    ) -> None:
        async with self._transaction(actor, reservation.agent_run_id) as repo:
            # Read the claim identity without taking the budget lock. _receipt then
            # locks membership -> job -> parent -> agent -> budget, like reservations.
            state = await repo.get_budget(reservation.agent_run_id, lock=False)
            if state is None:
                raise RetrievalPolicyError("RETRIEVAL_RECEIPT_INVALID")
            scope, state, stored = await self._receipt(repo, actor, reservation, state.lease)
            await self._request_allowed(repo, scope, state, request, reservation.kind)
            if stored.request_hash != request_hash(request):
                raise RetrievalPolicyError("RETRIEVAL_RECEIPT_INVALID")
            await repo.dispatch(reservation)

    async def record_attempt_result(
        self,
        actor: AuthenticatedActor,
        receipt: RetrievalReservation,
        *,
        lease: RetrievalLease,
        metadata: dict[str, Any],
        sources: tuple[RetrievedSource, ...] = (),
        invocation_id: UUID | None = None,
    ) -> tuple[RetrievalSnapshot, ...]:
        async with self._transaction(actor, receipt.agent_run_id) as repo:
            safe = _metadata(metadata)
            timed_out = not sources and (
                (receipt.kind == "MODEL" and safe.get("safe_code") == "MODEL_TIMEOUT")
                or (
                    receipt.kind in {"SEARCH", "PAGE_READ"}
                    and safe.get("safe_code") == "RETRIEVAL_TIMEOUT"
                )
            )
            _, state, stored = await self._receipt(
                repo, actor, receipt, lease, recording_timeout=timed_out
            )
            overrun = any(
                safe.get(key) is not None and safe[key] > stored.charged[key]
                for key in ("provider_requests", "input_tokens", "output_tokens")
            )
            if overrun:
                safe.update(safe_code="RETRIEVAL_OBSERVED_USAGE_EXCEEDED", retryable=False)
                sources = ()
            for source in sources:
                if (
                    validate_public_url(source.url.value) != source.url
                    or len(source.text.encode()) > 65536
                    or not 1 <= len(source.title) <= 500
                    or hashlib.sha256(source.text.encode()).hexdigest() != source.fingerprint
                ):
                    raise RetrievalPolicyError("RETRIEVAL_SOURCE_INVALID")
            if sources and (
                not stored.dispatched
                or invocation_id is None
                or receipt.kind not in {"SEARCH", "PAGE_READ"}
            ):
                raise RetrievalPolicyError("RETRIEVAL_RECEIPT_INVALID")
            snapshots = (
                await repo.store_sources(state, invocation_id, sources)
                if sources and invocation_id is not None
                else ()
            )
            await repo.finish_attempt(receipt, safe, unknown=overrun)
            await repo.audit(
                "RETRIEVAL_ATTEMPT_COMPLETED",
                receipt.agent_run_id,
                code="RETRIEVAL_OBSERVED_USAGE_EXCEEDED" if overrun else None,
            )
        if overrun:
            raise RetrievalPolicyError("RETRIEVAL_OBSERVED_USAGE_EXCEEDED")
        return snapshots

    async def load_evidence(
        self,
        actor: AuthenticatedActor,
        refs: tuple[UUID, ...],
        *,
        expected_hashes: tuple[str, ...],
        lease: RetrievalLease | None = None,
        expected_run_id: UUID | None = None,
        invocation_id: UUID | None = None,
    ) -> tuple[RetrievalSnapshot, ...]:
        async with self._transaction(actor, expected_run_id) as repo:
            if (
                not 1 <= len(refs) <= 8
                or len(set(refs)) != len(refs)
                or len(refs) != len(expected_hashes)
            ):
                raise RetrievalPolicyError("RETRIEVAL_SOURCE_UNAVAILABLE")
            sources = await repo.load_sources(refs)
            for source, fingerprint in zip(sources, expected_hashes, strict=True):
                scope = await repo.bind(source.agent_run_id, lease, allow_terminal=True)
                if scope.specialist_child and await repo.has_unknown(source.agent_run_id):
                    raise RetrievalPolicyError("RETRIEVAL_RESULT_UNKNOWN")
                if (
                    source.source.fingerprint != fingerprint
                    or hashlib.sha256(source.source.text.encode()).hexdigest() != fingerprint
                    or source.expires_at <= scope.now
                    or (expected_run_id is not None and source.agent_run_id != expected_run_id)
                    or (invocation_id is not None and source.tool_invocation_id != invocation_id)
                ):
                    raise RetrievalPolicyError("RETRIEVAL_SOURCE_UNAVAILABLE")
                if lease is not None:
                    state = await repo.get_budget(source.agent_run_id)
                    if (
                        state is None
                        or not _accepts_lease(scope, state, lease, allow_terminal=True)
                        or (
                            scope.now >= _run_deadline(scope, state)
                            and not scope.allows_completed_replay
                        )
                    ):
                        raise RetrievalPolicyError("RETRIEVAL_JOB_CLAIM_LOST")
            await repo.audit("RETRIEVAL_EVIDENCE_REVALIDATED", expected_run_id)
            return sources

    async def remaining_seconds(
        self,
        actor: AuthenticatedActor,
        run_id: UUID,
        lease: RetrievalLease,
        *,
        retrieval: bool = False,
    ) -> float:
        await self.start_run(actor, run_id, lease)
        async with self._transaction(actor, run_id) as repo:
            scope, state = await self._state(repo, run_id, lease)
            deadline = (
                await self._retrieval_deadline(repo, scope, state)
                if retrieval
                else _run_deadline(scope, state)
            )
            return max(0.0, (deadline - scope.now).total_seconds())

    async def load_checkpoint(
        self, actor: AuthenticatedActor, run_id: UUID, lease: RetrievalLease
    ) -> dict[str, Any] | None:
        await self.start_run(actor, run_id, lease)
        async with self._transaction(actor, run_id) as repo:
            await self._state(repo, run_id, lease)
            return await repo.load_checkpoint(run_id)

    async def save_checkpoint(
        self, actor: AuthenticatedActor, run_id: UUID, lease: RetrievalLease, value: dict[str, Any]
    ) -> None:
        async with self._transaction(actor, run_id) as repo:
            scope, state = await self._state(repo, run_id, lease)
            if scope.agent_version == "1.1.0":
                previous = await repo.load_checkpoint(run_id)
                goal_input = value.get("goal_input")
                if previous and previous.get("goal_input") is not None:
                    if previous["goal_input"] != goal_input or previous.get(
                        "goal_message_hash"
                    ) != value.get("goal_message_hash"):
                        raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
                elif goal_input is not None:
                    await self._intake_completed_at(repo, run_id)
                    self._goal_requests(value, scope, state)
            await repo.save_checkpoint(run_id, value)

    async def validate_source_ids(self, actor: AuthenticatedActor, refs: tuple[UUID, ...]) -> None:
        async with self._transaction(actor, None) as repo:
            sources = await repo.load_sources(refs)
        await self.load_evidence(
            actor, refs, expected_hashes=tuple(source.source.fingerprint for source in sources)
        )

    async def validate_public_intent(
        self, actor: AuthenticatedActor, intent: dict[str, Any], message: str
    ) -> None:
        async with self._transaction(actor, None) as repo:
            terms = await repo.protected_terms()
            validate_intent(intent, message, terms)

    async def projection_sources(
        self,
        actor: AuthenticatedActor,
        run_id: UUID,
        refs: tuple[UUID, ...],
        *,
        expected_hashes: tuple[str, ...] | None = None,
    ) -> tuple[RetrievalSnapshot, ...]:
        """Read canonical context without starting/resuming work or renewing deadlines."""
        async with self._transaction(actor, run_id) as repo:
            scope = await repo.bind(run_id, None, allow_terminal=True)
            if not refs:
                return ()
            if len(refs) > 8 or len(set(refs)) != len(refs):
                raise RetrievalPolicyError("RETRIEVAL_SOURCE_UNAVAILABLE")
            sources = await repo.load_sources(refs)
            if any(source.expires_at <= scope.now for source in sources):
                raise RetrievalPolicyError("RETRIEVAL_SOURCE_EXPIRED")
        return await self.load_evidence(
            actor,
            refs,
            expected_hashes=expected_hashes
            or tuple(source.source.fingerprint for source in sources),
            expected_run_id=run_id,
        )
