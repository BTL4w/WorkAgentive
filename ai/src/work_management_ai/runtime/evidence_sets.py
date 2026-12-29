"""Run-local Work snapshots backed by settled tool results, never by model history."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from work_management_ai.agents.work_intelligence.contracts import (
    WORK_EVIDENCE_LIMIT,
    EvidenceItem,
    WorkIntelligenceOutput,
    WorkReadCoverage,
)
from work_management_ai.agents.work_intelligence.evidence import context_reference
from work_management_ai.agents.work_intelligence.investigation_skill import GOAL_WORK_VERSION
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentId,
    AgentRunStatus,
    ContextReference,
    JsonValue,
)
from work_management_ai.runtime.session_history import (
    ContextAccessPort,
    HistoryReference,
    ToolResultPayload,
)
from work_management_ai.runtime.session_log import SessionLogPort
from work_management_ai.runtime.tool_loop_contracts import PayloadReference, RunScope
from work_management_ai.runtime.tool_pipeline import (
    payload_fingerprint,
    tool_output_limit,
    tool_output_size_bytes,
)
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2


class EvidenceSetError(ValueError):
    """Safe error code only. Never include private records in diagnostics."""


def unpack_work_tasks(
    data: dict[str, JsonValue], refs: tuple[ContextReference, ...]
) -> dict[str, JsonValue]:
    """Restore canonical Work rows from the same settlement's versioned references."""
    if "task_fields_by_ref" not in data:
        return data
    fields = data["task_fields_by_ref"]
    if (
        not isinstance(fields, dict)
        or not 0 < len(refs) <= WORK_EVIDENCE_LIMIT
        or len(fields) != len(refs)
        or len({ref.reference_id for ref in refs}) != len(refs)
        or "evidence" in data
        or len({ref.resource_id for ref in refs}) != len(refs)
        or len({ref.organization_id for ref in refs}) != 1
    ):
        raise EvidenceSetError("EVIDENCE_INVALID")
    rows: list[JsonValue] = []
    for ref in refs:
        task = fields.get(str(ref.reference_id))
        if ref.resource_type != "TASK" or ref.version is None or not isinstance(task, dict):
            raise EvidenceSetError("EVIDENCE_INVALID")
        rows.append(
            EvidenceItem(
                evidence_id=f"TASK:{ref.resource_id}:{ref.version}",
                resource_type="TASK",
                resource_id=ref.resource_id,
                resource_version=ref.version,
                observed_at=ref.observed_at,
                fields=task,
            ).model_dump(mode="json")
        )
    restored = data.copy()
    del restored["task_fields_by_ref"]
    restored["evidence"] = rows
    return restored


def pack_work_tasks(value: DelegateAgentOutputV2) -> DelegateAgentOutputV2:
    """Deduplicate task identities only if the entire verified result round-trips."""
    data = value.typed_output
    refs = value.evidence
    if (
        value.agent_id != AgentId.WORK_INTELLIGENCE
        or value.agent_version != GOAL_WORK_VERSION
        or value.status != AgentRunStatus.COMPLETED
        or value.stop_reason not in {"WORK_INVESTIGATION_VERIFIED", "WORK_VERIFIED_EVIDENCE_ONLY"}
        or value.requested_handoff is not None
        or value.resolved_action is None
        or "task_fields_by_ref" in data
        or not refs
        or any(ref.resource_type != "TASK" for ref in refs)
        or tool_output_size_bytes(value) <= tool_output_limit(value)
    ):
        return value
    work = WorkIntelligenceOutput.model_validate(data)
    if work.claims or len(work.evidence) != len(refs) or any(p.omitted for p in work.read_coverage):
        return value
    packed = data.copy()
    del packed["evidence"]
    packed["task_fields_by_ref"] = {
        str(ref.reference_id): row.fields for ref, row in zip(refs, work.evidence, strict=True)
    }
    candidate = value.model_copy(update={"typed_output": packed})
    if tool_output_size_bytes(candidate) > tool_output_limit(candidate):
        return value
    try:
        if unpack_work_tasks(packed, refs) == data:
            return candidate
    except EvidenceSetError:
        pass
    return value


