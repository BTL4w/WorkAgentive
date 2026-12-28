"""Replay saved H13, H14 or H15 decisions offline. Semantic labels come from the blind review."""

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from statistics import median

from pydantic import SecretStr

from evaluations.skills.ablation.work_h12 import LineReview, apply_lines
from evaluations.skills.ablation.work_h13 import request_for
from evaluations.skills.ablation.work_h13_cases import (
    ARMS,
    CASES,
    H14_ARMS,
    H15_ARMS,
    H15_CASES,
    prepare,
    schedule,
)
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway

ROOT = Path(__file__).resolve().parents[1]


def _request_hash(payload: dict[str, object]) -> str:
    """Rebuild the non-streaming wire format and price limits used in these trials."""
    body = {
        k: payload[k] for k in ("messages", "model", "stream", "tools", "provider", "reasoning")
    }
    provider = body["provider"]
    assert isinstance(provider, dict)
    body["provider"] = {
        **provider,
        "allow_fallbacks": False,
        "max_price": {"prompt": 0.022, "completion": 0.11, "request": 0},
    }
    body["max_tokens"] = payload.get("max_tokens", 8192)
    return sha256(json.dumps(body, ensure_ascii=False).encode()).hexdigest()


def replay(*, h14: bool = False, h15: bool = False) -> None:
    if h15:
        version, arms, suite = 15, H15_ARMS, H15_CASES
    elif h14:
        version, arms, suite = 14, H14_ARMS, CASES
    else:
        version, arms, suite = 13, ARMS, CASES
    prefix = f"work-h{version}"
    cases = {case.key: case for case in suite}
    gateway = ChatCompletionsToolGateway(
        model_name="deepseek/deepseek-v4.1-flash-1214",
        provider="openrouter",
        openrouter_endpoint="primalabs/mxfp4",
        api_key=SecretStr(""),
    )
    answers: dict[str, dict[str, str]] = {}
    with (ROOT / f"{prefix}-answers.jsonl").open(encoding="utf-8") as source:
        for line in source:
            answer: dict[str, str] = json.loads(line)
            key = sha256((answer["case"] + "\n" + answer["answer"]).encode()).hexdigest()[:10]
            assert key == answer["id"] and key not in answers
            assert answer["grade"] == ("partial" if answer["reason"] else "pass")
            answers[key] = answer

    with (ROOT / f"{prefix}-grid.csv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    assert {r["answer_id"] for r in rows if r["answer_id"]} == answers.keys()
    controls: dict[tuple[str, str], str] = {}
    if version > 13:
        previous = ROOT / f"work-h{version - 1}-grid.csv"
        with previous.open(encoding="utf-8", newline="") as source:
            for control in csv.DictReader(source):
                if control["arm"] in arms:
                    controls[control["case"], control["arm"]] = control["request_sha256"]
        expected_arms = ("B", "C") if version == 14 else ("H14",)
        assert controls.keys() == {(case.key, arm) for case in CASES for arm in expected_arms}
    for prior_run in range(13, version):
        with (ROOT / f"work-h{prior_run}-answers.jsonl").open(encoding="utf-8") as labels:
            for line in labels:
                prior: dict[str, str] = json.loads(line)
                if prior["id"] in answers:
                    assert answers[prior["id"]] == prior

    for row, (name, arm, trial) in zip(rows, schedule(arms, suite), strict=True):
        assert (row["case"], row["arm"], int(row["trial"])) == (name, arm, trial)
        assert 0 <= int(row["http_429"]) <= 2
        assert row["status"] == "200"
        case = cases[name]
        assert int(row["description"]) == case.needs_description
        review = prepare(case)
        request = request_for(review, case.question, arm)
        digest = _request_hash(gateway.openrouter_payload(request))
        assert row["request_sha256"] == digest, (name, arm, trial)
        assert controls.get((name, arm), digest) == digest
        decision = request.response_schema.model_validate_json(row["decision"])
        try:
            result = (
                apply_lines(review, decision)
                if isinstance(decision, LineReview)
                else review.apply(decision)
            )
        except ValueError as exc:
            assert row["grade"] == "failed" and not row["answer_id"]
            assert row["reason"] == str(exc)
        else:
            expected = answers[row["answer_id"]]
            assert expected["case"] == name
            assert expected["answer"] == (result.blocks[0].text or "").strip()
            assert (row["grade"], row["reason"]) == (expected["grade"], expected["reason"])

    print("arm pass partial failed shared_pass stable input output cached usd median_s")
    for arm in arms:
        group = [r for r in rows if r["arm"] == arm]
        passed = [r for r in group if r["grade"] == "pass"]
        grades = Counter(r["grade"] for r in group)
        counts = Counter(r["case"] for r in passed)
        print(
            arm,
            grades["pass"],
            grades["partial"],
            grades["failed"],
            sum(r["description"] == "0" for r in passed),
            sum(count == 3 for count in counts.values()),
            *(sum(int(r[k]) for r in group) for k in ("input", "output", "cached")),
            sum(Decimal(r["known_usd"]) for r in group),
            median(float(r["elapsed_s"]) for r in group),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--h14", action="store_true", help="Replay the H14 comparison with B and C")
    group.add_argument("--h15", action="store_true", help="Replay H14 vs H15 A, B and C")
    args = parser.parse_args()
    replay(h14=args.h14, h15=args.h15)
