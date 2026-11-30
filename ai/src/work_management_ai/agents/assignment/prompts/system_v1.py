"""Grounded-explanation-only Assignment Agent prompt."""

import json
from typing import Literal

from pydantic import BaseModel

from work_management_ai.agents.shared import agent_system_prompt
from work_management_ai.model_gateway.contracts import ModelMessage

PROMPT_VERSION = "assignment-agent-system-v2"


def build_explanation_messages(
    snapshot: BaseModel,
    *,
    locale: Literal["vi", "en"],
    skill_instructions: str,
) -> tuple[ModelMessage, ...]:
    payload = {
        "locale": locale,
        "verified_deterministic_snapshot": snapshot.model_dump(mode="json"),
        "skill_instructions": skill_instructions,
    }
    return (
        ModelMessage(
            role="system",
            content=agent_system_prompt(
                "Explain only the supplied deterministic snapshot in the requested locale. "
                "Do not infer protected attributes, approval, eligibility, scores, people, "
                "requirements or authority.\n\n"
                "## Output\n"
                "Return only the typed explanation for the supplied result. Copy every required "
                "ID, name, score, workload value and evidence ID exactly. Keep the explanation "
                "within what the snapshot supports."
            ),
        ),
        ModelMessage(role="user", content=json.dumps(payload, ensure_ascii=False, sort_keys=True)),
    )
