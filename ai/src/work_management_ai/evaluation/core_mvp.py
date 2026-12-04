"""Run each original Core MVP suite and Reporting once; preserve suite-specific semantics."""

import asyncio
import json
import subprocess
import sys
from typing import Any

from .adaptive_hosted import read_hosted_promotion, read_production_promotion
from .adaptive_planning import evaluate_adaptive_matrix, measure_adaptive_postgres
from .orchestrator_tool_loop import evaluate_tool_loop
from .phase5_cases import load_cases
from .phase5_reporting import MockReportingEvaluationGateway, run_reporting_suite
from .planning_review_signals import evaluate_planning_review_signals
from .progressive_planning import evaluate_default_suite

LEGACY_SUITES = (
    "phase2_multi_agent",
    "phase3_assignment",
    "phase4_daily_update",
    "phase4_risk",
    "phase4_daily_update_risk",
)


def evaluate_core_gate(suites: dict[str, bool]) -> bool:
    required = set(LEGACY_SUITES) | {
        "phase5_reporting",
        "progressive_planning",
        "orchestrator_tool_loop",
    }
    return required.issubset(suites) and all(suites[name] for name in required)


def main() -> int:
    reports: dict[str, Any] = {}
    gates: dict[str, bool] = {}
    for name in LEGACY_SUITES:
        process = subprocess.run(
            [sys.executable, "-m", f"work_management_ai.evaluation.{name}"],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        try:
            reports[name] = json.loads(process.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            reports[name] = {"status": "UNMEASURED"}
        gates[name] = process.returncode == 0 and reports[name].get("status") != "UNMEASURED"
    reporting = asyncio.run(run_reporting_suite(load_cases(), MockReportingEvaluationGateway()))
    reports["phase5_reporting"] = reporting.model_dump(mode="json")
    gates["phase5_reporting"] = reporting.gate.passed
    progressive = asyncio.run(evaluate_default_suite())
    reports["progressive_planning"] = progressive.model_dump(mode="json")
    gates["progressive_planning"] = progressive.passed
    candidate = asyncio.run(evaluate_tool_loop())
    reports["orchestrator_tool_loop"] = candidate.model_dump(mode="json")
    gates["orchestrator_tool_loop"] = candidate.passed
    baseline_boundaries = {
        (observation.scenario, observation.locale): observation.status == "PASS"
        for observation in progressive.observations
        if observation.scenario == "stale-approval" and observation.status != "NOT_RUN"
    }
    adaptive = asyncio.run(
        evaluate_adaptive_matrix(
            baseline_boundaries=baseline_boundaries,
            adaptive_boundaries=measure_adaptive_postgres(),
            hosted=read_hosted_promotion(),
            production_status=read_production_promotion(),
        )
    )
    reports["adaptive_planning"] = adaptive.model_dump(mode="json")
    reports["planning_review_signals"] = {
        name: metrics.model_dump(mode="json")
        for name, metrics in evaluate_planning_review_signals().items()
    }
    gates["adaptive_planning_p0"] = adaptive.promotion_status == "PASS"
    passed = evaluate_core_gate(gates)
    print(
        json.dumps(
            {
                "passed": passed,
                "suites": reports,
                "gates": gates,
                "limitations": [
                    "PHASE4_COMBINED_OVERLAPS_DAILY_AND_RISK_COUNTS",
                    "MOCK_PASS_IS_NOT_HOSTED_ACCURACY",
                    "PLANNING_REVIEW_SIGNALS_SYNTHETIC_POLICY_ONLY",
                ],
            },
            sort_keys=True,
        )
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