def verified_work(scope: RunScope, result: DelegateAgentOutputV2) -> WorkIntelligenceOutput | None:
    """Validate the row bindings before settlement and again on recovery."""
    if (
        result.agent_id is not AgentId.WORK_INTELLIGENCE
        or result.agent_version != GOAL_WORK_VERSION
        or result.status is not AgentRunStatus.COMPLETED
        or result.stop_reason not in {"WORK_INVESTIGATION_VERIFIED", "WORK_VERIFIED_EVIDENCE_ONLY"}
        or result.resolved_action is None
        or result.requested_handoff is not None
        or result.proposed_actions
        or result.safe_error_code is not None
        or result.workflow_run_id is not None
        or result.interaction_outcome is not None
        or not result.evidence
    ):
        return None
    refs = result.evidence
    work = WorkIntelligenceOutput.model_validate(unpack_work_tasks(result.typed_output, refs))
    if (
        work.needs_clarification
        or work.claims
        or (result.artifact_refs and result.artifact_refs != refs)
        or len({ref.reference_id for ref in refs}) != len(refs)
        or any(
            ref.organization_id != scope.organization_id or not ref.freshness_required
            for ref in refs
        )
    ):
        raise EvidenceSetError("EVIDENCE_INVALID")
    if work.completion_matches:
        named = {
            ref.reference_id
            for row, ref in zip(work.evidence, refs, strict=True)
            if row.resource_type == "TASK" and row.fields.get("title") and row.fields.get("status")
        }
        if work.completion_focus is not None or any(
            isinstance(match, UUID) and match not in named for match in work.completion_matches
        ):
            raise EvidenceSetError("EVIDENCE_INVALID")
    if not work.evidence:
        # An empty ALL-blockers read is witnessed by its task, not a fictitious blocker.
        if len({ref.resource_id for ref in refs}) != len(refs):
            raise EvidenceSetError("EVIDENCE_INVALID")
        for page, ref in zip(work.read_coverage, refs, strict=True):
            if ref.resource_type.upper() != "TASK" or page.empty_blocker_task() != str(
                ref.resource_id
            ):
                raise EvidenceSetError("EVIDENCE_INVALID")
        return work
    actor = ActorReference(organization_id=scope.organization_id, membership_id=scope.membership_id)
    versions: dict[tuple[str, UUID], int | None] = {}
    for row, ref in zip(work.evidence, refs, strict=True):
        kind = "TASK" if row.resource_type == "RISK_CONTEXT" else row.resource_type
        key = kind, row.resource_id
        if versions.setdefault(key, row.resource_version) != row.resource_version:
            raise EvidenceSetError("EVIDENCE_INVALID")
        if row.resource_type == "RISK_CONTEXT" and (
            not ref.fingerprint
            or row.evidence_id != f"RISK_CONTEXT:{row.resource_id}:{ref.fingerprint}"
        ):
            raise EvidenceSetError("EVIDENCE_INVALID")
        if context_reference(row, actor, fingerprint=ref.fingerprint) != ref:
            raise EvidenceSetError("EVIDENCE_INVALID")
    return work


@dataclass(frozen=True, slots=True)
class EvidenceSet:
    """One detached snapshot. Its key is (scope, invocation_id), never a global resource ID."""

    scope: RunScope
    invocation_id: UUID
    child_agent_run_id: UUID
    agent_version: str
    stop_reason: str
    source: PayloadReference
    references: tuple[ContextReference, ...]
    work: WorkIntelligenceOutput
    schema_version: Literal["1.0"] = "1.0"

    def risk_target(self, reference_id: UUID) -> ContextReference | None:
        """Pin one published task to its observed assessment when available."""
        if not self.work.evidence:
            return None  # Empty blocker reads carry witnesses only.
        target = next((ref for ref in self.references if ref.reference_id == reference_id), None)
        if (
            target is None
            or target.resource_type not in {"TASK", "RISK_CONTEXT"}
            or target.version is None
        ):
            return None
        risks = [
            ref
            for ref in self.references
            if ref.resource_type == "RISK_CONTEXT" and ref.resource_id == target.resource_id
        ]
        # verified_work already enforces one task version across both kinds.
        if len(risks) > 1:
            return None
        return risks[0] if risks else target


type EvidenceLevel = Literal["SUMMARY", "COMPACT", "DETAIL"]


class EvidenceSummary(BaseModel):
    """Counts describe publication, independently of model-history reduction."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    published_by_type: dict[str, int]
    complete_scope_reads: tuple[int, ...]
    unpublished_by_read: dict[int, int]

    @classmethod
    def from_work(cls, work: WorkIntelligenceOutput) -> "EvidenceSummary":
        pages = work.read_coverage
        return cls(
            published_by_type=dict(Counter(row.resource_type for row in work.evidence)),
            complete_scope_reads=tuple(
                i for i, page in enumerate(pages, 1) if page.scope_covered(pages)
            ),
            unpublished_by_read={i: p.omitted for i, p in enumerate(pages, 1) if p.omitted},
        )


class EvidenceView(BaseModel):
    """Detached read-only data, never a delegation or authorization binding."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    evidence_set_ref: UUID
    level: EvidenceLevel
    expires_at: datetime
    stop_reason: str
    local_date: date | None
    summary: EvidenceSummary
    read_coverage: tuple[WorkReadCoverage, ...]
    limitations: tuple[str, ...]
    evidence: tuple[EvidenceItem, ...]


