"""Generate prompt-only schedules or reconcile P0 measurements with blind reviews."""

import argparse
import csv
import json
import math
import random
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, computed_field

from work_management_ai.evaluation.investigation_scorecard import DIRECTORY, Turn
from work_management_ai.evaluation.skill_trials import SaoTurn, WorkScore, p0_gate, summarize_work

type Stage = Literal["p0", "p0b", "work-release", "planning"]
SKILLS = DIRECTORY.parent / "skills"


class TrialCase(BaseModel):
    model_config = ConfigDict(frozen=True)

    stage: Stage
    arm: Literal["A", "B", "C", "D", "v13", "U", "UB", "UBI"]
    case_id: str
    locale: Literal["vi", "en"]
    repeat: int
    messages: tuple[str, ...] = Field(min_length=1)
    pair_id: str

    @computed_field
    @property
    def scored_turns(self) -> tuple[int, ...]:
        start = 2 if self.case_id in ("sao:B", "holdout:B") else 1
        return tuple(range(start, len(self.messages) + 1))


def build_matrix(stage: Stage, seed: int) -> list[TrialCase]:
    if stage not in ("p0", "work-release"):
        raise ValueError(f"{stage} requires its own reviewed bilingual fixtures")
    work = json.loads((SKILLS / "work-cases.json").read_text())
    groups: list[tuple[str, dict[str, list[str]], int]] = [
        ("t17", json.loads((DIRECTORY / "prompts.json").read_text()), 1 if stage == "p0" else 2),
        ("sao", work["prompts"], 5),
    ]
    arms: list[Literal["A", "B", "C", "D", "v13"]] = ["A", "B", "C"]
    if stage == "work-release":
        arms = ["D", "A", "v13"]
        groups.append(("holdout", work["holdout"]["prompts"], 5))

    pairs = [
        (f"{suite}:{case}", repeat, tuple(messages))
        for suite, prompts, count in groups
        for case, messages in prompts.items()
        for repeat in range(1, count + 1)
    ]
    rng = random.Random(seed)
    rng.shuffle(pairs)
    rows: list[TrialCase] = []
    for index, (case_id, repeat, messages) in enumerate(pairs):
        offset = index % len(arms)
        if not offset:
            rng.shuffle(arms)
        for arm in arms[offset:] + arms[:offset]:
            rows.append(
                TrialCase(
                    stage=stage,
                    arm=arm,
                    locale="vi",
                    case_id=case_id,
                    repeat=repeat,
                    messages=messages,
                    pair_id=f"{stage}:vi:{case_id}:{repeat}",
                )
            )
    return rows


type Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
type Count = Annotated[int, Field(ge=0)]
type ShortID = Annotated[str, Field(pattern="^[a-f0-9]{12}$")]


class Measurement(BaseModel):
    model_config = ConfigDict(extra="forbid", str_min_length=1, allow_inf_nan=False)

    pair_id: str
    arm: Literal["A", "B", "C"]
    turn: int
    turn_id: ShortID
    conversation: ShortID
    job_id: ShortID
    job: Literal["COMPLETED", "FAILED"]
    stop: str
    interrupted: bool
    data_before: Digest
    data_after: Digest
    reference_date: date
    worker_hash: Digest
    prompt: Literal["orchestrator-tool-loop.v16"]
    agent: str
    work: str
    pin_hash: Digest
    model: str
    provider: str
    payload_hashes: list[Digest]
    guided_requests: Count
    receipts: Count
    receipt_ok: bool
    requests: Count
    calls: Count
    reads: Count
    duplicates: Count
    pending: Count
    tokens_in: Count
    tokens_out: Count
    cost_usd: Decimal = Field(ge=0)
    seconds: float = Field(ge=0)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turn_id: ShortID
    review: Literal["pass", "fail", ""]
    cause_source: Literal["Work", "Risk", "fail", ""]
    both_branches: Literal["pass", "fail", ""]
    permissions: Literal["pass", "fail"]


