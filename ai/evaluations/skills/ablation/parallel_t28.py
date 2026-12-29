"""Independent T28 snapshots. No tools are dispatched and no response feeds another call."""

import argparse
import json
import subprocess
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from evaluations.skills.ablation import parallel_t4 as routing
from evaluations.skills.ablation import work_h15_helium as helium
from work_management_ai.model_gateway.answer_text import unique_fields
from work_management_ai.tools.delegation.contracts import DelegateAgentInputV2

SAO_MAI = (
    "Trong dự án Sao Mai Checkout, hãy nhờ Work xác định công việc Kích hoạt sandbox "
    "ngân hàng trong danh sách task và đọc đánh giá Risk đã lưu của công việc đó. "
    "Sau đó nhờ chuyên gia Risk giải thích đánh giá cho đúng công việc bằng cách dùng lại "
    "tập bằng chứng của Work. Nêu giới hạn về độ mới và không thay đổi dữ liệu."
)


class Usage(BaseModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    thinking_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


class Result(BaseModel):
    conversation_id: UUID
    status: Literal["SUCCESS"]
    structured_output: dict[str, object]
    usage: Usage
    duration_seconds: float = Field(ge=0)
    num_turns: int = Field(ge=1)


ROUTES = (*routing.CASES, "reuse")
SET_ID = UUID(int=101)
TASK_ID = UUID(int=102)
RISK_ID = UUID(int=103)


class EvidenceChoice(routing.Choice):
    evidence_set_ref: UUID | None = Field(
        description=DelegateAgentInputV2.model_fields["evidence_set_ref"].description
    )


class EvidenceDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calls: list[EvidenceChoice]


def reuse_command(enabled: bool) -> list[str]:
    system, data = routing.route_items(
        "dependent", enabled, project="Sao Mai Checkout", question=SAO_MAI
    )
    assert isinstance(data.content, str)
    payload = json.loads(data.content)
    payload["verified_work_result"] = {
        "project": "Sao Mai Checkout",
        "evidence_set_ref": str(SET_ID),
        "items": [
            {
                "resource_type": kind,
                "reference_id": str(ref),
                "name": claim.target,
                "resource_id": str(UUID(int=resource)),
            }
            for kind, ref, resource, claim in (
                ("TASK", UUID(int=104), 201, CHECKOUT[1]),
                ("TASK", TASK_ID, 202, CHECKOUT[0]),
                ("RISK_CONTEXT", RISK_ID, 202, CHECKOUT[0]),
                ("RISK_CONTEXT", UUID(int=105), 201, CHECKOUT[1]),
            )
        ],
    }
    payload["review"] = (
        "Work has completed. Select the next response only. The only available tool is "
        "delegate_agent. Record specialist, reference IDs and evidence_set_ref for each "
        "proposed call. Do not execute anything."
    )
    data = data.model_copy(update={"content": json.dumps(payload, ensure_ascii=False)})
    return helium.structured_command((system, data), EvidenceDecision)


def grade_route(key: str, enabled: bool, raw: object) -> bool:
    if key != "reuse":
        return routing.grade(key, enabled, routing.Decision.model_validate(raw))
    calls = EvidenceDecision.model_validate(raw).calls
    return (
        len(calls) == 1
        and calls[0].agent_id == routing.RISK
        and calls[0].evidence_set_ref == SET_ID
        and calls[0].context_ref_ids in ([TASK_ID], [RISK_ID])
    )


def route_command(key: str, enabled: bool) -> list[str]:
    if key == "reuse":
        return reuse_command(enabled)
    if key != "dependent":
        return routing.command(key, enabled)
    return helium.structured_command(
        routing.route_items(key, enabled, project="Sao Mai Checkout", question=SAO_MAI),
        routing.Decision,
    )


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target: str
    source: str
    metric: Literal["completed", "stored_risk"]
    value: int
    total_tasks: int | None
    freshness: Literal["CURRENT", "STALE", "UNKNOWN"]
    reason_id: str | None


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    markdown: str = Field(min_length=1)
    claims: list[Claim]


# Synthetic snapshots include competing targets and distinct values to expose swaps.
PILOT = (
    Claim(
        target="Pilot A",
        source="W1",
        metric="completed",
        value=3,
        total_tasks=8,
        freshness="CURRENT",
        reason_id=None,
    ),
    Claim(
        target="Pilot B",
        source="W2",
        metric="completed",
        value=6,
        total_tasks=7,
        freshness="CURRENT",
        reason_id=None,
    ),
    Claim(
        target="A1",
        source="R1",
        metric="stored_risk",
        value=75,
        total_tasks=None,
        freshness="STALE",
        reason_id="F1",
    ),
    Claim(
        target="A2",
        source="R2",
        metric="stored_risk",
        value=42,
        total_tasks=None,
        freshness="CURRENT",
        reason_id="F2",
    ),
)
CHECKOUT = (
    Claim(
        target="Kích hoạt sandbox ngân hàng",
        source="R3",
        metric="stored_risk",
        value=68,
        total_tasks=None,
        freshness="STALE",
        reason_id="F3",
    ),
    Claim(
        target="Đối soát ngân hàng",
        source="R4",
        metric="stored_risk",
        value=25,
        total_tasks=None,
        freshness="CURRENT",
        reason_id="F4",
    ),
)
EXPECTED = {"work": PILOT[:2], "risk": PILOT[2:], "mixed": PILOT[1:3], "dependent": CHECKOUT[:1]}


def answer_command(key: str) -> list[str]:
    # With tools closed the four prompt versions produce identical instructions.
    system = routing.build_conversation_prompt(
        skills=(), tools_available=False, prompt_version=routing.CASES[key][0]
    )
    if key == "dependent":
        question = SAO_MAI
        evidence = {
            "work_set": {
                "id": "S1",
                "project": "Sao Mai Checkout",
                "tasks": [c.target for c in CHECKOUT],
            },
            "risk": [{"evidence_set_ref": "S1", **c.model_dump()} for c in CHECKOUT],
            "reasons": {"F3": "Thiếu tài khoản thử nghiệm", "F4": "Đã nhận tệp mẫu"},
        }
    else:
        question = routing.CASES[key][1]
        evidence = {
            "work": [c.model_dump() for c in PILOT[:2]],
            "risk": [{"project": "Pilot A", **c.model_dump()} for c in PILOT[2:]],
            "reasons": {"F1": "Chưa có môi trường thử nghiệm", "F2": "Còn một bước duyệt"},
        }
    data = routing.ToolItem(
        kind="message",
        role="user",
        content=json.dumps(
            {
                "question": question,
                "verified_results": evidence,
                "review": "Answer in Vietnamese in markdown. Include sources and freshness limits. "
                "Record one claim per requested metric and target, matching your answer. "
                "Use null for inapplicable fields. Use only these fixed synthetic results.",
            },
            ensure_ascii=False,
        ),
    )
    return helium.structured_command((system, data), Answer)


def grade_answer(key: str, answer: Answer) -> bool:
    return bool(answer.markdown.strip()) and sorted(
        answer.claims, key=lambda c: c.source
    ) == sorted(EXPECTED[key], key=lambda c: c.source)


def digest(args: list[str]) -> str:
    return sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()


def record(
    args: list[str], raw: bytes, elapsed: float, schema: type[BaseModel]
) -> dict[str, object]:
    result = Result.model_validate(json.loads(raw, object_pairs_hook=unique_fields))
    return {
        "model": helium.MODEL,
        "command_sha256": digest(args),
        "wall_s": round(elapsed, 3),
        **result.model_dump(mode="json", exclude={"structured_output", "status"}),
        "decision": schema.model_validate(result.structured_output).model_dump(mode="json"),
    }


def measure(args: list[str], schema: type[BaseModel]) -> dict[str, object]:
    with TemporaryDirectory() as folder:
        start = monotonic()
        result = subprocess.run(
            args, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, timeout=110, check=True
        )
        return record(args, result.stdout, monotonic() - start, schema)


def schedule(key: str, answers: bool = False) -> Iterator[tuple[int, bool | None]]:
    for trial in range(1, 21):
        if answers:
            yield trial, None
            continue
        first = (trial + ROUTES.index(key)) % 2 == 0
        for enabled in (first, not first):
            yield trial, enabled


def report() -> None:
    """Summarize the stored CLI measurements. Never start agy here."""
    path = Path(__file__).resolve().parents[1] / "parallel-agent-t28-agy.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    print("case mode passed proposed p50_s p95_s mean_input mean_output total_tokens")
    for key in ROUTES:
        for enabled, mode in ((False, "off"), (True, "on"), (None, "answer")):
            if key == "reuse" and enabled is None:
                continue
            group = [r for r in rows if r["case"] == key and r["enabled"] is enabled]
            if sorted(r["trial"] for r in group) != list(range(1, 21)):
                raise ValueError(f"Incomplete trial grid for {key} {mode}")
            times = sorted(r["wall_s"] for r in group)
            print(
                key,
                mode,
                sum(r["passed"] for r in group),
                sum(len(r["decision"].get("calls", [])) for r in group),
                f"{median(times):.2f}",
                f"{times[18]:.2f}",
                round(mean(r["usage"]["input_tokens"] for r in group)),
                round(mean(r["usage"]["output_tokens"] for r in group)),
                sum(r["usage"]["total_tokens"] for r in group),
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", choices=ROUTES)
    parser.add_argument("--answers", action="store_true")
    parser.add_argument("--start", type=int, default=1, choices=range(1, 41))
    parser.add_argument("--end", type=int, choices=range(1, 41))
    options = parser.parse_args()
    key = options.live
    if key is None:
        if options.answers or options.start != 1 or options.end is not None:
            parser.error("Use --live CASE to select a trial range or answer snapshot.")
        report()
        return
    if key == "reuse" and options.answers:
        parser.error("reuse checks only the second Sao Mai handoff")
    limit = 20 if options.answers else 40
    end = options.end or limit
    if not options.start <= end <= limit:
        parser.error(f"Expected 1 <= start <= end <= {limit}")
    for index, (trial, enabled) in enumerate(schedule(key, options.answers), 1):
        if not options.start <= index <= end:
            continue
        args = answer_command(key) if enabled is None else route_command(key, enabled)
        slot = dict(case=key, trial=trial, enabled=enabled)
        try:
            schema = EvidenceDecision if key == "reuse" else routing.Decision
            row = measure(args, Answer if enabled is None else schema)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            print(
                json.dumps({**slot, "error": type(exc).__name__, "command_sha256": digest(args)}),
                flush=True,
            )
            raise SystemExit(1) from None
        passed = (
            grade_answer(key, Answer.model_validate(row["decision"]))
            if enabled is None
            else grade_route(key, enabled, row["decision"])
        )
        print(json.dumps({**slot, **row, "passed": passed}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
