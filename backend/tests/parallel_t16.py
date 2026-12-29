"""Controlled model latency on the T15 worker. Run each shard in its own process."""

import argparse
import asyncio
from collections.abc import Iterator

from tests.parallel_t0 import main
from tests.parallel_t4 import MODES

DELAYS = (0, 500, 1500)
TRIALS = 20
SHARDS = 6


def schedule(shard: int) -> Iterator[tuple[str, int, int, bool]]:
    """Each trial covers 12 conditions, two per process. Alternate mode order per pair."""
    if not 0 <= shard < SHARDS:
        raise ValueError("invalid shard")
    cases = tuple(MODES)
    for trial in range(1, TRIALS + 1):
        for half in range(2):
            # The periods 4 and 3 are coprime. Twelve slots visit each combination once.
            slot = shard + SHARDS * half + trial - 1
            case, delay = cases[slot % len(cases)], DELAYS[slot % len(DELAYS)]
            first = trial % 2 == 0
            for enabled in (first, not first):
                yield case, delay, trial, enabled


async def run(shard: int) -> None:
    for case, delay, trial, enabled in schedule(shard):
        await main(
            comparison=case,
            parallel=MODES[case] if enabled else "",
            trial_number=trial,
            profile=True,
            model_delay_ms=delay,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shard", type=int, choices=range(SHARDS))
    asyncio.run(run(parser.parse_args().shard))
