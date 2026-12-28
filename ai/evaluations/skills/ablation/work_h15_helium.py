"""Run a standalone Antigravity review on one synthetic H15 C case."""

import argparse
import json
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal

from pydantic import BaseModel, ValidationError

from evaluations.skills.ablation.work_h12 import LineReview, apply_lines
from evaluations.skills.ablation.work_h13 import request_for
from evaluations.skills.ablation.work_h13_cases import H15_CASES, prepare
from work_management_ai.model_gateway.answer_text import unique_fields

MODEL = "gemini-helium-low"
CASES = {case.key: case for case in H15_CASES}
INTRO = (
    "Complete this standalone Work review using only the inline synthetic records. "
    "No file access, external tools, commands, or other actions. "
    "Return only the structured decision."
)


class _ReviewResult(BaseModel):
    status: Literal["SUCCESS"]
    structured_output: LineReview


def command_for(key: str) -> list[str]:
    case = CASES[key]
    system, data = request_for(prepare(case), case.question, "H15C").items
    assert isinstance(system.content, str) and isinstance(data.content, str)
    return [
        "agy",
        "--model",
        MODEL,
        "--disable-slash-commands",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(LineReview.model_json_schema(), ensure_ascii=False, separators=(",", ":")),
        "--print-timeout",
        "90s",
        "-p",
        "\n\n".join((INTRO, system.content, data.content)),
    ]


def review_case(key: str) -> dict[str, object]:
    """No workspace context, model fallback, retries, or grading in this step."""
    args = command_for(key)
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
    decision = _ReviewResult.model_validate(payload).structured_output
    answer = apply_lines(prepare(CASES[key]), decision)
    return {
        "case": key,
        "model": MODEL,
        "wall_s": elapsed,
        "decision": decision.model_dump(mode="json"),
        "answer": (answer.blocks[0].text or "").strip(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, choices=CASES, help="Run one case using CLI quota")
    try:
        print(json.dumps(review_case(parser.parse_args().live), ensure_ascii=False))
    except (OSError, subprocess.TimeoutExpired, ValidationError, json.JSONDecodeError) as exc:
        parser.exit(1, f"{type(exc).__name__}\n")
    except (ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
