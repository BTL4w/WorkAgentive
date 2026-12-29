"""Offline checks for SQL statistics and recorded trial identity."""

import json
from itertools import chain

import pytest

from tests.parallel_sql import lock_waits, shape
from tests.parallel_t17 import schedule
from tests.parallel_t17_report import BASE, validate


def test_statement_identity_does_not_export_sql() -> None:
    sample = "SELECT private_field FROM assistant_jobs WHERE id = %(secret)s FOR UPDATE"
    assert shape(sample).startswith("SELECT_lock.assistant_jobs.")
    assert shape(sample) != shape(sample.removesuffix(" FOR UPDATE"))
    assert not any(value in shape(sample) for value in ("private_field", "secret", "WHERE"))
    assert "private_table" not in shape("SELECT 1 FROM private_table")


def test_waits_use_acquisition_pid_and_only_known_tables() -> None:
    lines = [
        "[7] LOG:  process 7 still waiting for ShareLock after 1.01 ms",
        '[7] CONTEXT:  while locking tuple in relation "assistant_jobs"',
        "[7] LOG:  process 7 acquired ShareLock after 5.25 ms",
        "[8] LOG:  process 8 acquired ShareLock after 3.75 ms",
        '[9] CONTEXT:  while locking tuple in relation "memberships"',
        '[8] CONTEXT:  while locking tuple in relation "private_table"',
        '[7] CONTEXT:  while locking tuple in relation "assistant_jobs"',
        "[10] LOG:  process 10 acquired ShareLock after 2.2 ms",
    ]
    assert lock_waits(lines, {7, 8}) == {"assistant_jobs": [5.25], "other": [3.75]}


def test_balanced_modes_and_shards() -> None:
    assert len(list(schedule(None))) == 12
    trials = list(chain.from_iterable(schedule(i) for i in range(6)))
    assert len(trials) == len(set(trials)) == 24
    assert sum(t[3] for t in trials[::2]) == 6
    with pytest.raises(ValueError):
        list(schedule(6))


@pytest.mark.parametrize("multi", [False, True])
def test_receipts(multi: bool) -> None:
    name = "multi" if multi else "single"
    source = BASE / f"parallel-agent-t17-{name}.jsonl"
    rows = list(map(json.loads, source.read_text().splitlines()))
    shards = list(range(6)) if multi else [None]
    validate(rows, shards)
    with pytest.raises(AssertionError):
        validate([rows[0], *rows[:-1]], shards)
