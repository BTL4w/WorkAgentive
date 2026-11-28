"""Present application context without implementation version metadata."""

import re

from work_management_ai.runtime.contracts import JsonValue

_RUNTIME_VERSION_FIELDS = frozenset(
    {
        "agent_version",
        "target_agent_version",
        "driver_version",
        "schema_version",
        "skill_version",
        "skill_versions",
        "tool_version",
        "tool_versions",
        "workflow_version",
        "prompt_version",
        "grounding_prompt_version",
        "verifier_version",
        "numeric_verifier_version",
        "semantic_verifier_version",
    }
)


def without_runtime_versions(value: JsonValue) -> JsonValue:
    if isinstance(value, list):
        return [without_runtime_versions(item) for item in value]
    if isinstance(value, dict):
        return {
            key: item.partition("@")[0]
            if key in {"tool_reference", "skill_reference"} and isinstance(item, str)
            else without_runtime_versions(item)
            for key, item in value.items()
            if key not in _RUNTIME_VERSION_FIELDS
        }
    return value


def model_skill_instructions(text: str, tool_references: tuple[str, ...]) -> str:
    for reference in tool_references:
        text = re.sub(
            rf"(?<![\w.-]){re.escape(reference)}(?![\w-])", reference.partition("@")[0], text
        )
    return text
