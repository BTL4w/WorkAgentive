"""Paired review experiments on verified H10 D score drafts. No tool execution."""

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_review import (
    ForecastSection,
    ScoreSection,
    WorkReview,
    WorkScoreReview,
)
from work_management_ai.model_gateway.tool_contracts import ToolItem, ToolModelRequest
from work_management_ai.runtime.contracts import JsonValue

type Arm = Literal["H10", "A", "B", "C"]


class LineCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    issue: Literal["COVERAGE", "PATH", "STATUS", "CAUSE", "UNSUPPORTED"]
    call_id: str = Field(min_length=1, max_length=128)
    line_id: int = Field(ge=1, strict=True)
    replacement: str = Field(max_length=1000)


class LineReview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    draft_id: str = Field(min_length=12, max_length=12)
    corrections: tuple[LineCorrection, ...] = Field(max_length=8)
    score_section: ScoreSection | None
    forecast_section: ForecastSection | None


def _draft_id(review: WorkReview) -> str:
    # Bind the decision to this exact draft and visible source calls, not to a line count.
    data = [review.draft.blocks[0].text, sorted(review.observations)]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()[:12]


def _numbered(text: str) -> str:
    # Only real LF boundaries can start a new numbered record. No closing delimiter.
    controls = {ord(c): f"\\u{ord(c):04x}" for c in "\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"}
    return "\n".join(
        f"L{i} | {line.translate(controls)}" for i, line in enumerate(text.split("\n"), 1)
    )


def _pack(rows: list[JsonValue]) -> dict[str, JsonValue]:
    columns: dict[tuple[str, ...], int] = {}
    packed: list[JsonValue] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("INVALID_EVIDENCE_ROW")
        index = columns.setdefault(tuple(row), len(columns))
        packed.append([index, *row.values()])
    return {"columns": [list(keys) for keys in columns], "rows": packed}


def request_for(
    review: WorkReview, question: str, arm: Arm
) -> ToolModelRequest[WorkScoreReview | LineReview]:
    """Build a standalone review request with the same policy as the application."""
    items = render_items(review.items(question, focused=True), arm, review)
    return ToolModelRequest(
        invocation_key=f"work-h12-{arm}",
        items=items,
        tools=(),
        response_schema=LineReview if arm == "B" else WorkScoreReview,
        model_policy="work_answer_review",
        max_output_tokens=None,
    )


def render_items(items: tuple[ToolItem, ...], arm: Arm, review: WorkReview) -> tuple[ToolItem, ...]:
    """Transform an existing focused H10 request for replay or a full API trial."""
    if review.schema is not WorkScoreReview:
        raise ValueError("EXPECTED_H10_SCORE_REVIEW")
    system, user = items
    assert isinstance(system.content, str) and isinstance(user.content, str)
    payload = json.loads(user.content)
    if arm == "A":
        del payload["draft"]
        text = review.draft.blocks[0].text
        assert text is not None
        content = (
            json.dumps(payload, ensure_ascii=False) + "\n\nDraft (untrusted):\n" + _numbered(text)
        )
    elif arm == "B":
        from work_management_ai.agents.orchestrator.work_review import score_review_instructions

        payload["draft_id"] = _draft_id(review)
        content = json.dumps(payload, ensure_ascii=False)
        instructions = score_review_instructions(
            target="select one original line_id (the numeric draft key) and supply the complete "
            "replacement line in Markdown. Preserve every unaffected fact on that line.",
            reminder=" Copy draft_id exactly. Use at most one correction per line.",
            suffix=" by line_id",
        )
        system = ToolItem(kind="message", role="system", content=instructions)
    elif arm == "C":
        for observation in payload["observations"].values():
            output: JsonValue = observation.get("typed_output")
            if isinstance(output, dict):
                rows = output.get("evidence")
                if isinstance(rows, list):
                    output["evidence"] = _pack(rows)
        content = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        system = ToolItem(
            kind="message",
            role="system",
            content=system.content
            + "\nEach packed evidence row starts with the zero-based index of its columns "
            "list, followed by its values in that order.",
        )
    elif arm == "H10":
        content = user.content
    else:
        raise ValueError("INVALID_REVIEW_ARM")
    return (system, ToolItem(kind="message", role="user", content=content))


def apply_lines(review: WorkReview, decision: LineReview) -> ModelFinalResponse:
    """Resolve addresses from the retained draft, never by parsing model-visible labels."""
    from work_management_ai.agents.orchestrator.work_review import apply_bound_edits

    decision = LineReview.model_validate(decision)
    if review.schema is not WorkScoreReview or decision.draft_id != _draft_id(review):
        raise ValueError("WORK_REVIEW_STALE_DRAFT")
    text = review.draft.blocks[0].text
    assert text is not None
    sections = review.section_edits(
        WorkScoreReview(
            corrections=(),
            score_section=decision.score_section,
            forecast_section=decision.forecast_section,
        )
    )
    edits = sections.copy()
    lines = text.split("\n")
    seen: set[int] = set()
    for edit in decision.corrections:
        if edit.call_id not in review.observations or not 1 <= edit.line_id <= len(lines):
            raise ValueError("WORK_REVIEW_UNBOUND_EDIT")
        if edit.line_id in seen:
            raise ValueError("WORK_REVIEW_OVERLAPPING_EDITS")
        seen.add(edit.line_id)
        line = lines[edit.line_id - 1]
        if (
            not line.strip()
            or len(line) > 1000
            or line == edit.replacement
            or (edit.replacement and edit.replacement.splitlines() != [edit.replacement])
        ):
            raise ValueError("WORK_REVIEW_UNBOUND_EDIT")
        start = sum(len(s) + 1 for s in lines[: edit.line_id - 1])
        end = start + len(line)
        if any(lo <= start and end <= hi for lo, hi, _ in sections):
            continue
        edits.append((start, end, edit.replacement))
    return apply_bound_edits(text, edits) if edits else review.draft


def checkout_probes(table: str) -> dict[str, tuple[str, str]]:
    """Question and draft pairs for the Sao Mai READY graph, with a verified score list."""
    scores = "Trong dự án Sao Mai Checkout, cho tôi điểm rủi ro đã lưu của từng việc. "
    route = (
        "Chốt quy tắc ghi nhận giao dịch → Viết bộ kiểm thử với máy chủ giả lập → "
        "Kiểm thử giao dịch QR đầu cuối → Nghiệm thu thanh toán QR."
    )
    return {
        "quoted": (
            scores + 'Việc "Kích hoạt sandbox ngân hàng" đang ở trạng thái nào?',
            table + '\n\nViệc "Kích hoạt sandbox ngân hàng" đã hoàn thành.',
        ),
        "mixed": (
            scores + "Hãy nêu từng bước từ gốc đến nghiệm thu QR theo một đường không "
            "qua sandbox. Có công việc nào chưa được phân công không?",
            table + "\n\nĐường không qua sandbox là " + route + " Còn 3 việc chưa phân công.",
        ),
        "scenario": (
            scores + "Giả sử mọi việc khác đã xong và việc cuối xong ngày 30/12/2026. "
            "Khi nào dự án kết thúc theo giả định đó?",
            table + "\n\nTheo giả định của bạn, dự án kết thúc ngày 30/12/2026. "
            "Đây là giả định, chưa phải dự báo được xác minh.",
        ),
    }
