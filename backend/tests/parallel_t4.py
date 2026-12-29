"""Compare scripted worker modes on an isolated T4 integration database."""

import argparse
import asyncio

from tests.parallel_t0 import main

MODES = {"work-work": "work", "risk-risk": "risk", "work-risk": "mixed", "dependent": "mixed"}


async def compare(case: str, trials: int) -> None:
    for trial in range(1, trials + 1):
        first = trial % 2 == 0
        for enabled in (first, not first):
            await main(parallel=MODES[case] if enabled else "", comparison=case, trial_number=trial)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=MODES)
    parser.add_argument("--trials", type=int, default=20)
    args = parser.parse_args()
    asyncio.run(compare(args.case, args.trials))
