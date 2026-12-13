"""Check and summarize reviewed T17 batches. No model calls or free-text grading."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median
from typing import Literal

from pydantic import BaseModel, Field

DIRECTORY = Path(__file__).resolve().parents[3] / "evaluations" / "t17"


class Turn(BaseModel):
    batch: int = Field(ge=1)
    case: str
    conversation: str = Field(min_length=1)
    turn: int = Field(ge=1)
    prompt: str = Field(min_length=1)
    job: Literal["COMPLETED", "FAILED"]
    stop: str
    seconds: float = Field(ge=0, allow_inf_nan=False)
    reads: int = Field(ge=0)
    duplicates: int = Field(ge=0)
    pending: int = Field(ge=0)
    review: Literal["pass", "fail"]


def summarize(turns: list[Turn], lengths: dict[str, int]) -> dict[str, object]:
    """Count all turns, but credit a conversation only when all its turns pass."""
    if not lengths or min(lengths.values()) < 1:
        raise ValueError("Each case needs at least one prompt")
    if not turns or len({row.prompt for row in turns}) != 1:
        raise ValueError("Expected one prompt version and at least one complete batch")
    groups: dict[tuple[int, str], dict[int, Turn]] = {}
    conversations: dict[str, tuple[int, str]] = {}
    for row in turns:
        key = (row.batch, row.case)
        if row.duplicates > row.reads or row.pending:
            raise ValueError("Invalid read counts or unsettled requests")
        if row.case not in lengths or row.turn in groups.setdefault(key, {}):
            raise ValueError("Unexpected case or duplicate turn")
        if conversations.setdefault(row.conversation, key) != key:
            raise ValueError("Conversation reused across cases")
        groups[key][row.turn] = row

    batches = {row.batch for row in turns}
    passed = dict.fromkeys(lengths, 0)
    for batch in batches:
        for case, count in lengths.items():
            rows = groups.get((batch, case), {})
            if set(rows) != set(range(1, count + 1)):
                raise ValueError(f"Incomplete batch {batch}, case {case}")
            if len({r.conversation for r in rows.values()}) != 1:
                raise ValueError("Follow-up switched conversations")
            if all(r.job == "COMPLETED" and r.review == "pass" for r in rows.values()):
                passed[case] += 1

    return {
        "prompt": turns[0].prompt,
        "batches": len(batches),
        "cases": len(groups),
        "passed_cases": sum(passed.values()),
        "passes_by_case": passed,
        "turns": len(turns),
        "answered": sum(r.job == "COMPLETED" and r.stop == "ANSWERED" for r in turns),
        "median_seconds": median(r.seconds for r in turns),
        "max_seconds": max(r.seconds for r in turns),
        "duplicates": sum(r.duplicates for r in turns),
        "reads": sum(r.reads for r in turns),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="?", default=DIRECTORY / "results.csv")
    args = parser.parse_args()
    prompts = json.loads((DIRECTORY / "prompts.json").read_text())
    with Path(args.results).open(newline="") as source:
        turns = [Turn.model_validate(row) for row in csv.DictReader(source)]
    print(json.dumps(summarize(turns, {k: len(v) for k, v in prompts.items()}), indent=2))


if __name__ == "__main__":
    main()
