"""Replay the saved H13 or H14 decisions offline. Semantic labels come from the blind review."""

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from statistics import median

from evaluations.skills.ablation.work_h12 import LineReview, apply_lines
from evaluations.skills.ablation.work_h13 import request_for
from evaluations.skills.ablation.work_h13_cases import ARMS, CASES, H14_ARMS, prepare, schedule

ROOT = Path(__file__).resolve().parents[1]


def replay(*, h14: bool = False) -> None:
    arms = H14_ARMS if h14 else ARMS
    prefix = "work-h14" if h14 else "work-h13"
    cases = {case.key: case for case in CASES}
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
    hashes: dict[tuple[str, str], str] = {}
    if h14:
        # The two controls must use exactly the same requests as the previous run.
        with (ROOT / "work-h13-grid.csv").open(encoding="utf-8", newline="") as previous:
            for control in csv.DictReader(previous):
                if control["arm"] in ("B", "C"):
                    hashes[control["case"], control["arm"]] = control["request_sha256"]
        assert len(hashes) == 2 * len(cases)
        with (ROOT / "work-h13-answers.jsonl").open(encoding="utf-8") as labels:
            for line in labels:
                prior: dict[str, str] = json.loads(line)
                if prior["id"] in answers:
                    assert answers[prior["id"]] == prior
    for row, (name, arm, trial) in zip(rows, schedule(arms), strict=True):
        assert (row["case"], row["arm"], int(row["trial"])) == (name, arm, trial)
        digest = row["request_sha256"]
        assert len(bytes.fromhex(digest)) == 32
        assert hashes.setdefault((name, arm), digest) == digest
        assert 0 <= int(row["http_429"]) <= 2
        assert row["status"] == "200"
        case = cases[name]
        assert int(row["description"]) == case.needs_description
        review = prepare(case)
        schema = request_for(review, case.question, arm).response_schema
        decision = schema.model_validate_json(row["decision"])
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
    parser.add_argument("--h14", action="store_true", help="Replay the H14 comparison with B and C")
    replay(h14=parser.parse_args().h14)
