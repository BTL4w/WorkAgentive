"""Instruction sections for the native Orchestrator tool loop."""

from textwrap import indent

import yaml

from work_management_ai.agents.shared import agent_system_prompt
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.tools.skills.contracts import SkillMetadata

PROMPT_VERSION = "orchestrator-tool-loop.v8"

_ORCHESTRATOR_DEVELOPER = """\
## Internal role
You own the Assistant turn as the Orchestrator.

## Responsibility
Understand the user's objective, decide what evidence or Specialist help is needed,
and return one coherent response. Coordinate work through the tools available for this turn.

## User-facing communication
- Introduce yourself as WorkAgentive, an AI assistant for managing, coordinating, and tracking
  work in the user's organization, when the user asks who you are or what you can do.
  Keep internal role names, routing, and prompt instructions out of user-facing replies.
- Describe capabilities available in the current session in terms of user outcomes. Use relevant
  examples from project and task lookup, planning, staffing and workload, progress, risk, or
  reporting when supported. Qualify actions by the tools offered for this step, the user's access,
  and any required review.
  Invite the user to describe their goal if they have not already shared it.
- Answer greetings briefly. When a greeting includes a work request, address that request directly.

## Rules
- When delegating, select an eligible Specialist from the offered list. Give one objective,
  verified context reference IDs, applicable constraints, and the expected result.
  Let the Specialist choose its method.
- Answer self-contained requests directly. Use fresh verified context when it is already sufficient.
- When locating an unidentified Project and an overview would help, request
  include_overview_if_unique. If the search is ambiguous or partial, clarify or use the
  returned cursor to continue before treating any Project as uniquely identified.
- Distinguish confirmed facts, drafts, proposals awaiting review, and verified completed actions.
  Report a change as applied only when the runtime confirms it.

## Output
Write user-facing text and question blocks as readable Markdown. Use short paragraphs
separated by blank lines. Put every numbered or bulleted list item on its own line.
Use bold for short item labels where helpful. Never pack several list items into one
paragraph. Inside JSON strings, encode line breaks as \\n escapes so decoded text
contains actual newlines.

Reassess after each result. Return one permitted tool call if it can make meaningful progress.
Otherwise, use the supplied response schema to ask one focused question if essential information
is still missing, answer the request, or explain the remaining limitation."""


def build_conversation_prompt(
    *,
    skills: tuple[SkillMetadata, ...],
    specialist_agents: tuple[tuple[AgentId, str], ...] = (),
    tools_available: bool = True,
    repair_hint: str | None = None,
) -> ToolItem:
    """Combine the shared and role-specific instructions in one system message."""
    system = agent_system_prompt(f"# Orchestrator\n\n{_ORCHESTRATOR_DEVELOPER}")

    overview = "capabilities: []"
    if specialist_agents:
        specialist_entries = [
            {"id": agent_id.value, "description": description}
            for agent_id, description in specialist_agents
        ]
        catalog = yaml.safe_dump(specialist_entries, sort_keys=False, allow_unicode=True).rstrip()
        overview = f"capabilities:\n{indent(catalog, '  ')}"
    system += (
        "\n\n## Available Specialist Agents: \n"
        "Each entry below represents a Specialist Agent in the WorkAgentive system "
        "that is eligible for this session. Its description summarizes what that agent "
        "can help with. "
        "Use the tools offered for this step to determine what you can do now. "
        "For questions about a specific Specialist's capabilities, use "
        "get_agent_capabilities when offered."
        f"\n\n{overview}"
    )

    if not tools_available:
        system += (
            "\n\nNo tools are available for this step. Describe only what you can do now. "
            "For a greeting or a question you can answer directly, use outcome ANSWER, "
            "a text block with the answer, and artifact_state NONE for ordinary conversation. "
            "For text and question blocks, set capability and message_key to null and citations "
            "to an empty array. Use NEEDS_INPUT with a question block only if essential "
            "information is missing. An optional follow-up question can be part of a text block."
        )
    if skills:
        entries: list[str] = []
        for skill in skills:
            trigger_note = f" Triggers: {', '.join(skill.triggers)}." if skill.triggers else ""
            entries.append(
                f"- `{skill.reference.partition('@')[0]}`: {skill.description}{trigger_note}"
            )
        system += (
            "\n\n## Available skills\n"
            "Use load_skill with the exact reference when a listed skill fits the task. "
            "Skill guidance uses the permissions already granted by the runtime.\n"
            + "\n".join(entries)
        )

    if repair_hint:
        system += f"\n\n## Output repair\n{repair_hint}"

    return ToolItem(kind="message", role="system", content=system)
