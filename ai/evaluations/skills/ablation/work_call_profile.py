"""Reconcile the saved v18/v19 HTTP ledger with worker runs, without provider access."""

import argparse
import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STAGES = {
    "root": "Orchestrator",
    "InvestigationFinal": "Work",
    "ProjectRiskFinal": "Work",
    "RiskInvestigationSelection": "Risk",
    "WorkAnswerReview": "Review",
}
type Row = dict[str, str]


def total(rows: list[Row], field: str) -> Decimal:
    return sum((Decimal(r[field]) for r in rows if r[field]), start=Decimal(0))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", help="Print an individual trace, including a setup turn.")
    args = parser.parse_args()
    with (BASE / "v19-live-runs.csv").open(encoding="utf-8") as stream:
        runs = {r["run"]: r for r in csv.DictReader(stream)}
    traces: dict[str, list[Row]] = defaultdict(list)
    with (BASE / "v19-live-attempts.csv").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["trial"] != "3-interrupted":
                traces[row["run"]].append(row)

    assert len(runs) == 24 and runs.keys() == traces.keys()
    groups: dict[str, list[Row]] = defaultdict(list)
    for key, run in runs.items():
        trace = traces[key]
        assert len(trace) == int(run["http_attempts"])
        assert sum(bool(r["usd"]) for r in trace) == int(run["receipts"])
        assert total(trace, "usd") == Decimal(run["known_usd"])
        for step, row in enumerate(trace, 1):
            assert (row["step"], row["version"], row["trial"], row["case"]) == (
                str(step),
                run["prompt"],
                run["trial"],
                run["case"],
            )
            if run["case"] != "one-7":
                groups[STAGES[row["stage"]]].append(row)

    if args.run:
        if args.run not in traces:
            parser.error("Unknown run ID")
        print("step stage seconds input output reason usd")
        for row in traces[args.run]:
            print(
                *(row[k] or "-" for k in ("step", "stage", "sec", "prompt", "completion")),
                row["error"] or row["finish"],
                row["usd"] or "-",
            )
        return

    print("stage attempts missing seconds input output reasoning known_usd")
    for stage, rows in sorted(groups.items()):
        print(
            stage,
            len(rows),
            sum(not r["usd"] for r in rows),
            *(total(rows, k) for k in ("sec", "prompt", "completion", "reasoning", "usd")),
        )


if __name__ == "__main__":
    main()