_COMPACT_FIELDS = {
    "PROJECT": {"name", "status"},
    "TASK": {"project_id", "title", "status", "due_date", "is_assigned"},
    "DEPENDENCY": {"predecessor_task_id", "successor_task_id"},
    "BLOCKER": {"task_id", "status", "severity"},
    "ACCEPTANCE_CRITERION": {"task_id", "status"},
    "RISK_CONTEXT": {"state", "score", "scope", "limitations", "no_stored_assessment"},
}


class RunEvidenceStore:
    """The journal's terminal settlement is the only write/commit point.

    No second copy, independent TTL or in-memory authorization survives a worker change.
    A snapshot describes what was observed, never completeness of a later query.
    """

    def __init__(
        self,
        scope: RunScope,
        journal: SessionLogPort,
        access: ContextAccessPort,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._scope = scope
        self._journal = journal
        self._access = access
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _check(self, refs: tuple[HistoryReference, ...]) -> None:
        verdict = await self._access.revalidate(self._scope, refs)
        if not verdict.allowed or verdict.references != refs:
            raise EvidenceSetError("CONTEXT_REVOKED")
        if not verdict.fresh:
            raise EvidenceSetError("CONTEXT_STALE")

    async def retrieve(self, invocation_id: UUID, *, level: EvidenceLevel) -> EvidenceView | None:
        """Revalidate every level against the original settlement in this run."""
        if level not in ("SUMMARY", "COMPACT", "DETAIL"):
            raise EvidenceSetError("EVIDENCE_LEVEL_INVALID")
        snapshot = await self.load(invocation_id)
        if snapshot is None:
            return None
        work = snapshot.work
        rows = work.evidence
        if level == "SUMMARY":
            rows = ()
        elif level == "COMPACT":
            rows = tuple(
                row.model_copy(
                    update={
                        "fields": {
                            k: v
                            for k, v in row.fields.items()
                            if k in _COMPACT_FIELDS[row.resource_type]
                        }
                    }
                )
                for row in rows
            )
        return EvidenceView(
            evidence_set_ref=snapshot.invocation_id,
            level=level,
            expires_at=snapshot.source.expires_at,
            stop_reason=snapshot.stop_reason,
            local_date=work.local_date,
            summary=EvidenceSummary.from_work(work),
            read_coverage=work.read_coverage,
            limitations=work.limitations,
            evidence=rows,
        )

    async def load(self, invocation_id: UUID) -> EvidenceSet | None:
        """Return None for an absent or ineligible settlement. Deny invalid or stale data."""
        try:
            receipt = await self._journal.get_invocation(self._scope, invocation_id)
            if (
                receipt is None
                or receipt.scope != self._scope
                or receipt.descriptor.invocation_id != invocation_id
                or receipt.descriptor.tool_reference != "delegate_agent@2"
                or receipt.descriptor.tool_version != "2.0.0"
                or receipt.settled_event_id is None
                or receipt.settlement is None
                or receipt.settlement.status != "COMPLETED"
            ):
                return None
            source = receipt.settlement.payload_ref
            if source is None or source.organization_id != self._scope.organization_id:
                raise EvidenceSetError("EVIDENCE_INVALID")
            if source.expires_at <= self._clock():
                raise EvidenceSetError("CONTEXT_EXPIRED")
            await self._check((source,))
            raw = await self._journal.get_payload(self._scope, source)
            if payload_fingerprint(raw) != source.fingerprint:
                raise EvidenceSetError("EVIDENCE_INVALID")
            payload = ToolResultPayload.model_validate(raw)
            result = DelegateAgentOutputV2.model_validate(payload.output)
            work = verified_work(self._scope, result)
            if work is None:
                return None
            if payload.references != result.evidence or payload.loaded_skill is not None:
                raise EvidenceSetError("EVIDENCE_INVALID")
            await self._check(result.evidence)
            if source.expires_at <= self._clock():
                raise EvidenceSetError("CONTEXT_EXPIRED")
            return EvidenceSet(
                scope=self._scope,
                invocation_id=invocation_id,
                child_agent_run_id=result.child_agent_run_id,
                agent_version=result.agent_version,
                stop_reason=result.stop_reason,
                source=source,
                references=result.evidence,
                work=work,
            )
        except EvidenceSetError:
            raise
        except ValueError as exc:
            code = "CONTEXT_EXPIRED" if str(exc) == "CONTEXT_EXPIRED" else "EVIDENCE_INVALID"
            raise EvidenceSetError(code) from None
        except Exception:
            raise EvidenceSetError("CONTEXT_UNAVAILABLE") from None
