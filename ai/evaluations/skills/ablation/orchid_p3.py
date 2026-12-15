"""Recompute three bilingual Orchid rounds with separate collection and synthesis metrics."""

import json
from pathlib import Path
from random import Random
from statistics import median
from typing import Literal, Self

from pydantic import Field, model_validator

from .orchid_scorecard import P3_ARMS, Row, summarize


def schedule() -> list[tuple[int, str, str]]:
    rng = Random(75219)
    cases: list[tuple[int, str, str]] = []
    for repetition in (1, 2, 3):
        group = [(repetition, arm, locale) for arm in P3_ARMS for locale in ("vi", "en")]
        rng.shuffle(group)
        cases.extend(group)
    return cases


class Run(Row):
    repetition: Literal[1, 2, 3]
    body_sha256: str | None = Field(pattern="^[a-f0-9]{64}$")
    work_guidance: tuple[bool, ...] = Field(max_length=5)
    input_tokens: tuple[int, ...]
    output_tokens: tuple[int, ...]
    elapsed_ms: int = Field(ge=0)
    failures: tuple[str, ...] = ()

    @model_validator(mode="after")
    def check_trace(self) -> Self:
        requests = len(self.request_usd)
        work = len(self.work_guidance)
        if (
            len(self.input_tokens) != requests
            or len(self.output_tokens) != requests
            or any(n < 0 for n in (*self.input_tokens, *self.output_tokens))
            or requests - work not in (0, 1)
            or (self.trial.answer_digest is not None and requests == work)
        ):
            raise ValueError("Mismatched model usage")
        if (self.arm == "A") != (self.body_sha256 is None) or (
            self.arm == "A" and any(self.work_guidance)
        ):
            raise ValueError("Invalid guidance assignment")
        return self


def summarize_runs(runs: list[Run]) -> dict[str, dict[str, int | float | str]]:
    """Require a complete comparison before reporting any per-arm results."""
    if [(r.repetition, r.arm, r.locale) for r in runs] != schedule():
        raise ValueError("Expected the complete P3 schedule in assignment order")
    for repetition in (1, 2, 3):
        summarize([r for r in runs if r.repetition == repetition], include_release=True)
    results: dict[str, dict[str, int | float | str]] = {}
    for arm in P3_ARMS:
        rows = [r for r in runs if r.arm == arm]
        if len({r.body_sha256 for r in rows}) != 1:
            raise ValueError("Guidance changed within an arm")
        results[arm] = dict(
            evidence=sum(r.trial.scope_ok and r.trial.evidence_ok for r in rows),
            citations=sum(r.trial.citations_ok for r in rows),
            passed_vi=sum(r.trial.passed(r.review) for r in rows if r.locale == "vi"),
            passed_en=sum(r.trial.passed(r.review) for r in rows if r.locale == "en"),
            tools=sum(len(r.trial.tools) for r in rows),
            work_requests=sum(len(r.work_guidance) for r in rows),
            guided=sum(sum(r.work_guidance) for r in rows),
            work_input=sum(sum(r.input_tokens[: len(r.work_guidance)]) for r in rows),
            work_output=sum(sum(r.output_tokens[: len(r.work_guidance)]) for r in rows),
            work_usd=str(sum(sum(r.request_usd[: len(r.work_guidance)]) for r in rows)),
            total_usd=str(sum(sum(r.request_usd) for r in rows)),
            median_ms=median(r.elapsed_ms for r in rows),
        )
    return results


if __name__ == "__main__":
    path = Path(__file__).with_name("orchid-p3.jsonl")
    runs = [Run.model_validate_json(line) for line in path.read_text().splitlines()]
    print(json.dumps(summarize_runs(runs), indent=2))
