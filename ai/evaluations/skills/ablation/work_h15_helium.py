"""Run a standalone Antigravity review on one synthetic H15 C case."""

import argparse
import json
import subprocess
from collections.abc import Callable, Collection
from hashlib import sha256
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal

from pydantic import BaseModel, ValidationError

from evaluations.skills.ablation.work_h12 import LineReview, apply_lines
from evaluations.skills.ablation.work_h13 import request_for
from evaluations.skills.ablation.work_h13_cases import H15_CASES, prepare
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.model_gateway.answer_text import unique_fields
from work_management_ai.model_gateway.tool_contracts import ToolItem

MODEL = "gemini-helium-low"
CASES = {case.key: case for case in H15_CASES}
INTRO = (
    "Complete this standalone Work review using only the inline synthetic records. "
    "No file access, external tools, commands, or other actions. "
    "Return only the structured decision."
)


class _ReviewResult(BaseModel):
    status: Literal["SUCCESS"]
    structured_output: dict[str, object]


class ReviewRejected(ValueError):
    """Keep the validated decision for replay when local edit checks reject it."""

    def __init__(self, code: str, record: dict[str, object]) -> None:
        super().__init__(code)
        self.record = {**record, "answer": None, "error": code}


def command_for(key: str) -> list[str]:
    case = CASES[key]
    return review_command(prepare(case), case.question)


def review_command(
    review: WorkReview, question: str, *, arm: Literal["H15C", "H19"] = "H15C"
) -> list[str]:
    return structured_command(request_for(review, question, arm).items, LineReview)


def structured_command(items: tuple[ToolItem, ...], schema: type[BaseModel]) -> list[str]:
    system, data = items
    assert isinstance(system.content, str) and isinstance(data.content, str)
    return [
        "agy",
        "--model",
        MODEL,
        "--disable-slash-commands",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(schema.model_json_schema(), ensure_ascii=False, separators=(",", ":")),
        "--print-timeout",
        "90s",
        "-p",
        "\n\n".join((INTRO, system.content, data.content)),
    ]


def review_case(key: str) -> dict[str, object]:
    case = CASES[key]
    return run_review(key, prepare(case), case.question)


def run_review(
    key: str, review: WorkReview, question: str, *, arm: Literal["H15C", "H19"] = "H15C"
) -> dict[str, object]:
    """No workspace context, model fallback, retries, or grading in this step."""
    args = review_command(review, question, arm=arm)
    return run_decision(key, args, LineReview, lambda decision: apply_lines(review, decision))


def run_decision[T: BaseModel](
    key: str, args: list[str], schema: type[T], apply: Callable[[T], ModelFinalResponse]
) -> dict[str, object]:
    decision, record = structured_decision(key, args, schema)
    try:
        answer = apply(decision)
    except ValueError as exc:
        if not str(exc).startswith("WORK_REVIEW_"):
            raise
        raise ReviewRejected(str(exc), record) from exc
    return {**record, "answer": (answer.blocks[0].text or "").strip()}


def structured_decision[T: BaseModel](
    key: str, args: list[str], schema: type[T]
) -> tuple[T, dict[str, object]]:
    with TemporaryDirectory() as folder:
        start = monotonic()
        result = subprocess.run(
            args,
            cwd=folder,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=110,
            check=False,
        )
        elapsed = round(monotonic() - start, 3)
    if result.returncode:
        raise RuntimeError(f"AGY_EXIT_{result.returncode}")
    # The response text can include intermediate attempts. Only use the final object.
    payload = json.loads(result.stdout, object_pairs_hook=unique_fields)
    decision = schema.model_validate(_ReviewResult.model_validate(payload).structured_output)
    record: dict[str, object] = {
        "case": key,
        "model": MODEL,
        "command_sha256": sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest(),
        "wall_s": elapsed,
        "decision": decision.model_dump(mode="json"),
    }
    return decision, record


def run_cli(
    description: str | None,
    cases: Collection[str],
    reviewer: Callable[[str], dict[str, object]],
) -> None:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--live", required=True, choices=cases, help="Run one case using CLI quota")
    try:
        print(json.dumps(reviewer(parser.parse_args().live), ensure_ascii=False))
    except ReviewRejected as exc:
        print(json.dumps(exc.record, ensure_ascii=False))
        parser.exit(1, f"{exc}\n")
    except (OSError, subprocess.TimeoutExpired, ValidationError, json.JSONDecodeError) as exc:
        parser.exit(1, f"{type(exc).__name__}\n")
    except (ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    run_cli(__doc__, CASES, review_case)
