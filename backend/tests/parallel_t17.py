"""Run T17 on a private test cluster logging lock waits with a [%p] prefix."""

import argparse
import asyncio
from collections.abc import Iterator
from pathlib import Path

from tests.parallel_t0 import main
from tests.parallel_t4 import MODES

CASES = (("work-risk", 0), ("risk-risk", 1500))


def schedule(shard: int | None) -> Iterator[tuple[str, int, int, bool, bool]]:
    """One process: two pairs per case and an untraced control. Six: one pair per case each."""
    if shard is not None and shard not in range(6):
        raise ValueError("invalid shard")
    for trial in (1, 2) if shard is None else (shard + 1,):
        for case, delay in CASES[:: 1 if trial % 2 else -1]:
            for enabled in (trial % 2 == 0, trial % 2 != 0):
                if shard is None and delay == 0 and trial == 1:
                    yield case, delay, trial, enabled, False
                yield case, delay, trial, enabled, True
                if shard is None and delay == 0 and trial == 2:
                    yield case, delay, trial, enabled, False


async def run(log: Path, shard: int | None) -> None:
    if not await asyncio.to_thread(log.is_file):
        raise ValueError("expected a PostgreSQL log")
    for case, delay, trial, enabled, trace in schedule(shard):
        await main(
            comparison=case,
            parallel=MODES[case] if enabled else "",
            trial_number=trial,
            profile=True,
            model_delay_ms=delay,
            sql_log=log if trace else None,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--shard", type=int, choices=range(6))
    args = parser.parse_args()
    asyncio.run(run(args.log, args.shard))
