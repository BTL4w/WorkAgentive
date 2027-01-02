"""Compare GUI.9 weekly JSON with the lossless model projection. No provider calls."""

import json
from argparse import ArgumentParser
from statistics import median
from timeit import repeat

from tokenizers import Tokenizer

from work_management_ai.runtime.session_history import _workload_table


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("tokenizer", help="Local tokenizer.json")
    tokenizer = Tokenizer.from_file(parser.parse_args().tokenizer)
    for count in (1, 12, 100):
        source = {
            "current_workload": {
                "week": 1,
                "project_tasks": 9,
                "rows": [
                    {
                        "member": f"Member {i}",
                        "allocated": i,
                        "capacity": 40,
                        "unknown_efforts": i % 2,
                    }
                    for i in range(count)
                ],
            }
        }

        def payload(compact: bool, data=source) -> str:
            return json.dumps(_workload_table(data) if compact else data, separators=(",", ":"))

        for compact in (False, True):
            tokens = len(tokenizer.encode(payload(compact), add_special_tokens=False).ids)
            elapsed = median(repeat(lambda compact=compact: payload(compact), number=100, repeat=5))
            print(
                count, "V2" if compact else "V1", tokens, "tokens", round(elapsed * 10000, 1), "us"
            )


if __name__ == "__main__":
    main()
