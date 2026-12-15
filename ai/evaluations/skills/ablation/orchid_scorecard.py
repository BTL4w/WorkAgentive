"""Verify reviewed Orchid runs offline. Incomplete answers stay in the denominator."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .orchid_trial import Review, Trial

P3_ARMS = (*"ABCDEF", "release")


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    arm: Literal["A", "B", "C", "D", "E", "F", "release"]
    locale: Literal["vi", "en"]
    trial: Trial
    review: Review | None
    request_usd: tuple[Decimal, ...] = Field(max_length=6)


def summarize(rows: list[Row], *, include_release: bool = False) -> dict[str, int | str]:
    arms = P3_ARMS if include_release else tuple("ABCDEF")
    expected = {(arm, locale) for arm in arms for locale in ("vi", "en")}
    if len(rows) != len(expected) or {(r.arm, r.locale) for r in rows} != expected:
        raise ValueError(f"Expected one VI and EN trial for each arm in {arms}")
    for row in rows:
        if bool(row.trial.answer_digest) != bool(row.review):
            raise ValueError("Review all rendered answers and only those answers")
        if any(not value.is_finite() or value < 0 for value in row.request_usd):
            raise ValueError("Invalid request charge")
    return dict(
        trials=len(rows),
        evidence=sum(r.trial.evidence_ok and r.trial.scope_ok for r in rows),
        rendered=sum(r.trial.answer_digest is not None for r in rows),
        wording_fallbacks=sum(r.trial.wording_fallback is not None for r in rows),
        citations=sum(r.trial.citations_ok for r in rows),
        language=sum(r.review is not None and r.review.language for r in rows),
        content=sum(
            r.review is not None and r.review.content_ok and not r.trial.omitted_unfinished
            for r in rows
        ),
        passed=sum(r.trial.passed(r.review) for r in rows),
        requests=sum(len(r.request_usd) for r in rows),
        usd=str(sum(sum(r.request_usd) for r in rows)),
    )


if __name__ == "__main__":
    path = Path(__file__).with_name("orchid-p0.jsonl")
    print(
        json.dumps(
            summarize([Row.model_validate_json(line) for line in path.read_text().splitlines()])
        )
    )
