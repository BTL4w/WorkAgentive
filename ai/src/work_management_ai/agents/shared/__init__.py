"""Shared system instructions for WorkAgentive agents."""

from importlib.resources import files

_GLOBAL_INSTRUCTIONS = (
    files(__package__).joinpath("global_instructions.md").read_text(encoding="utf-8").strip()
)


def agent_system_prompt(instructions: str) -> str:
    """Prepend the shared instructions to the assigned role and task instructions."""
    return f"{_GLOBAL_INSTRUCTIONS}\n\n{instructions}"
