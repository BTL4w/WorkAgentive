"""Worker-only Risk assessment. No tool access, chat authority or persistence."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.agents.risk.prompts.assessment_v2 import ASSESSMENT_V2
from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    ModelMessage,
    StructuredModelRequest,
)
from work_management_ai.schemas.risk import (
    RiskContextLimit,
    RiskFact,
    RiskInputs,
    RiskJudgment,
    RiskObservation,
    RiskScore,
    Text,
    validate_risk_judgment,
)


class RiskFactor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_id: str = Field(min_length=1)
    relevance: Literal["concern", "mitigation", "uncertainty"]


class RiskDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    score: RiskScore
    factors: tuple[RiskFactor, ...] = Field(max_length=10)
    recommendations: tuple[Text, ...] = Field(max_length=5)


def _observation(fact: RiskFact, vi: bool) -> str:
    """Use source fields directly, keeping unknowns distinct from zero."""

    def value(key: str) -> str:
        raw = fact.values.get(key)
        if raw is None:
            return "chưa rõ" if vi else "unknown"
        if isinstance(raw, bool):
            return ("có" if raw else "không") if vi else ("yes" if raw else "no")
        return str(raw)

    if fact.kind == "CAPACITY":
        available = value("available_hours")
        known = value("known_remaining_hours")
        unknown = value("unknown_tasks")
        overload = value("overload")
        if vi:
            return (
                f"Giờ khả dụng {available}. Giờ công còn lại đã biết {known}. "
                f"Số việc chưa rõ khối lượng {unknown}. Quá tải {overload}."
            )
        return (
            f"Available hours {available}. Known remaining hours {known}. "
            f"Tasks with unknown workload {unknown}. Overload {overload}."
        )
    if fact.kind in ("TASK", "DEPENDENCY"):
        if fact.kind == "TASK":
            label = "Công việc" if vi else "Task"
            detail = ("Hạn " if vi else "Due ") + value("due_date")
        else:
            label = "Việc tiền nhiệm" if vi else "Predecessor"
            detail = ("Trở ngại nghiêm trọng " if vi else "Severe blocker ") + value(
                "severe_blocker"
            )
        overdue = "Quá hạn" if vi else "Overdue"
        title = value("title")
        return f"{label} «{title}» ({value('status')}). {detail}. {overdue} {value('overdue')}."
    if fact.kind == "BLOCKER":
        days = value("working_days_open")
        label = (
            f"Trở ngại đã mở {days} ngày làm việc"
            if vi
            else f"Blocker open for {days} working days"
        )
        return f"{label} ({value('severity')}, {value('status')})."
    if fact.kind == "PROGRESS":
        percent, hours = value("reported_percent"), value("remaining_hours")
        if vi:
            return f"Tiến độ báo cáo (%) {percent}. Giờ còn lại {hours}."
        return f"Reported progress (%) {percent}. Hours remaining {hours}."
    if fact.kind == "BASELINE":
        if "current_week_status" in fact.values:
            label = "Trạng thái tuần" if vi else "Week status"
            return f"{label} {value('current_week_status')}."
        label = (
            "Kế hoạch trừ tiến độ báo cáo (điểm phần trăm)"
            if vi
            else "Plan minus reported progress (percentage points)"
        )
        return f"{label} {value('deviation_pp')}."
    return "Có cảnh báo bằng chứng đã xác nhận." if vi else "An evidence warning was acknowledged."


def materialize_decision(inputs: RiskInputs, decision: RiskDecision, locale: str) -> RiskJudgment:
    vi = locale == "vi"
    facts = {fact.id: fact for fact in inputs.facts}
    labels = {
        "concern": "Yếu tố rủi ro" if vi else "Concern",
        "mitigation": "Yếu tố giảm rủi ro" if vi else "Mitigation",
        "uncertainty": "Điểm chưa chắc chắn" if vi else "Uncertainty",
    }
    observations: list[RiskObservation] = []
    used: set[str] = set()
    for factor in decision.factors:
        source = facts.get(factor.source_id)
        if source is None or source.id in used:
            raise ValueError("RISK_INVALID_SOURCE")
        used.add(source.id)
        observations.append(
            RiskObservation(
                text=f"{labels[factor.relevance]} — {_observation(source, vi)}",
                source_ids=(source.id,),
            )
        )
    if decision.score is None:
        reason = "Chưa đủ căn cứ để chấm điểm." if vi else "Insufficient evidence to score."
    elif observations:
        # State the model's ranking separately from the full cited observations.
        names = {
            "TASK": ("tình trạng công việc", "task status"),
            "PROGRESS": ("tiến độ", "progress"),
            "CAPACITY": ("năng lực và tải công việc", "capacity and workload"),
            "BLOCKER": ("trở ngại đang mở", "open blockers"),
            "DEPENDENCY": ("việc tiền nhiệm", "predecessors"),
            "BASELINE": ("kế hoạch tuần", "weekly plan"),
            "WARNING": ("cảnh báo bằng chứng", "evidence warnings"),
        }
        ordered = dict.fromkeys(
            names[facts[item.source_id].kind][0 if vi else 1] for item in decision.factors
        )
        reason = (
            ("Căn cứ theo thứ tự ưu tiên gồm " if vi else "Evidence in order of priority includes ")
            + ", ".join(ordered)
            + "."
        )
    else:
        raise ValueError("RISK_MISSING_EVIDENCE")
    gaps = {
        "CAPACITY": ("năng lực hoặc khối lượng công việc", "capacity or workload"),
        "PROGRESS": ("tiến độ", "progress"),
        "BASELINE": ("kế hoạch gốc", "the baseline"),
        "ASSIGNEE": ("người phụ trách", "the assignee"),
        "WARNING_HISTORY": ("lịch sử cảnh báo", "warning history"),
    }
    limitations = [
        ("Chưa đủ dữ liệu về " if vi else "Incomplete evidence for ")
        + gaps.get(kind, (kind, kind))[0 if vi else 1]
        + "."
        for kind in dict.fromkeys(inputs.missing)
    ]
    return validate_risk_judgment(
        inputs,
        RiskJudgment(
            score=decision.score,
            rationale=reason,
            observations=tuple(observations),
            limitations=tuple(limitations),
            recommendations=decision.recommendations,
        ),
    )


class RiskAssessmentAgent:
    """Select the review score and its evidence once per authorized worker job."""

    def __init__(self, gateway: ModelGateway, locale: str = "vi"):
        self.gateway = gateway
        self.locale = locale

    async def assess(self, inputs: RiskInputs) -> tuple[RiskJudgment, str]:
        content = json.dumps(
            {"locale": self.locale, "inputs": inputs.model_dump(mode="json")}, ensure_ascii=False
        )
        if len(content.encode()) > 12_000:
            raise RiskContextLimit("RISK_CONTEXT_LIMIT")
        response = await self.gateway.generate_structured(
            StructuredModelRequest(
                invocation_key="risk.assess",
                messages=(
                    ModelMessage(role="system", content=ASSESSMENT_V2),
                    ModelMessage(role="user", content=content),
                ),
                output_schema=RiskDecision,
                timeout_seconds=20,
                max_output_tokens=1500,
            )
        )
        return materialize_decision(inputs, response.parsed, self.locale), response.model_ref
