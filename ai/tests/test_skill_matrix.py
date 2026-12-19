import json
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from work_management_ai.evaluation.skill_matrix import (
    SKILLS,
    Measurement,
    Review,
    build_matrix,
    report,
)
from work_management_ai.evaluation.skill_trials import WorkScore, p0_gate


def test_p0_matrix() -> None:
    rows = build_matrix("p0", 17)
    assert rows == build_matrix("p0", 17) != build_matrix("p0", 18)
    assert len(rows) == 69
    assert sum(len(r.messages) for r in rows) == 87
    assert sum(len(r.scored_turns) for r in rows) == 72
    assert len({row.pair_id for row in rows}) == 23
    for i in range(0, len(rows), 3):
        group = rows[i : i + 3]
        assert {r.arm for r in group} == set("ABC")
        assert len({(r.pair_id, r.messages, r.scored_turns) for r in group}) == 1
    for i in range(3):
        assert sorted(Counter(r.arm for r in rows[i::3]).values()) == [7, 8, 8]
    for arm in "ABC":
        assert (
            sum(r.case_id == "sao:B" and r.scored_turns == (2,) and r.arm == arm for r in rows) == 5
        )
    assert all(r.scored_turns == (1, 2) for r in rows if r.case_id == "t17:follow")
    assert "merchant sandbox" not in json.dumps([r.model_dump() for r in rows])


def test_thresholds() -> None:
    a, c = WorkScore(8, 8, 3, 0), WorkScore(8, 10, 3, 0)
    assert p0_gate(a, c, c, replay_equal=True) == "PASS"
    assert p0_gate(a, a, c, replay_equal=True) == "REPEAT"
    assert p0_gate(a, a, c, replay_equal=False) == "HOLD"
    assert p0_gate(a, a, c, replay_equal=True, permissions_ok=False) == "HOLD"
    assert p0_gate(a, a, c, replay_equal=False, complete=False) == "INCOMPLETE"
    for b in [WorkScore(6, 10, 3, 0), WorkScore(8, 10, 5, 0)]:
        assert p0_gate(a, b, c, replay_equal=True) == "REPEAT"
    for below in [WorkScore(7, 10, 3, 0), WorkScore(8, 9, 3, 0), WorkScore(8, 10, 2, 0)]:
        assert p0_gate(a, c, below, replay_equal=True) == "HOLD"


def sample() -> tuple[list[Measurement], list[Review]]:
    measurements: list[Measurement] = []
    reviews: list[Review] = []
    for i, case in enumerate(build_matrix("p0", 17)):
        assert case.arm in ("A", "B", "C")
        for n in range(1, len(case.messages) + 1):
            identifier = f"{len(measurements):012x}"
            measurements.append(
                Measurement(
                    pair_id=case.pair_id,
                    arm=case.arm,
                    turn=n,
                    turn_id=identifier,
                    job_id=identifier,
                    conversation=f"{i:012x}",
                    job="COMPLETED",
                    stop="ANSWERED",
                    interrupted=False,
                    data_before="a" * 64,
                    data_after="a" * 64,
                    worker_hash="f" * 64,
                    reference_date=date(2026, 12, 19),
                    prompt="orchestrator-tool-loop.v16",
                    agent="1",
                    work="1.3.0" if case.arm == "A" else "1.4.0",
                    pin_hash=("b" if case.arm == "A" else "c") * 64,
                    provider="mock",
                    model="offline",
                    payload_hashes=["d" * 64],
                    guided_requests=int(case.arm != "A"),
                    receipts=int(case.arm == "C"),
                    receipt_ok=True,
                    requests=1,
                    calls=1,
                    reads=1,
                    duplicates=0,
                    pending=0,
                    tokens_in=2,
                    tokens_out=1,
                    cost_usd=Decimal("0.01"),
                    seconds=1,
                )
            )
            if n in case.scored_turns:
                t17 = case.case_id.startswith("t17:")
                reviews.append(
                    Review(
                        turn_id=identifier,
                        review="pass" if t17 else "",
                        cause_source=""
                        if t17
                        else ("fail" if case.arm == "A" and case.repeat == 1 else "Work"),
                        both_branches="" if t17 else "pass",
                        permissions="pass",
                    )
                )
    return measurements, reviews


def test_blind_grades_and_failures() -> None:
    rows = build_matrix("p0", 17)
    measurements, reviews = sample()
    reviews.reverse()
    result = report(rows, measurements, reviews, replay_equal=True)
    assert result["decision"] == "PASS"
    assert '"cost_usd": "0.29"' in json.dumps(result["A"])
    next(m for m in measurements if m.arm == "C" and "t17" in m.pair_id).job = "FAILED"
    assert report(rows, measurements, reviews, replay_equal=True)["decision"] == "HOLD"
    reviews[0].permissions = "fail"
    assert report(rows, measurements, reviews, replay_equal=True)["permission_failures"]
    assert report(rows, measurements, reviews[:-1], replay_equal=False)["decision"] == "INCOMPLETE"


@pytest.mark.parametrize(
    "field,value",
    [
        ("data_after", "f" * 64),
        ("worker_hash", "b" * 64),
        ("pin_hash", "e" * 64),
        ("model", "other"),
        ("turn_id", "000000000000"),
        ("pending", 1),
        ("receipts", 0),
        ("payload_hashes", []),
        ("pair_id", "wrong"),
        ("conversation", "000000000000"),
    ],
)
def test_unreconciled(field: str, value: object) -> None:
    rows = build_matrix("p0", 17)
    measurements, reviews = sample()
    setattr(next(m for m in measurements if m.arm == "C"), field, value)
    assert report(rows, measurements, reviews, replay_equal=True)["decision"] == "INCOMPLETE"


def test_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from work_management_ai.evaluation.skill_matrix import main

    args = ["matrix", "--stage", "p0", "--seed", "17"]
    monkeypatch.setattr("sys.argv", [*args, "--dry-run"])
    main()
    assert capsys.readouterr().out == (SKILLS / "p0-dry-run.json").read_text()
    metrics = tmp_path / "m.jsonl"
    csv = tmp_path / "r.csv"
    measurements, reviews = sample()
    metrics.write_text("".join(m.model_dump_json() + "\n" for m in measurements))
    csv.write_text(
        "turn_id,review,cause_source,both_branches,permissions\n"
        + "".join(
            f"{r.turn_id},{r.review},{r.cause_source},{r.both_branches},{r.permissions}\n"
            for r in reviews
        )
    )
    monkeypatch.setattr(
        "sys.argv",
        [*args, "--measurements", str(metrics), "--reviews", str(csv), "--replay", "equal"],
    )
    main()
    assert json.loads(capsys.readouterr().out)["decision"] == "PASS"
    metrics.write_text(metrics.read_text().replace('"cost_usd":"0.01"', '"cost_usd":null', 1))
    main()
    incomplete = json.loads(capsys.readouterr().out)
    assert incomplete["decision"] == "INCOMPLETE"
    assert incomplete["errors"] == ["measurements line 1 — cost_usd"]
