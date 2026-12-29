"""Compare scripted worker modes on an isolated T4 integration database."""

import argparse
import asyncio

from tests.parallel_t0 import main

MODES = {"work-work": "work", "risk-risk": "risk", "work-risk": "mixed", "dependent": "mixed"}


async def compare(
    case: str, trials: int, profile: bool = False, access_detail: bool = False
) -> None:
    for trial in range(1, trials + 1):
        first = trial % 2 == 0
        for enabled in (first, not first):
            await main(
                parallel=MODES[case] if enabled else "",
                comparison=case,
                trial_number=trial,
                profile=profile,
                access_detail=access_detail,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=MODES)
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument(
        "--access-detail", action="store_true", help="Profile nested reference checks as well"
    )
    args = parser.parse_args()
    asyncio.run(compare(args.case, args.trials, args.profile, args.access_detail))