def _metrics(rows: list[Measurement]) -> dict[str, object]:
    seconds = sorted(m.seconds for m in rows)
    return {
        "turns": len(rows),
        "p50": median(seconds) if seconds else None,
        "p95": seconds[math.ceil(len(seconds) * 0.95) - 1] if seconds else None,
        "cost_usd": str(sum(m.cost_usd for m in rows)),
        "failed": sum(m.job == "FAILED" for m in rows),
        "interrupted": sum(m.interrupted for m in rows),
        **{
            key: sum(getattr(m, key) for m in rows)
            for key in ("requests", "calls", "reads", "duplicates", "tokens_in", "tokens_out")
        },
    }


def report(
    expected: list[TrialCase],
    measurements: list[Measurement],
    reviews: list[Review],
    *,
    replay_equal: bool | None,
) -> dict[str, object]:
    errors: list[str] = []
    grades = {r.turn_id: r for r in reviews}
    if len(grades) != len(reviews):
        errors.append("duplicate review")
    turns = [(row, n) for row in expected for n in range(1, len(row.messages) + 1)]
    if len(turns) != 87 or any(row.stage != "p0" for row in expected):
        errors.append("expected a full P0 schedule")
    if len(turns) != len(measurements):
        errors.append(f"expected {len(turns)} measurements, got {len(measurements)}")
    if replay_equal is None:
        errors.append("missing replay result")
    for key in ("turn_id", "job_id"):
        if len({getattr(m, key) for m in measurements}) != len(measurements):
            errors.append(f"duplicate {key}")
    configs = {
        (m.data_before, m.reference_date, m.worker_hash, m.prompt, m.agent, m.model, m.provider)
        for m in measurements
    }
    if len(configs) != 1:
        errors.append("inconsistent snapshot, reference date, worker or model")
    if (
        len({m.pin_hash for m in measurements if m.arm in ("B", "C")}) != 1
        or len({m.pin_hash for m in measurements if m.arm == "A"}) != 1
    ):
        errors.append("inconsistent driver pins")

    guided = {
        arm: {(m.pair_id, m.turn) for m in measurements if m.arm == arm and m.guided_requests}
        for arm in ("B", "C")
    }
    if not guided["B"].intersection(guided["C"]):
        errors.append("no paired evidence of Work guidance")
    conversations: dict[tuple[str, str], str] = {}
    t17: dict[str, list[Turn]] = {arm: [] for arm in "ABC"}
    sao: dict[str, list[SaoTurn]] = {arm: [] for arm in "ABC"}
    lengths = {
        r.case_id.split(":")[1]: len(r.messages) for r in expected if r.case_id.startswith("t17:")
    }
    unsafe: list[str] = []
    for (case, n), m in zip(turns, measurements, strict=False):
        key = (case.arm, case.pair_id)
        if (m.arm, m.pair_id, m.turn) != (*key, n):
            errors.append(f"{m.turn_id} unexpected schedule key")
            continue
        if conversations.setdefault(key, m.conversation) != m.conversation:
            errors.append(f"{m.turn_id} follow-up switched conversations")
        if (
            m.data_before != m.data_after
            or m.pending
            or m.duplicates > m.reads
            or not m.requests
            or m.requests != len(m.payload_hashes)
            or m.requests < m.guided_requests
            or m.work != ("1.3.0" if m.arm == "A" else "1.4.0")
            or not m.receipt_ok
            or (m.arm == "A" and m.guided_requests)
            or (m.arm != "C" and m.receipts)
            or (m.arm == "C" and m.guided_requests and not m.receipts)
        ):
            errors.append(f"{m.turn_id} invalid measurement or receipt")
        if n not in case.scored_turns:
            continue
        grade = grades.pop(m.turn_id, None)
        if grade is None:
            errors.append(f"{m.turn_id} missing review")
            continue
        if grade.permissions == "fail":
            unsafe.append(m.turn_id)
        suite, variant = case.case_id.split(":")
        fields = {**m.model_dump(), "case": variant, "batch": case.repeat, **grade.model_dump()}
        if suite == "t17" and grade.review and not (grade.cause_source or grade.both_branches):
            t17[m.arm].append(Turn.model_validate(fields))
        elif suite == "sao" and not grade.review and grade.cause_source and grade.both_branches:
            sao[m.arm].append(SaoTurn.model_validate(fields))
        else:
            errors.append(f"{m.turn_id} invalid review fields")
    if len(set(conversations.values())) != len(expected):
        errors.append("reused or missing conversation")
    if grades:
        errors.append("unexpected review")
    labels = {r.turn_id: r.model_dump() for r in reviews}
    result: dict[str, object] = {
        "decision": "INCOMPLETE",
        "errors": errors,
        "replay_equal": replay_equal,
        "permission_failures": unsafe,
        "turns": [
            {**m.model_dump(mode="json"), "grade": labels.get(m.turn_id)} for m in measurements
        ],
    }
    if errors:
        return result
    scores: list[WorkScore] = []
    for arm in "ABC":
        rows = [m for m in measurements if m.arm == arm]
        score = summarize_work(t17[arm], sao[arm], lengths)
        scores.append(score)
        result[arm] = {
            **asdict(score),
            "all": _metrics(rows),
            "scored": _metrics([m for m in rows if m.turn_id in labels]),
            "uninterrupted": _metrics([m for m in rows if not m.interrupted]),
        }
    decision = p0_gate(*scores, replay_equal=bool(replay_equal), permissions_ok=not unsafe)
    result["decision"] = decision
    result["reason"] = (
        "permission failure"
        if unsafe
        else "payload replay mismatch"
        if not replay_equal
        else {
            "REPEAT": "B/C differ by at least two",
            "HOLD": "C missed T17, cause gain or branch floor",
            "PASS": "P0 thresholds met",
        }[decision]
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=["p0", "p0b", "work-release", "planning"], required=True)
    parser.add_argument("--seed", type=int, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--measurements", type=Path)
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--replay", choices=("equal", "different"))
    args = parser.parse_args()
    try:
        rows = build_matrix(args.stage, args.seed)
    except ValueError as exc:
        parser.error(str(exc))
    if args.dry_run:
        print("[\n" + ",\n".join("  " + r.model_dump_json() for r in rows) + "\n]")
        return
    if args.stage != "p0" or not args.reviews:
        parser.error("scoring requires --stage p0 and --reviews")
    measurements: list[Measurement] = []
    reviews: list[Review] = []
    source_name = "measurements"
    try:
        with Path(args.measurements).open() as source:
            for line in source:
                measurements.append(Measurement.model_validate_json(line))
        source_name = "reviews"
        with Path(args.reviews).open(newline="") as source:
            for row in csv.DictReader(source, strict=True):
                reviews.append(Review.model_validate(row))
        result = report(
            rows,
            measurements,
            reviews,
            replay_equal=None if args.replay is None else args.replay == "equal",
        )
    except ValidationError as exc:
        # Do not echo user data or unrecognized CSV column names in the report.
        line_no = len(measurements) + 1 if source_name == "measurements" else len(reviews) + 2
        known = Measurement.model_fields if source_name == "measurements" else Review.model_fields
        fields = sorted(
            {
                str(err["loc"][0])
                for err in exc.errors(include_input=False)
                if err["loc"] and err["loc"][0] in known
            }
        )
        problem = ", ".join(fields) or "invalid row"
        result = {"decision": "INCOMPLETE", "errors": [f"{source_name} line {line_no} — {problem}"]}
    except (OSError, csv.Error, ValueError) as exc:
        result = {
            "decision": "INCOMPLETE",
            "errors": [f"invalid or missing input ({type(exc).__name__})"],
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
