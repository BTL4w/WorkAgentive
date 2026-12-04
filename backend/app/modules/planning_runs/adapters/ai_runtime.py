"""Composition and translation boundary between backend and the AI package."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from time import monotonic
from typing import Any, Protocol, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.modules.assistant.adapters.child_job_runtime import execute_child_job
from app.modules.assistant.adapters.retrieval_planning import PlanningRetrievalContext
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.application.draft_ports import ADAPTIVE_WORKFLOW_VERSION
from app.modules.planning_runs.application.job_service import JobHandler
from app.modules.planning_runs.application.ports import (
    PlanningRuntimePort,
    PlanningRunTransaction,
)
from app.modules.planning_runs.domain.models import (
    ApprovalStatus,
    ModelInvocation,
    Proposal,
    ProposalStatus,
    ProposalVersion,
    WorkflowCheckpoint,
    WorkflowEvent,
    WorkflowJob,
    WorkflowRun,
    WorkflowRunStatus,
)
from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.errors import ModelInvalidOutputError, ModelUnavailableError
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.structured_output import StructuredOutputGateway
from work_management_ai.observability.langsmith_adapter import LangSmithTraceAdapter
from work_management_ai.runtime.run_budget import BudgetedToolLoopGateway, ChildJobClaim
from work_management_ai.schemas.planning import PlanningGenerationDecision, PlanningModelOutput
from work_management_ai.tracing import trace_session
from work_management_ai.workflows.planning.calendar_evidence import start_date_question
from work_management_ai.workflows.planning.context import (
    PermittedPlanningContext,
    PlanningContextRequest,
)
from work_management_ai.workflows.planning.graph import PlanningGraph, PlanningGraphResult
from work_management_ai.workflows.planning.ports import (
    PersistedProposalReference,
    PlanningCheckpoint,
    PlanningProgressEvent,
    PlanningProposalDraft,
    PlanningRevisionBase,
)
from work_management_ai.workflows.planning.state import (
    PLANNING_SCHEMA_VERSION,
    PLANNING_WORKFLOW_VERSION,
    PlanningLocale,
    checkpoint_state,
    create_planning_state,
)
from work_management_ai.workflows.planning.verifier import (
    PLANNING_VERIFIER_VERSION,
    PlanningValidationItem,
    PlanningValidationResult,
    PlanningVerificationContext,
    verify_plan,
)


def _validation_json(validation: PlanningValidationResult) -> dict[str, object]:
    def item_json(finding: PlanningValidationItem) -> dict[str, object]:
        return {
            "path": finding.path,
            "code": finding.code,
            "message_key": finding.message_key,
            "severity": finding.severity,
        }

    return {
        "is_valid": validation.can_approve,
        "can_approve": validation.can_approve,
        "errors": [item_json(item) for item in validation.errors],
        "warnings": [item_json(item) for item in validation.warnings],
    }


class PlanningAIRuntime:
    """Expose deterministic Task 7 runtime metadata and validation to backend."""

    workflow_version = PLANNING_WORKFLOW_VERSION
    verifier_version = PLANNING_VERIFIER_VERSION
    schema_version = PLANNING_SCHEMA_VERSION

    def __init__(
        self, *, progressive_enabled: bool = False, adaptive_enabled: bool = False
    ) -> None:
        self.workflow_version = (
            ADAPTIVE_WORKFLOW_VERSION
            if adaptive_enabled
            else "3.0.0"
            if progressive_enabled
            else PLANNING_WORKFLOW_VERSION
        )

    def validate_proposal_content(self, content: dict[str, object]) -> dict[str, object]:
        if "risk_replan" in content:
            from app.modules.planning_runs.domain.risk_replanning import validate_content

            return validate_content(content)
        validated = PlanningModelOutput.model_validate(content)
        return cast(dict[str, object], validated.model_dump(mode="json"))

    def validate_proposal_deterministically(
        self,
        content: dict[str, object],
        *,
        active_membership_ids: frozenset[UUID],
    ) -> dict[str, object]:
        if "risk_replan" in content:
            from app.modules.planning_runs.domain.risk_replanning import validate_content

            validate_content(content)
            return {"can_approve": True, "errors": [], "warnings": []}
        validated = PlanningModelOutput.model_validate(content)
        result = verify_plan(
            validated,
            PlanningVerificationContext(),
        )
        return _validation_json(result)


class _DisabledModelGateway:
    async def generate_structured[StructuredOutputT: BaseModel](
        self, request: StructuredModelRequest[StructuredOutputT]
    ) -> StructuredModelResponse[StructuredOutputT]:
        del request
        raise ModelUnavailableError("model provider is disabled")


def _mock_plan(start_date: date = date(2026, 9, 1)) -> dict[str, object]:
    start = start_date.isoformat()
    due = (start_date + timedelta(days=6)).isoformat()
    return {
        "project": {
            "title": "Proposed project",
            "description": "Deterministic Phase 2 acceptance plan",
            "start_date": start,
            "due_date": due,
        },
        "goal": {
            "title": "Proposed goal",
            "description": None,
            "expected_outcomes": ["Manager-reviewed outcome"],
            "target_date": due,
        },
        "milestones": [
            {
                "ref": "m1",
                "title": "Launch readiness",
                "description": "The launch package is reviewed and ready.",
                "due_date": due,
            }
        ],
        "project_weeks": [
            {
                "ref": "w1",
                "week_number": 1,
                "start_date": start,
                "end_date": due,
                "objective": "Prepare and verify the launch package",
            }
        ],
        "tasks": [
            {
                "ref": "t1",
                "project_week_ref": "w1",
                "milestone_ref": "m1",
                "title": "Prepare launch package",
                "description": None,
                "due_date": (start_date + timedelta(days=3)).isoformat(),
                "assignee_membership_id": None,
                "required_skill_labels": ["Project Management"],
                "estimated_effort_hours": 8,
                "acceptance_criteria": ["Launch package is ready for review"],
            },
            {
                "ref": "t2",
                "project_week_ref": "w1",
                "milestone_ref": "m1",
                "title": "Verify launch readiness",
                "description": None,
                "due_date": due,
                "assignee_membership_id": None,
                "required_skill_labels": ["Manual Testing"],
                "estimated_effort_hours": 4,
                "acceptance_criteria": ["Readiness review is recorded"],
            },
        ],
        "dependencies": [{"predecessor_ref": "t1", "successor_ref": "t2"}],
        "assumptions": [
            {
                "description": "The launch scope has been approved.",
                "source": "manager_request",
            }
        ],
    }


class _Phase2MockModelGateway:
    """Deterministic fixtures for both Planning Graph and activated Agent contracts."""

    def __init__(self) -> None:
        fixture = _mock_plan()
        proposal: dict[str, object] = {**fixture, "assumptions": []}
        decision: dict[str, object] = {"question": None, "proposal": proposal}
        self._planning = MockModelGateway(
            fixtures={
                f"planning.{locale}.{mode}": decision
                for locale in ("vi", "en")
                for mode in ("generate", "repair", "revision")
            }
            | {
                f"planning.{locale}.proposal_revision": {
                    "content": fixture,
                    "change_summary": "AI revision",
                }
                for locale in ("vi", "en")
            }
        )

    async def generate_structured[StructuredOutputT: BaseModel](
        self, request: StructuredModelRequest[StructuredOutputT]
    ) -> StructuredModelResponse[StructuredOutputT]:
        if request.invocation_key.endswith(".risk_replan"):
            payload = self._payload(request)
            context = cast(dict[str, Any], payload["context"])
            plan = context["plan"]
            task = next(t for t in plan["tasks"] if t["id"] == context["risk"]["task_id"])
            current = next(w for w in plan["weeks"] if w["id"] == task["project_week_id"])
            target = next(
                (
                    w
                    for w in plan["weeks"]
                    if w["status"] != "COMPLETED" and w["week_number"] > current["week_number"]
                ),
                None,
            )
            if target is None:
                raise ModelUnavailableError("mock weekly replan requires another open week")
            fixture = {
                "task_changes": [
                    {
                        "task_id": task["id"],
                        "project_week_id": target["id"],
                        "due_date": target["end_date"],
                        "estimated_effort_hours": task["estimated_effort_hours"],
                    }
                ],
                "new_tasks": [],
                "change_summary": "Điều chỉnh lịch tuần"
                if ".vi." in request.invocation_key
                else "Revise weekly schedule",
            }
            return await MockModelGateway(
                fixtures={request.invocation_key: fixture}
            ).generate_structured(request)
        if request.invocation_key.startswith("planning.adaptive."):
            from app.modules.planning_runs.adapters.adaptive_mock import adaptive_fixture

            return await MockModelGateway(
                fixtures={request.invocation_key: adaptive_fixture(self._payload(request))},
                model_ref="mock:adaptive-planning-v1",
            ).generate_structured(request)
        if request.invocation_key.startswith("planning.progressive."):
            from app.modules.planning_runs.adapters.progressive_mock import progressive_fixture

            locale = "vi" if ".vi." in request.invocation_key else "en"
            fixture: dict[str, Any] = (
                {
                    "passed": True,
                    "unsupported_claim_paths": [],
                    "constraint_violation_paths": [],
                    "safe_reasons": [],
                }
                if request.invocation_key.endswith(".grounding")
                else progressive_fixture(self._payload(request), locale)
            )
            return await MockModelGateway(
                fixtures={request.invocation_key: fixture}, model_ref="mock:progressive-planning-v1"
            ).generate_structured(request)
        if request.invocation_key.startswith("planning."):
            return await self._generate_legacy_plan(request)
        fixture = self._agent_fixture(request)
        try:
            parsed = request.output_schema.model_validate(fixture)
        except (TypeError, ValidationError, ValueError) as error:
            raise ModelInvalidOutputError("mock fixture failed schema validation") from error
        return StructuredModelResponse(parsed=parsed, model_ref="mock:phase2-assistant-v1")

    async def _generate_legacy_plan[StructuredOutputT: BaseModel](
        self, request: StructuredModelRequest[StructuredOutputT]
    ) -> StructuredModelResponse[StructuredOutputT]:
        fixture: dict[str, object]
        if request.invocation_key.endswith(".intake"):
            payload = self._payload(request)
            locale = "vi" if ".vi." in request.invocation_key else "en"
            dates_by_message = cast(list[list[str]], payload.get("calendar_dates", []))
            dates = {value for message in dates_by_message for value in message}
            known = next(iter(dates)) if len(dates) == 1 else None
            fixture = {
                "question": None if known else start_date_question(locale),
                "start_date": known,
            }
        elif len(request.messages) == 3 and request.messages[1].content.startswith(
            "[TRUSTED_STRUCTURED_CONTEXT]\n"
        ):
            context = cast(
                dict[str, object], json.loads(request.messages[1].content.split("\n", 1)[1])
            )
            start = context.get("confirmed_start_date")
            if not isinstance(start, str):
                return await self._planning.generate_structured(request)
            fixture = {
                "question": None,
                "proposal": {**_mock_plan(date.fromisoformat(start)), "assumptions": []},
            }
        else:
            return await self._planning.generate_structured(request)
        return await MockModelGateway(
            fixtures={request.invocation_key: fixture}
        ).generate_structured(request)

    @staticmethod
    def _payload[StructuredOutputT: BaseModel](
        request: StructuredModelRequest[StructuredOutputT],
    ) -> dict[str, object]:
        if not request.messages:
            return {}
        try:
            value = json.loads(request.messages[-1].content)
        except (json.JSONDecodeError, TypeError):
            return {}
        return cast(dict[str, object], value) if isinstance(value, dict) else {}

    def _agent_fixture[StructuredOutputT: BaseModel](
        self, request: StructuredModelRequest[StructuredOutputT]
    ) -> dict[str, object]:
        key = request.invocation_key
        payload = self._payload(request)
        locale = "vi" if ".vi." in key else "en"
        if key == "retrieve.synthesis.v1":
            sources = cast(list[dict[str, Any]], payload.get("untrusted_sources", []))
            if not sources:
                return dict(claims=[], limitations=[], insufficient_evidence=True)
            if payload.get("public_query") == "public planning invalid summary":
                return dict(
                    claims=[
                        dict(
                            text="Unsupported synthetic claim",
                            evidence_ids=["99999999-9999-4999-8999-999999999999"],
                        )
                    ]
                )
            return dict(
                claims=[
                    dict(
                        text="Hướng dẫn công khai khuyến nghị xem lại mục tiêu và ràng buộc."
                        if payload.get("locale") == "vi"
                        else "The public guide recommends reviewing the goal and constraints.",
                        evidence_ids=[sources[0]["evidence_id"]],
                    )
                ],
                limitations=[],
                insufficient_evidence=False,
            )
        if key.startswith("reporting."):
            data = cast(dict[str, Any], payload["UNTRUSTED_CONTEXT"])
            if key.endswith(".draft"):
                snapshot = data["snapshot"]
                metric_key = (
                    "included_tasks.status.done_count"
                    if "included_tasks.status.done_count" in snapshot["metrics"]
                    else "tasks.status.done_count"
                )
                metric = snapshot["metrics"][metric_key]
                return {
                    "snapshot_id": snapshot["id"],
                    "snapshot_hash": snapshot["snapshot_hash"],
                    "locale": locale,
                    "blocks": [
                        {
                            "id": "done",
                            "kind": "FACT",
                            "section": "progress",
                            "template": "METRIC",
                            "bindings": [
                                {
                                    "metric_key": metric_key,
                                    "unit": metric["unit"],
                                    "period": metric["time_basis"],
                                    "value": metric["value"],
                                }
                            ],
                        }
                    ],
                }
            return {
                "passed": True,
                "safe_codes": [],
                "claim_verdicts": [
                    {
                        "block_id": block["id"],
                        "grounded": True,
                        "quantities_bound": True,
                        "no_unsupported_cause_or_forecast": True,
                        "safe_codes": [],
                    }
                    for block in data["narrative"]["blocks"]
                    if block["kind"] != "FACT"
                ],
            }
        if key.startswith("risk.") and key.endswith(".explain"):
            context = cast(dict[str, Any], payload["context"])
            sources = {s["id"]: s for s in context["permitted_sources"]}
            explanations: list[dict[str, Any]] = []
            for observation in context["observations"][:10]:
                source = sources[observation["source_ids"][0]]
                field, value = next(
                    (k, v)
                    for k, v in source["values"].items()
                    if v is None or isinstance(v, (str, int, float, bool))
                )
                explanations.append(
                    {
                        "text": "Xem lại dữ liệu đã lưu."
                        if locale == "vi"
                        else "Review the recorded facts.",
                        "observation_ids": [observation["id"]],
                        "source_ids": [source["id"]],
                        "assertions": [{"source_id": source["id"], "field": field, "value": value}],
                    }
                )
            question = str(payload.get("question", "")).casefold()
            return {
                "observation_explanations": explanations,
                "limitations": [],
                "recommendations": [],
                "replan_requested": any(
                    word in question
                    for word in ("điều chỉnh kế hoạch", "lập lại kế hoạch", "replan", "revise plan")
                ),
            }
        if key.startswith("daily_update.") and key.endswith(".extract"):
            # Local fixture only; hosted interpretation always goes through the gateway.

            text = str(payload.get("report", ""))
            percentages = re.findall(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*%", text)
            return {
                "reported_percent": percentages[0] if len(percentages) == 1 else None,
                "remaining_hours": None,
                "spent_hours": None,
                "done_text": text,
                "next_steps": "",
                "needs_clarification": len(percentages) != 1,
            }
        if key == "daily_update.claims":
            raw = payload.get("report_lines") or json.loads(request.messages[-1].content)
            if not isinstance(raw, list):
                raise ModelInvalidOutputError("mock claim inventory input invalid")
            lines = cast(list[dict[str, object]], raw)
            return {
                "claims": [
                    {
                        "source_claim_id": line["id"],
                        "text": line["text"],
                        "category": "WORK",
                        "checkability": True,
                    }
                    for line in lines
                ]
            }
        if key == "risk.assess":
            return {
                "score": None,
                "rationale": "Mock provider does not assess real delivery risk.",
                "observations": [],
                "limitations": ["Use a hosted provider for contextual assessment."],
                "recommendations": [],
            }
        if key == "daily_update.compare":
            claims = cast(list[dict[str, object]], payload.get("claims", []))
            return {
                "score": None,
                "rationale": "Mock provider cannot assess original images.",
                "recommendations": [],
                "findings": [
                    {
                        "claim_id": claim["id"],
                        "finding": "UNASSESSABLE",
                        "source_refs": [],
                        "limitation": "Mock provider cannot verify original images.",
                    }
                    for claim in claims
                ],
            }
        if key.startswith("orchestrator.") and key.endswith(".synthesize"):
            return {
                "blocks": [
                    {
                        "kind": "work_evidence",
                        "summary": (
                            "Chỉ hiển thị dữ liệu công việc mà bạn được phép xem."
                            if locale == "vi"
                            else "Only work data you are permitted to view is shown."
                        ),
                        "evidence": cast(list[object], []),
                    }
                ]
            }
        if key.startswith("orchestrator.") and any(
            marker in key for marker in (".plan", ".repair", ".replan.")
        ):
            return self._orchestrator_plan(payload, locale)
        if key.startswith("work_intelligence.") and key.endswith(".plan"):
            return {
                "question_kind": "MY_TASKS",
                "skill_reference": "answer_work_question@1",
                "tool_id": "work.read_my_tasks",
                "tool_input": {
                    "status": None,
                    "due_from": None,
                    "due_to": None,
                    "limit": 20,
                },
                "requested_handoff": None,
            }
        if key.startswith("work_intelligence.") and key.endswith(".synthesize"):
            return {
                "question_kind": "MY_TASKS",
                "claims": [],
                "needs_clarification": False,
                "clarification_question": None,
            }
        if key.startswith("planning_agent.") and key.endswith(".step_plan"):
            return {
                "skill_reference": "create_project_plan@1",
                "tool_id": "planning.manage_run",
                "tool_input": {},
                "requested_handoff": None,
            }
        if key.startswith("planning_agent.") and key.endswith(".adaptive_goal_intake"):
            source = str(payload.get("source_turn", "")).casefold()
            assess = any(token in source for token in ("evaluate", "đánh giá"))
            if assess or any(token in source for token in ("explain", "giải thích")):
                return {
                    "operation": "EXPLAIN",
                    **(
                        {"assess": assess} if "assess" in request.output_schema.model_fields else {}
                    ),
                }
            if any(token in source for token in ("revise", "update", "sửa", "điều chỉnh")):
                return {"operation": "UPDATE_DRAFT"}
            if len(source.split()) >= 4:
                return {"operation": "CREATE"}
            return {"operation": None}
        if key.startswith("planning_agent.") and key.endswith(".assess_plan"):
            return {
                "summary": (
                    "Cần đối chiếu tiêu chí nghiệm thu với bằng chứng thực tế."
                    if locale == "vi"
                    else "Compare the acceptance criteria with actual evidence."
                )
            }
        raise ModelUnavailableError("model fixture unavailable")

    @staticmethod
    def _orchestrator_plan(payload: dict[str, object], locale: str) -> dict[str, object]:
        message = str(payload.get("message", "")).casefold()
        raw_catalog = payload.get("specialist_catalog", [])
        catalog = cast(list[object], raw_catalog) if isinstance(raw_catalog, list) else []

        def is_planning_entry(item: object) -> bool:
            if not isinstance(item, dict):
                return False
            entry = cast(dict[str, object], item)
            capabilities = entry.get("capabilities")
            return (
                entry.get("agent_id") == "planning"
                and isinstance(capabilities, list)
                and "planning.create" in cast(list[object], capabilities)
            )

        original = str(payload.get("message", ""))
        match = re.search(r"(?:search public web for |tìm trên web về )(.+)", original, re.I)
        web_enabled = any(
            isinstance(item, dict) and cast(dict[str, object], item).get("agent_id") == "retrieve"
            for item in catalog
        )
        if match is not None and web_enabled:
            query = match.group(1).strip()
            planning_suffix = re.search(
                r" (?:then create a plan for a workshop|rồi tạo kế hoạch cho hội thảo)$",
                query,
                re.I,
            )
            research_and_plan = planning_suffix is not None
            if planning_suffix is not None:
                query = query[: planning_suffix.start()]
            start = original.index(query, match.start())
            return dict(
                objectives=["Public web research"],
                planning_intent="START_NEW" if research_and_plan else None,
                response_language=locale,
                steps=[
                    dict(
                        step_id="retrieve-1",
                        target_agent_id="retrieve",
                        target_agent_version="1.0.0",
                        capability="retrieval.search_web",
                        objective="Public web research",
                        mode="READ_ONLY",
                        typed_input=dict(
                            search_queries=[query],
                            message_spans=[dict(start=start, end=start + len(query), text=query)],
                            requirements=[
                                dict(requirement_id="topic", description="Public guidance")
                            ],
                            source_mode="WEB",
                            answer_mode="EVIDENCE_ONLY" if research_and_plan else "SUMMARY",
                        ),
                    ),
                    *(
                        [
                            dict(
                                step_id="create-plan",
                                target_agent_id="planning",
                                target_agent_version="1.0.0",
                                capability="planning.create",
                                objective="Create a workshop plan using verified evidence",
                                mode="PROPOSAL",
                                typed_input={},
                                depends_on=["retrieve-1"],
                            )
                        ]
                        if research_and_plan
                        else []
                    ),
                ],
            )

        if any(
            signal in message
            for signal in (
                "report",
                "báo cáo",
                "project status",
                "trạng thái dự án",
                "dự án này",
                "cần chú ý",
            )
        ):
            original = str(payload.get("message", ""))
            refs = re.findall(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                original,
            )
            quoted = re.findall(r'["“]([^"”]+)["”]', original)
            reference = refs[0] if refs else quoted[0] if quoted else ""
            if not reference:
                match = re.search(
                    r"(?:for (?:the )?(?:project )?|cho (?:dự án |project )?|"
                    r"project status (?:for )?|trạng thái dự án )(.+?)(?:[?.!]?$)",
                    original,
                    re.IGNORECASE,
                )
                reference = match.group(1).strip() if match else "unspecified"
            create = any(
                x in message for x in ("create", "generate", "prepare", "tạo", "lập")
            ) and any(x in message for x in ("report", "báo cáo"))
            capability = "reporting.prepare_report" if create else "reporting.explain_snapshot"
            available = any(
                isinstance(x, dict) and cast(dict[str, object], x).get("agent_id") == "reporting"
                for x in catalog
            )
            return {
                "objectives": [original],
                "steps": [
                    {
                        "step_id": "reporting",
                        "target_agent_id": "reporting",
                        "target_agent_version": "1.0.0",
                        "capability": capability,
                        "objective": original,
                        "typed_input": {
                            "operation": "PREPARE_REPORT" if create else "EXPLAIN_STATUS",
                            "project_reference": reference,
                            "kind": "WEEKLY"
                            if any(x in message for x in ("week", "tuần"))
                            else "DAILY",
                            "relative_period": "PREVIOUS"
                            if any(
                                x in message
                                for x in ("last week", "tuần trước", "yesterday", "hôm qua")
                            )
                            else "CURRENT",
                            "locale": locale,
                        },
                        "mode": "PROPOSAL" if create else "READ_ONLY",
                    }
                ]
                if available
                else [],
                "unavailable_capabilities": [] if available else [capability],
                "response_language": locale,
            }
        planning_available = any(is_planning_entry(item) for item in catalog)
        if any(
            signal in message
            for signal in ("risk", "rủi ro", "blocker", "bằng chứng", "progress", "tiến độ")
        ):
            references = re.findall(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", message
            )
            quoted = re.findall(r'["“]([^"”]+)["”]', message)
            reference = references[0] if references else quoted[0] if quoted else ""
            if reference:
                return {
                    "objectives": [message],
                    "steps": [
                        {
                            "step_id": "risk",
                            "target_agent_id": "risk",
                            "target_agent_version": "1.0.0",
                            "capability": "risk.explain",
                            "objective": message,
                            "typed_input": {
                                "task_reference": reference,
                                "locale": locale,
                                "question": message,
                            },
                            "depends_on": [],
                            "mode": "READ_ONLY",
                        }
                    ],
                    "unavailable_capabilities": [],
                    "response_language": locale,
                }

        def is_assignment_entry(item: object) -> bool:
            if not isinstance(item, dict):
                return False
            entry = cast(dict[str, object], item)
            capabilities = entry.get("capabilities")
            return (
                entry.get("agent_id") == "assignment"
                and isinstance(capabilities, list)
                and "assignment.recommend_team" in cast(list[object], capabilities)
            )

        active = payload.get("active_planning")
        if (
            isinstance(active, dict)
            and cast(dict[str, object], active).get("workflow_version") == "3.0.0"
            and not any(
                signal in message
                for signal in ("kế hoạch khác", "another plan", "new plan", "plan khác")
            )
            and not any(
                signal in message for signal in ("report", "báo cáo", "my tasks", "việc của tôi")
            )
        ):
            return {
                "objectives": [message or "Refine planning draft"],
                "planning_intent": "CONTINUE_DRAFT",
                "steps": [
                    {
                        "step_id": "continue_plan",
                        "target_agent_id": "planning",
                        "target_agent_version": "1.0.0",
                        "capability": "planning.resume",
                        "objective": message or "Refine draft",
                        "typed_input": {},
                        "depends_on": [],
                        "mode": "PROPOSAL",
                    }
                ],
                "unavailable_capabilities": [],
                "response_language": locale,
            }
        assignment_available = any(is_assignment_entry(item) for item in catalog)
        asks_for_team = any(signal in message for signal in ("project", "dự án")) and any(
            signal in message for signal in ("team", "đội ngũ", "nhóm", "nhân sự")
        )
        asks_for_planning = any(
            signal in message
            for signal in (
                "plan",
                "planning",
                "proposal",
                "project plan",
                "kế hoạch",
                "lập kế hoạch",
                "dự án",
            )
        )
        from app.modules.planning_runs.adapters.progressive_mock import (
            mock_missing_goal_question,
            mock_missing_planning_goal,
        )

        recent = payload.get("recent_messages", [])
        prior_users = [
            str(item.get("text", ""))
            for item in cast(list[dict[str, object]], recent)
            if item.get("role") == "USER"
        ]
        if len(prior_users) >= 2 and mock_missing_planning_goal(prior_users[-2]):
            asks_for_planning = asks_for_planning or any(
                word in message
                for word in (
                    "khóa học",
                    "course",
                    "hội thảo",
                    "workshop",
                    "tuyển dụng",
                    "recruitment",
                )
            )
        if asks_for_planning and not planning_available:
            return {
                "objectives": [message or "planning request"],
                "steps": [],
                "unavailable_capabilities": ["planning.create"],
                "response_language": locale,
            }
        if asks_for_planning:
            if active is None and mock_missing_planning_goal(message):
                return {
                    "objectives": [message],
                    "goal_question": {"question": mock_missing_goal_question(locale)},
                    "steps": [],
                    "response_language": locale,
                }
            steps: list[dict[str, object]] = [
                {
                    "step_id": "create_plan",
                    "target_agent_id": "planning",
                    "target_agent_version": "1.0.0",
                    "capability": "planning.create",
                    "objective": message or "create a Project plan",
                    "typed_input": {},
                    "depends_on": [],
                    "mode": "PROPOSAL",
                }
            ]
            if asks_for_team and assignment_available:
                steps.append(
                    {
                        "step_id": "recommend_team",
                        "target_agent_id": "assignment",
                        "target_agent_version": "1.0.0",
                        "capability": "assignment.recommend_team",
                        "objective": "Recommend a Project Team after Project approval",
                        "typed_input": {},
                        "depends_on": ["create_plan"],
                        "mode": "PROPOSAL",
                    }
                )
            return {
                "objectives": [message or "create a Project plan"],
                "recommend_team_after_project": asks_for_team and assignment_available,
                "steps": steps,
                "unavailable_capabilities": [],
                "response_language": locale,
            }
        return {
            "objectives": [message or "read permitted work"],
            "steps": [
                {
                    "step_id": "read_my_tasks",
                    "target_agent_id": "work_intelligence",
                    "target_agent_version": "1.0.0",
                    "capability": "work.read_my_tasks",
                    "objective": message or "read permitted work",
                    "typed_input": {
                        "question": message or "What are my current tasks?",
                        "locale": locale,
                        "requested_kind": "MY_TASKS",
                        "entity_reference": None,
                    },
                    "depends_on": [],
                    "mode": "READ_ONLY",
                }
            ],
            "unavailable_capabilities": [],
            "response_language": locale,
        }


def build_model_gateway(settings: Settings) -> ModelGateway:
    provider = settings.ai_provider
    api_key = settings.main_model_api_key
    if provider in ("openai", "openrouter") and api_key is not None:
        return StructuredOutputGateway(
            model_name=settings.ai_model,
            api_key=api_key,
            provider=provider,
            openrouter_endpoint=settings.openrouter_endpoint,
        )
    if settings.ai_provider == "mock":
        return _Phase2MockModelGateway()
    return _DisabledModelGateway()


class CurrentActorResolver(Protocol):
    async def resolve(
        self, *, organization_id: UUID, membership_id: UUID
    ) -> AuthenticatedActor | None: ...


type PlanningTransactionFactory = Callable[[AuthenticatedActor | UUID], PlanningRunTransaction]


class WorkflowRecordingModelGateway:
    """Record allowlisted invocation metadata after a transaction-free model call."""

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        transaction_factory: PlanningTransactionFactory,
        organization_id: UUID,
        workflow_run_id: UUID,
        context_guard: Callable[[], Awaitable[object]] | None = None,
    ) -> None:
        self._gateway = gateway
        self._transactions = transaction_factory
        self._organization_id = organization_id
        self._run_id = workflow_run_id
        self._context_guard = context_guard

    async def generate_structured[StructuredOutputT: BaseModel](
        self, request: StructuredModelRequest[StructuredOutputT]
    ) -> StructuredModelResponse[StructuredOutputT]:
        if self._context_guard is not None:
            await self._context_guard()
        async with self._transactions(self._organization_id) as transaction:
            await transaction.repository.assert_execution_context(
                organization_id=self._organization_id, run_id=self._run_id
            )
        started = monotonic()
        status = "SUCCESS"
        model_ref = "unavailable"
        try:
            response = await self._gateway.generate_structured(request)
            model_ref = response.model_ref
            if self._context_guard is not None:
                await self._context_guard()
        except Exception:
            status = "FAILED"
            model_ref = "unavailable"
            raise
        finally:
            provider, _, model_name = model_ref.partition(":")
            async with self._transactions(self._organization_id) as transaction:
                await transaction.repository.assert_execution_context(
                    organization_id=self._organization_id, run_id=self._run_id
                )
                await transaction.repository.record_model_invocation(
                    invocation=ModelInvocation(
                        id=uuid4(),
                        organization_id=self._organization_id,
                        workflow_run_id=self._run_id,
                        provider=provider or "unknown",
                        model_name=model_name or model_ref,
                        prompt_version=request.invocation_key,
                        schema_version=(
                            "planning-draft.v1"
                            if request.invocation_key.startswith("planning.progressive.")
                            else "planning-draft.v2"
                            if request.invocation_key.startswith("planning.adaptive.")
                            else "planning-generation-decision.v1"
                            if request.output_schema is PlanningGenerationDecision
                            else PLANNING_SCHEMA_VERSION
                        ),
                        invocation_key=request.invocation_key,
                        duration_ms=max(0, int((monotonic() - started) * 1000)),
                        status=status,
                    )
                )
                await transaction.commit()
        return response


class _PlanningContextAdapter:
    def __init__(
        self,
        transaction_factory: PlanningTransactionFactory,
        run: WorkflowRun,
        retrieval_context: PlanningRetrievalContext | None = None,
        actor: AuthenticatedActor | None = None,
    ) -> None:
        self._transactions = transaction_factory
        self._run = run
        self._retrieval_context, self._actor = retrieval_context, actor

    async def load_permitted_context(
        self, request: PlanningContextRequest
    ) -> PermittedPlanningContext:
        if (
            request.organization_id != self._run.organization_id
            or request.run_id != self._run.id
            or request.actor_membership_id != self._run.requested_by_membership_id
        ):
            raise PermissionError("planning context scope mismatch")
        facts = (
            await self._retrieval_context.load(self._actor, self._run.id)
            if self._retrieval_context is not None and self._actor is not None
            else {}
        )
        return PermittedPlanningContext(
            reference_ids=tuple(
                f"web:{source['evidence_id']}:{source['fingerprint']}"
                for source in facts.get("untrusted_web_evidence", [])
            ),
            required_questions=(),
            structured_facts=facts,
        )


class _PlanningPersistenceAdapter:
    def __init__(
        self,
        transaction_factory: PlanningTransactionFactory,
        actor: AuthenticatedActor,
        execution_version: int | None = None,
    ) -> None:
        self._transactions = transaction_factory
        self._actor = actor
        self._execution_version = execution_version

    async def _guard_write(self, transaction: PlanningRunTransaction, run_id: UUID) -> None:
        if self._execution_version is None:
            return
        run = await transaction.repository.get_workflow_run(
            actor=self._actor, run_id=run_id, for_update=True
        )
        if (
            run is None
            or run.version != self._execution_version
            or run.status is not WorkflowRunStatus.RUNNING
            or run.error_message == "CONTEXT_EXPIRED"
        ):
            raise RuntimeError("PLANNING_EXECUTION_SUPERSEDED")

    async def save_checkpoint(self, checkpoint: PlanningCheckpoint) -> None:
        if checkpoint.node == "await_manager_input":
            return  # The handler commits the question, checkpoint, and status together.
        async with self._transactions(self._actor) as transaction:
            await self._guard_write(transaction, checkpoint.run_id)
            latest = await transaction.repository.get_latest_checkpoint(
                actor=self._actor, run_id=checkpoint.run_id
            )
            state = {**checkpoint.state, "_persistence_key": checkpoint.idempotency_key}
            if latest is None or latest.state.get("_persistence_key") != checkpoint.idempotency_key:
                await transaction.repository.save_checkpoint(
                    checkpoint=WorkflowCheckpoint(
                        id=uuid4(),
                        organization_id=checkpoint.organization_id,
                        workflow_run_id=checkpoint.run_id,
                        node=checkpoint.node,
                        sequence=1 if latest is None else latest.sequence + 1,
                        state=state,
                    )
                )
            await transaction.commit()

    async def append_progress(self, event: PlanningProgressEvent) -> None:
        if event.stage == "NEEDS_INPUT":
            # The handler publishes the question once the workflow is ready to accept an answer.
            return
        payload = {**event.public_payload, "stage": event.stage}
        async with self._transactions(self._actor) as transaction:
            await self._guard_write(transaction, event.run_id)
            existing = await transaction.repository.list_events(
                actor=self._actor, run_id=event.run_id
            )
            event_type = f"workflow.{event.stage.casefold()}"
            if not (
                existing
                and existing[-1].event_type == event_type
                and existing[-1].public_payload == payload
            ):
                await transaction.repository.append_event(
                    event=WorkflowEvent(
                        id=uuid4(),
                        organization_id=event.organization_id,
                        workflow_run_id=event.run_id,
                        sequence=0,
                        event_type=event_type,
                        public_payload=payload,
                    )
                )
            await transaction.commit()

    async def persist_proposal(self, draft: PlanningProposalDraft) -> PersistedProposalReference:
        async with self._transactions(self._actor) as transaction:
            await self._guard_write(transaction, draft.run_id)
            existing = await transaction.repository.get_proposal_by_run_id(
                actor=self._actor, run_id=draft.run_id
            )
            if existing is not None:
                await transaction.commit()
                return PersistedProposalReference(
                    proposal_id=existing.id,
                    version=existing.current_version_number,
                )
            proposal = Proposal.create(
                organization_id=draft.organization_id,
                workflow_run_id=draft.run_id,
            )
            validation = _validation_json(draft.validation)
            version = ProposalVersion(
                id=uuid4(),
                organization_id=draft.organization_id,
                proposal_id=proposal.id,
                version_number=1,
                created_by_membership_id=draft.actor_membership_id,
                content=cast(dict[str, object], draft.content.model_dump(mode="json")),
                assumptions=[item.model_dump(mode="json") for item in draft.content.assumptions],
                field_provenance={"default": "AI_PROPOSED"},
                validation_result=validation,
                source_reference_snapshot=[
                    {"reference_id": value} for value in draft.context_reference_ids
                ],
                workflow_version=draft.workflow_version,
                prompt_version=draft.prompt_version,
                schema_version=draft.schema_version,
                model_reference=draft.model_reference,
                verifier_version=draft.verifier_version,
                creator_type="AI_SYSTEM",
            )
            await transaction.repository.create_proposal(proposal=proposal, initial_version=version)
            ready_proposal = await transaction.repository.complete_proposal_revalidation(
                actor=self._actor,
                proposal_id=proposal.id,
                version_number=1,
                validation_result=validation,
                request_id=f"workflow-run:{draft.run_id}",
            )
            await transaction.repository.append_event(
                event=WorkflowEvent(
                    id=uuid4(),
                    organization_id=draft.organization_id,
                    workflow_run_id=draft.run_id,
                    sequence=0,
                    event_type=(
                        "proposal.ready"
                        if ready_proposal.status is ProposalStatus.READY_FOR_DECISION
                        else "proposal.validation_failed"
                    ),
                    public_payload={
                        "proposal_id": str(ready_proposal.id),
                        "version": ready_proposal.current_version_number,
                        "approval_id": (
                            str(ready_proposal.approval_id)
                            if ready_proposal.approval_id is not None
                            else None
                        ),
                        "can_approve": draft.validation.can_approve,
                        "error_codes": [item.code for item in draft.validation.errors],
                    },
                )
            )
            await transaction.commit()
            return PersistedProposalReference(
                proposal_id=ready_proposal.id,
                version=ready_proposal.current_version_number,
            )


class _RevisionOnlyPersistenceAdapter:
    """Fail closed if the revision-only graph tries any persistence callback."""

    async def save_checkpoint(self, checkpoint: PlanningCheckpoint) -> None:
        del checkpoint
        raise RuntimeError("AI_REVISION_PERSISTENCE_FORBIDDEN")

    async def append_progress(self, event: PlanningProgressEvent) -> None:
        del event
        raise RuntimeError("AI_REVISION_PERSISTENCE_FORBIDDEN")

    async def persist_proposal(self, draft: PlanningProposalDraft) -> PersistedProposalReference:
        del draft
        raise RuntimeError("AI_REVISION_PERSISTENCE_FORBIDDEN")


class PlanningJobHandler:
    """Execute only bounded Task 7 start/resume instructions."""

    def __init__(
        self,
        settings: Settings,
        transaction_factory: PlanningTransactionFactory,
        actor_resolver: CurrentActorResolver,
        trace_adapter: LangSmithTraceAdapter | None = None,
        retrieval_context: PlanningRetrievalContext | None = None,
    ) -> None:
        self._retrieval_context = retrieval_context
        self._settings = settings
        self._transactions = transaction_factory
        self._actors = actor_resolver
        self._trace_adapter = trace_adapter

    async def __call__(self, *, job: WorkflowJob, worker_id: str) -> None:
        async with self._transactions(job.organization_id) as transaction:
            run = await transaction.repository.get_workflow_run_by_scope(
                organization_id=job.organization_id,
                run_id=job.workflow_run_id,
            )
            await transaction.commit()
        if run is None:
            raise RuntimeError("WORKFLOW_RUN_UNAVAILABLE")
        actor = await self._actors.resolve(
            organization_id=run.organization_id,
            membership_id=run.requested_by_membership_id,
        )
        if actor is None or actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            raise RuntimeError("ACTOR_CONTEXT_UNAVAILABLE")
        if run.workflow_version == ADAPTIVE_WORKFLOW_VERSION:
            from app.modules.planning_runs.adapters.adaptive_runtime import execute_adaptive_job

            await execute_adaptive_job(
                settings=self._settings,
                transactions=self._transactions,
                actor=actor,
                run=run,
                job=job,
                worker_id=worker_id,
            )
            return
        if run.workflow_version == "3.0.0":
            from app.modules.planning_runs.adapters.progressive_runtime import (
                execute_progressive_job,
            )

            await execute_progressive_job(
                settings=self._settings,
                retrieval_context=self._retrieval_context,
                transactions=self._transactions,
                actor=actor,
                run=run,
                job=job,
            )
            return

        if run.workflow_version not in {"1.0.0", PLANNING_WORKFLOW_VERSION}:
            raise RuntimeError("UNSUPPORTED_PLANNING_WORKFLOW_VERSION")
        # A start job only owns the initial QUEUED version and its RUNNING successor.
        if job.job_type == "planning.start" and (
            run.status not in {WorkflowRunStatus.QUEUED, WorkflowRunStatus.RUNNING}
            or run.version > 2
        ):
            return
        if job.job_type == "planning.resume":
            expected_version = job.payload.get("workflow_run_version", run.version)
            if run.status is not WorkflowRunStatus.RUNNING or expected_version != run.version:
                return
        if job.attempt_count > 1 and run.status is WorkflowRunStatus.RUNNING:
            async with self._transactions(actor) as transaction:
                proposal = await transaction.repository.get_proposal_by_run_id(
                    actor=actor, run_id=run.id
                )
                if proposal is not None:
                    await transaction.repository.update_workflow_run(
                        actor=actor, run=run.mark_waiting_for_decision()
                    )
                    await transaction.commit()
                    return
        if job.job_type == "planning.start" and run.status is WorkflowRunStatus.QUEUED:
            async with self._transactions(actor) as transaction:
                run = await transaction.repository.update_workflow_run(
                    actor=actor, run=run.mark_running()
                )
                await transaction.commit()

        guard_run_id = run.id

        async def guard_retrieval() -> object:
            return (
                await self._retrieval_context.load(actor, guard_run_id)
                if self._retrieval_context
                else {}
            )

        gateway = WorkflowRecordingModelGateway(
            gateway=BudgetedToolLoopGateway(build_model_gateway(self._settings)),
            transaction_factory=self._transactions,
            organization_id=run.organization_id,
            workflow_run_id=run.id,
            context_guard=guard_retrieval if self._retrieval_context else None,
        )
        graph = PlanningGraph(
            model_gateway=gateway,
            context_port=_PlanningContextAdapter(
                self._transactions, run, self._retrieval_context, actor
            ),
            persistence_port=_PlanningPersistenceAdapter(self._transactions, actor, run.version),
            trace_port=self._trace_adapter,
        )
        result: PlanningGraphResult
        message_date = job.created_at.astimezone(ZoneInfo(self._settings.reporting_timezone)).date()
        if job.job_type == "planning.start":
            result = await graph.run(
                create_planning_state(
                    run_id=run.id,
                    organization_id=run.organization_id,
                    actor_membership_id=run.requested_by_membership_id,
                    actor_role=actor.role.value,
                    locale=cast(PlanningLocale, str(job.payload.get("locale", "en"))),
                    user_brief=run.input_goal_text,
                    brief_date=message_date,
                )
            )
        elif job.job_type == "planning.resume":
            sequence = job.payload.get("checkpoint_sequence")
            if type(sequence) is not int or sequence < 1:
                raise RuntimeError("manager-input checkpoint is unavailable")
            async with self._transactions(actor) as transaction:
                checkpoint = await transaction.repository.get_latest_checkpoint(
                    actor=actor, run_id=run.id, at_or_before_sequence=sequence
                )
                await transaction.commit()
            if (
                checkpoint is None
                or checkpoint.sequence != sequence
                or checkpoint.node != "await_manager_input"
            ):
                raise RuntimeError("manager-input checkpoint is unavailable")
            result = await graph.resume_from_checkpoint(
                checkpoint.state,
                str(job.payload.get("manager_message", "")),
                answered_on=message_date,
            )
        else:
            raise RuntimeError("unsupported planning job type")
        await self._apply_result(actor, run, result)

    async def _apply_result(
        self,
        actor: AuthenticatedActor,
        run: WorkflowRun,
        result: PlanningGraphResult,
    ) -> None:
        failure_code: str | None = None
        if result.interrupt is not None and result.interrupt.kind == "MANAGER_INPUT_REQUIRED":
            updated = run.mark_needs_input()
        elif result.interrupt is not None and result.interrupt.kind == "MANAGER_DECISION_REQUIRED":
            updated = run.mark_waiting_for_decision()
        elif result.state["stage"] in {"MANUAL_FALLBACK", "UNSUPPORTED", "FORBIDDEN"}:
            failure_code = "AI_WORKFLOW_UNAVAILABLE"
            updated = run.mark_failed(failure_code)
        else:
            return
        async with self._transactions(actor) as transaction:
            if updated.status is WorkflowRunStatus.NEEDS_INPUT:
                current = await transaction.repository.get_workflow_run(
                    actor=actor, run_id=run.id, for_update=True
                )
                if current is None or current.version != run.version:
                    return
                if await transaction.repository.get_proposal_by_run_id(actor=actor, run_id=run.id):
                    updated = run.mark_waiting_for_decision()
            await transaction.repository.update_workflow_run(actor=actor, run=updated)
            if updated.status is WorkflowRunStatus.NEEDS_INPUT and result.interrupt is not None:
                latest = await transaction.repository.get_latest_checkpoint(
                    actor=actor, run_id=run.id
                )
                await transaction.repository.save_checkpoint(
                    checkpoint=WorkflowCheckpoint(
                        id=uuid4(),
                        organization_id=run.organization_id,
                        workflow_run_id=run.id,
                        node="await_manager_input",
                        sequence=latest.sequence + 1 if latest else 1,
                        state=checkpoint_state(result.state),
                    )
                )
                await transaction.repository.append_event(
                    actor=actor,
                    run_id=run.id,
                    event_type="workflow.needs_input",
                    public_payload={
                        "question": result.interrupt.payload["question"],
                        "workflow_run_version": updated.version,
                    },
                )
            elif failure_code is not None:
                await transaction.repository.append_event(
                    actor=actor,
                    run_id=run.id,
                    event_type="workflow.failed",
                    public_payload={
                        "safe_error_code": failure_code,
                        "stage": result.state["stage"],
                    },
                )
            await transaction.commit()


class ProposalRevalidationJobHandler:
    """Deterministically validate the edited immutable version without applying it."""

    def __init__(
        self,
        transaction_factory: PlanningTransactionFactory,
        actor_resolver: CurrentActorResolver,
    ) -> None:
        self._transactions = transaction_factory
        self._actors = actor_resolver

    async def __call__(self, *, job: WorkflowJob, worker_id: str) -> None:
        del worker_id
        proposal_id = UUID(str(job.payload.get("proposal_id", "")))
        version_number = int(job.payload.get("proposal_version", 0))
        async with self._transactions(job.organization_id) as transaction:
            run = await transaction.repository.get_workflow_run_by_scope(
                organization_id=job.organization_id,
                run_id=job.workflow_run_id,
            )
            creator_id = await transaction.repository.get_proposal_version_creator_by_scope(
                organization_id=job.organization_id,
                proposal_id=proposal_id,
                version_number=version_number,
            )
            await transaction.commit()
        if run is None:
            raise RuntimeError("WORKFLOW_RUN_UNAVAILABLE")
        if creator_id is None:
            raise RuntimeError("PROPOSAL_VERSION_UNAVAILABLE")
        actor = await self._actors.resolve(
            organization_id=job.organization_id, membership_id=creator_id
        )
        if actor is None or actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            raise RuntimeError("ACTOR_CONTEXT_UNAVAILABLE")
        async with self._transactions(actor) as transaction:
            version = await transaction.repository.get_proposal_version(
                actor=actor,
                proposal_id=proposal_id,
                version_number=version_number,
            )
            if version is None:
                raise RuntimeError("PROPOSAL_VERSION_UNAVAILABLE")
            if "risk_replan" in version.content:
                await transaction.repository.verify_risk_plan_content(
                    actor=actor, run_id=run.id, content=version.content
                )
            public_validation = PlanningAIRuntime().validate_proposal_deterministically(
                version.content, active_membership_ids=frozenset()
            )
            await transaction.repository.append_event(
                event=WorkflowEvent(
                    id=uuid4(),
                    organization_id=job.organization_id,
                    workflow_run_id=job.workflow_run_id,
                    sequence=0,
                    event_type="proposal.validating",
                    public_payload={
                        "proposal_id": str(job.payload.get("proposal_id", "")),
                        "version": int(job.payload.get("proposal_version", 0)),
                    },
                    created_at=datetime.now(UTC),
                )
            )
            proposal = await transaction.repository.complete_proposal_revalidation(
                actor=actor,
                proposal_id=proposal_id,
                version_number=version_number,
                validation_result=public_validation,
                request_id=f"workflow-job:{job.id}",
            )
            await transaction.repository.append_event(
                event=WorkflowEvent(
                    id=uuid4(),
                    organization_id=job.organization_id,
                    workflow_run_id=job.workflow_run_id,
                    sequence=0,
                    event_type=(
                        "proposal.ready"
                        if proposal.status.value == "READY_FOR_DECISION"
                        else "proposal.validation_failed"
                    ),
                    public_payload={
                        "proposal_id": str(proposal_id),
                        "version": version_number,
                        "approval_id": (
                            str(proposal.approval_id) if proposal.approval_id is not None else None
                        ),
                        "can_approve": bool(public_validation["can_approve"]),
                        "error_codes": [
                            str(item["code"])
                            for item in cast(list[dict[str, object]], public_validation["errors"])
                        ],
                    },
                )
            )
            await transaction.commit()


class ProposalAIRevisionJobHandler:
    """Generate outside a transaction, then append once behind locked predicates."""

    def __init__(
        self,
        *,
        transaction_factory: PlanningTransactionFactory,
        actor_resolver: CurrentActorResolver,
        graph_factory: Callable[[WorkflowRun], PlanningGraph],
        runtime: PlanningRuntimePort,
    ) -> None:
        self._transactions = transaction_factory
        self._actors = actor_resolver
        self._graphs = graph_factory
        self._runtime = runtime

    async def __call__(self, *, job: WorkflowJob, worker_id: str) -> None:
        del worker_id
        try:
            proposal_id = UUID(str(job.payload["proposal_id"]))
            base_version = int(job.payload["base_version"])
            requester_id = UUID(str(job.payload["requester_membership_id"]))
            instruction = str(job.payload["instruction"])
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError("AI_REVISION_PAYLOAD_INVALID") from error
        actor = await self._actors.resolve(
            organization_id=job.organization_id,
            membership_id=requester_id,
        )
        if actor is None or actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            raise RuntimeError("ACTOR_CONTEXT_UNAVAILABLE")
        async with self._transactions(actor) as transaction:
            preflight = await transaction.repository.get_ai_revision_preflight(
                actor=actor,
                proposal_id=proposal_id,
                base_version=base_version,
            )
            await transaction.commit()
        if preflight is None or preflight.run.id != job.workflow_run_id:
            return
        try:
            context = PermittedPlanningContext(
                reference_ids=tuple(
                    str(item.get("reference_id", ""))
                    for item in preflight.version.source_reference_snapshot
                ),
                required_questions=(),
                structured_facts={"proposal_version": base_version},
            )
            revision = await self._graphs(preflight.run).generate_revision(
                base=PlanningRevisionBase(
                    proposal_id=proposal_id,
                    version=base_version,
                    locale=cast(PlanningLocale, preflight.locale),
                    content=PlanningModelOutput.model_validate(preflight.version.content),
                ),
                instruction=instruction,
                context=context,
            )
        except Exception:
            if job.attempt_count >= job.max_attempts:
                async with self._transactions(actor) as transaction:
                    await transaction.repository.append_event(
                        actor=actor,
                        run_id=job.workflow_run_id,
                        event_type="proposal.revision_failed",
                        public_payload={
                            "proposal_id": str(proposal_id),
                            "base_version": base_version,
                            "safe_error_code": "AI_REVISION_MODEL_FAILED",
                            "manual_fallback": "PROJECT_TASK_EDITOR",
                        },
                    )
                    await transaction.commit()
            raise RuntimeError("AI_REVISION_MODEL_FAILED") from None

        current_actor = await self._actors.resolve(
            organization_id=job.organization_id,
            membership_id=requester_id,
        )
        if current_actor is None or current_actor.role not in {
            MembershipRole.ADMIN,
            MembershipRole.MANAGER,
        }:
            raise RuntimeError("ACTOR_CONTEXT_UNAVAILABLE")
        content = cast(dict[str, object], revision.content.model_dump(mode="json"))
        async with self._transactions(current_actor) as transaction:
            validation = self._runtime.validate_proposal_deterministically(
                content,
                active_membership_ids=frozenset(),
            )
            appended = await transaction.repository.finalize_ai_revision_mutation(
                actor=current_actor,
                proposal_id=proposal_id,
                base_version=base_version,
                content=content,
                change_summary=revision.change_summary,
                model_reference=revision.model_reference,
                validation_result=validation,
                request_id=f"workflow-job:{job.id}",
                idempotency_key=f"proposal-ai-revise:{job.id}",
            )
            if appended is None:
                await transaction.repository.append_event(
                    actor=current_actor,
                    run_id=job.workflow_run_id,
                    event_type="proposal.revision_stale",
                    public_payload={
                        "proposal_id": str(proposal_id),
                        "base_version": base_version,
                        "safe_error_code": "PROPOSAL_REVISION_STALE",
                    },
                )
            await transaction.commit()


class PlanningFinalizationJobHandler:
    """Finalize a committed Manager decision without invoking the model."""

    def __init__(
        self,
        transaction_factory: PlanningTransactionFactory,
        actor_resolver: CurrentActorResolver,
    ) -> None:
        self._transactions = transaction_factory
        self._actors = actor_resolver

    async def __call__(self, *, job: WorkflowJob, worker_id: str) -> None:
        del worker_id
        try:
            approval_id = UUID(str(job.payload["approval_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError("FINALIZATION_PAYLOAD_INVALID") from error
        async with self._transactions(job.organization_id) as scope_transaction:
            run = await scope_transaction.repository.get_workflow_run_by_scope(
                organization_id=job.organization_id,
                run_id=job.workflow_run_id,
            )
            decider_id = await scope_transaction.repository.get_approval_decider_by_scope(
                organization_id=job.organization_id, approval_id=approval_id
            )
            await scope_transaction.commit()
        if run is None:
            raise RuntimeError("WORKFLOW_RUN_UNAVAILABLE")
        if run.status is WorkflowRunStatus.COMPLETED:
            return
        if run.status is not WorkflowRunStatus.WAITING_FOR_DECISION:
            raise RuntimeError("WORKFLOW_RUN_NOT_WAITING_FOR_DECISION")
        if decider_id is None:
            raise RuntimeError("APPROVAL_DECIDER_UNAVAILABLE")
        actor = await self._actors.resolve(
            organization_id=job.organization_id, membership_id=decider_id
        )
        if actor is None:
            raise RuntimeError("ACTOR_CONTEXT_UNAVAILABLE")
        try:
            proposal_id = UUID(str(job.payload["proposal_id"]))
            proposal_version = int(job.payload["proposal_version"])
            checkpoint_sequence = int(job.payload["checkpoint_sequence"])
            decision = str(job.payload["decision"])
            project_id = (
                UUID(str(job.payload["project_id"]))
                if job.payload.get("project_id") is not None
                else None
            )
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError("FINALIZATION_PAYLOAD_INVALID") from error
        async with self._transactions(actor) as transaction:
            approval = await transaction.repository.get_approval(
                actor=actor,
                approval_id=approval_id,
            )
            proposal = await transaction.repository.get_proposal(
                actor=actor,
                proposal_id=proposal_id,
            )
            checkpoint = await transaction.repository.get_latest_checkpoint(
                actor=actor,
                run_id=run.id,
                include_state=False,
            )
            expected = {
                "APPROVE": (ApprovalStatus.APPROVED, ProposalStatus.APPROVED),
                "REJECT": (ApprovalStatus.REJECTED, ProposalStatus.REJECTED),
            }.get(decision)
            if (
                approval is None
                or proposal is None
                or expected is None
                or approval.status is not expected[0]
                or proposal.status is not expected[1]
                or approval.proposal_id != proposal.id
                or approval.proposal_version_number != proposal_version
                or proposal.current_version_number != proposal_version
                or proposal.workflow_run_id != run.id
                or checkpoint is None
                or checkpoint.node != "await_manager_decision"
                or checkpoint.sequence != checkpoint_sequence
            ):
                raise RuntimeError("COMMITTED_DECISION_MISMATCH")
            completed = run.mark_completed()
            await transaction.repository.update_workflow_run(actor=actor, run=completed)
            await transaction.repository.save_checkpoint(
                checkpoint=WorkflowCheckpoint(
                    id=uuid4(),
                    organization_id=run.organization_id,
                    workflow_run_id=run.id,
                    node="completed",
                    sequence=checkpoint.sequence + 1,
                    state={
                        "stage": "COMPLETED",
                        "decision": decision,
                        "proposal_id": str(proposal.id),
                        "proposal_version": proposal_version,
                        "approval_id": str(approval.id),
                        "project_id": str(project_id) if project_id else None,
                    },
                )
            )
            await transaction.repository.append_event(
                event=WorkflowEvent(
                    id=uuid4(),
                    organization_id=run.organization_id,
                    workflow_run_id=run.id,
                    sequence=0,
                    event_type="workflow.completed",
                    public_payload={
                        "status": "COMPLETED",
                        "decision": decision,
                        "proposal_id": str(proposal.id),
                        "proposal_version": proposal_version,
                        "approval_id": str(approval.id),
                        "project_id": str(project_id) if project_id else None,
                    },
                )
            )
            await transaction.commit()


def build_planning_job_handlers(
    settings: Settings,
    transaction_factory: PlanningTransactionFactory,
    actor_resolver: CurrentActorResolver,
    *,
    trace_adapter: LangSmithTraceAdapter | None = None,
    retrieval_context: PlanningRetrievalContext | None = None,
    candidate_sessions: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, JobHandler]:
    planning = PlanningJobHandler(
        settings, transaction_factory, actor_resolver, trace_adapter, retrieval_context
    )
    runtime = PlanningAIRuntime()

    def revision_graph(run: WorkflowRun) -> PlanningGraph:
        return PlanningGraph(
            model_gateway=WorkflowRecordingModelGateway(
                gateway=BudgetedToolLoopGateway(build_model_gateway(settings)),
                transaction_factory=transaction_factory,
                organization_id=run.organization_id,
                workflow_run_id=run.id,
            ),
            context_port=_PlanningContextAdapter(transaction_factory, run),
            persistence_port=_RevisionOnlyPersistenceAdapter(),
            trace_port=trace_adapter,
        )

    from app.modules.planning_runs.adapters.risk_replanning import RiskReplanningJobHandler

    handlers: dict[str, JobHandler] = {
        "proposal.risk_replan": RiskReplanningJobHandler(
            transaction_factory=transaction_factory,
            actor_resolver=actor_resolver,
            gateway_factory=lambda run: WorkflowRecordingModelGateway(
                gateway=build_model_gateway(settings),
                transaction_factory=transaction_factory,
                organization_id=run.organization_id,
                workflow_run_id=run.id,
            ),
        ),
        "proposal.risk_replan_revision": RiskReplanningJobHandler(
            transaction_factory=transaction_factory,
            actor_resolver=actor_resolver,
            gateway_factory=lambda run: WorkflowRecordingModelGateway(
                gateway=build_model_gateway(settings),
                transaction_factory=transaction_factory,
                organization_id=run.organization_id,
                workflow_run_id=run.id,
            ),
        ),
        "planning.start": planning,
        "planning.resume": planning,
        "proposal.ai_revise": ProposalAIRevisionJobHandler(
            transaction_factory=transaction_factory,
            actor_resolver=actor_resolver,
            graph_factory=revision_graph,
            runtime=runtime,
        ),
        "proposal.revalidate": ProposalRevalidationJobHandler(transaction_factory, actor_resolver),
        "planning.finalize": PlanningFinalizationJobHandler(transaction_factory, actor_resolver),
    }
    if candidate_sessions is not None:
        for name in ("planning.start", "planning.resume", "proposal.ai_revise"):
            handlers[name] = _BudgetedPlanningJobHandler(
                handlers[name], candidate_sessions, transaction_factory, actor_resolver
            )
    if trace_adapter is None:
        return handlers
    return {
        name: _TracedPlanningHandler(handler, trace_adapter) for name, handler in handlers.items()
    }


class _BudgetedPlanningJobHandler:
    def __init__(
        self,
        handler: JobHandler,
        sessions: async_sessionmaker[AsyncSession],
        transactions: PlanningTransactionFactory,
        actors: CurrentActorResolver,
    ) -> None:
        self.handler, self.sessions, self.transactions, self.actors = (
            handler,
            sessions,
            transactions,
            actors,
        )

    async def __call__(self, *, job: WorkflowJob, worker_id: str) -> None:
        async with self.transactions(job.organization_id) as transaction:
            workflow = await transaction.repository.get_workflow_run_by_scope(
                organization_id=job.organization_id,
                run_id=job.workflow_run_id,
            )
        if workflow is None or job.lease_until is None:
            raise RuntimeError("WORKFLOW_LEASE_LOST")
        actor = await self.actors.resolve(
            organization_id=job.organization_id,
            membership_id=workflow.requested_by_membership_id,
        )
        if actor is None:
            raise RuntimeError("ACTOR_CONTEXT_UNAVAILABLE")
        async with execute_child_job(
            self.sessions,
            actor,
            ChildJobClaim(
                kind="PLANNING",
                job_id=job.id,
                worker_id=worker_id,
                attempt=job.attempt_count,
                lease_until=job.lease_until,
            ),
        ):
            await self.handler(job=job, worker_id=worker_id)


class _TracedPlanningHandler:
    def __init__(self, handler: JobHandler, adapter: LangSmithTraceAdapter) -> None:
        self._handler, self._adapter = handler, adapter

    async def __call__(self, *, job: WorkflowJob, worker_id: str) -> None:
        async with trace_session(
            self._adapter,
            organization_id=job.organization_id,
            orchestration_run_id=job.workflow_run_id,
        ):
            await self._handler(job=job, worker_id=worker_id)
