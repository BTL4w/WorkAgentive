"""Replay up to ten authorized demo snapshots without changing any saved assessments."""

import argparse
import asyncio
import json
import sys
from collections.abc import Iterable

from app.core.config import Settings
from app.modules.planning_runs.adapters.ai_runtime import build_model_gateway
from app.modules.risk.adapters.repository import input_hash
from app.modules.risk.domain.assessments import RiskInputs, risk_band
from work_management_ai.agents.risk.assessment import RiskAssessmentAgent
from work_management_ai.model_gateway.errors import ModelGatewayError


def load_cases(lines: Iterable[str], model: str) -> list[RiskInputs]:
    cases: list[RiskInputs] = []
    for line in lines:
        row = json.loads(line)
        inputs = RiskInputs.model_validate(row["snapshot"])
        if row["model"] != model or row["hash"] != input_hash(inputs):
            raise ValueError("Snapshot or model differs from baseline")
        if len(cases) >= 10 or any(case.task_id == inputs.task_id for case in cases):
            raise ValueError("Expected at most ten distinct tasks")
        cases.append(inputs)
    if not cases:
        raise ValueError("Missing baseline")
    return cases


async def replay(agent: RiskAssessmentAgent, cases: list[RiskInputs]) -> None:
    for trial in range(1, 4):
        for index, inputs in enumerate(cases, 1):
            result: dict[str, object] = {"case": index, "trial": trial}
            try:
                judgment, model = await agent.assess(inputs)
                result.update(model=model, score=judgment.score, band=risk_band(judgment.score))
                result["observations"] = len(judgment.observations)
                result["capacity_cited"] = any(
                    fact.kind == "CAPACITY" and fact.id in observation.source_ids
                    for fact in inputs.facts
                    for observation in judgment.observations
                )
            except (ModelGatewayError, ValueError) as error:
                result["error"] = type(error).__name__
            print(json.dumps(result, default=str), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Send snapshots to the configured model"
    )
    args = parser.parse_args()
    settings = Settings()
    if settings.ai_provider not in ("openrouter", "openai"):
        parser.error("Configure the original live provider")
    snapshots = load_cases(sys.stdin, f"{settings.ai_provider}:{settings.ai_model}")
    if args.live:
        asyncio.run(replay(RiskAssessmentAgent(build_model_gateway(settings)), snapshots))
    else:
        print(f"Validated {len(snapshots)} snapshots. No requests sent.")
