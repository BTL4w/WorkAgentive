"""A/B/C controlled worker trials. Six independent shards on an isolated cluster."""

import argparse
import asyncio
from collections.abc import Iterator
from pathlib import Path

from tests.parallel_t0 import main
from tests.parallel_t4 import MODES
from tests.parallel_t16 import DELAYS, SHARDS, TRIALS

ORDERS = ("ABC", "BCA", "CAB", "CBA", "BAC", "ACB")


def schedule(shard: int) -> Iterator[tuple[str, int, int, str]]:
    if not 0 <= shard < SHARDS:
        raise ValueError("invalid shard")
    for trial in range(1, TRIALS + 1):
        for half in range(2):
            slot = (shard + SHARDS * half + trial - 1) % 12
            case, delay = tuple(MODES)[slot % len(MODES)], DELAYS[slot % len(DELAYS)]
            # Three complete cycles, then two different rotations per case.
            order = ORDERS[3 * (((trial - 1) // 3 + slot // 3) % 2) + (trial - 1 + slot) % 3]
            for mode in order:
                yield case, delay, trial, mode


async def run(shard: int, log: Path) -> None:
    for case, delay, trial, mode in schedule(shard):
        await main(
            comparison=case,
            parallel=MODES[case] if mode != "A" else "",
            grouped_sequential=mode == "B",
            trial_number=trial,
            profile=True,
            model_delay_ms=delay,
            wait_log=log,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shard", type=int, choices=range(SHARDS))
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    asyncio.run(run(args.shard, args.log))
