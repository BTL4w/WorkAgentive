"""Compare the saved Orchid runs without invoking a provider."""

import json
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Any

BASE = Path(__file__).parent
type Row = dict[str, Any]


def load(
    name: str, expected_input: int, tool_limit: int = 3
) -> dict[tuple[str, str, str, int], Row]:
    trials: dict[tuple[str, str, str, int], Row] = {}
    for line in (BASE / name).read_text(encoding="utf-8").splitlines():
        row = json.loads(line, parse_float=Decimal)
        key = row["stage"], row["locale"], row["arm"], row["rep"]
        assert key not in trials
        first = row["trace"][0]
        assert (first["input_left"], first["output_left"]) == (expected_input, 4000)
        assert len(row["request_usd"]) == len(row["hashes"]) <= 5
        assert first["read_slots"] == tool_limit
        assert len(row["tools"]) <= tool_limit
        trials[key] = row
    assert len(trials) == 60
    return trials


def lost_reads(row: Row) -> bool:
    # Exclude forced final steps and repair attempts. A step that stopped
    # before a request was built has no offered field.
    return any(
        t["read_slots"] > 0 and t.get("offered") == [] and t["step"] < 5 and not t["repair"]
        for t in row["trace"]
    )


def summarize(rows: list[Row]) -> None:
    strict = (
        sum(r["passed"] and r["project_ok"] for r in rows)
        if all("project_ok" in r for r in rows)
        else "n/a"
    )
    print(
        len(rows),
        sum(r["passed"] for r in rows),
        strict,
        sum(map(lost_reads, rows)),
        sum(len(r["tools"]) for r in rows),
        sum(len(r["hashes"]) for r in rows),
        sum(sum(r["request_usd"]) for r in rows),
    )


def main() -> None:
    old = load("trials.jsonl", 24_000)
    new = load("trials-512k.jsonl", 508_000)
    expanded = load("trials-512k-8tools.jsonl", 508_000, 8)
    assert old.keys() == new.keys() == expanded.keys()
    assert all(old[k]["hashes"][0] == new[k]["hashes"][0] for k in old)
    print("stage locale budget trials passed strict lost_reads tools model_calls usd")
    for stage, locale in (("screen", "vi"), ("confirm", "vi"), ("confirm", "en")):
        for budget, group in (("28k/3", old), ("512k/3", new), ("512k/8", expanded)):
            print(stage, locale, budget, end=" ")
            summarize([r for k, r in group.items() if k[:2] == (stage, locale)])
    for calls, data in ((3, new), (8, expanded)):
        usage(calls, list(data.values()))


def usage(calls: int, rows: list[Row]) -> None:
    totals: list[int] = []
    for row in rows:
        assert 0 <= row["input_used"] <= 508_000 and 0 <= row["output_used"] <= 4_000
        totals.append(row["input_used"] + row["output_used"])
    print(f"512k/{calls} cumulative tokens per trial (median, max)", median(totals), max(totals))


if __name__ == "__main__":
    main()
