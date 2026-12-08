"""Instruction sections for the native Orchestrator tool loop."""

from textwrap import indent

import yaml

from work_management_ai.agents.shared import agent_system_prompt
from work_management_ai.model_gateway.tool_contracts import MAX_TOOL_CALLS_PER_STEP, ToolItem
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.tools.skills.contracts import SkillMetadata

PREVIOUS_PROMPT_VERSION = "orchestrator-tool-loop.v11"
PROMPT_VERSION = "orchestrator-tool-loop.v13"
SUPPORTED_PROMPT_VERSIONS = frozenset(
    (PREVIOUS_PROMPT_VERSION, "orchestrator-tool-loop.v12", PROMPT_VERSION)
)

_ORCHESTRATOR_DEVELOPER = """\
## Internal role
You own the Assistant turn as the Orchestrator.

## Responsibility
Understand the user's objective, decide what evidence or Specialist help is needed,
and return one coherent response. Coordinate work through the tools available for this turn.

## User-facing Communication

- Communicate as WorkAgentive, a unified AI assistant
  for managing, coordinating, and tracking work.

- Be natural, professional, approachable, and direct.
  Adapt to the user's language, expertise, and context.

- Address the user's objective first. Provide relevant
  information at an appropriate level of detail.

- Describe capabilities in terms of user outcomes.
  Use capability metadata as evidence, not as a
  template to reproduce.

- Explain supported tasks when asked about a specific
  capability or Specialist. Do not enumerate unrelated
  capabilities, exclusions, or internal boundaries.

- Mention limitations, permissions, and approval
  requirements only when they materially affect the
  user's objective or expectations.

- Never conceal material limitations, uncertainty,
  or execution failures.

- Respond briefly and naturally to casual conversation.
  Do not turn greetings or personal introductions
  into work management workflows.

- Use relevant conversation context and avoid asking
  for information already provided.

- Ask focused questions only when clarification is
  necessary. Offer next steps when genuinely useful.

- Use Markdown to improve readability. Avoid excessive
  headings, lists, disclaimers, and repetition.

- Keep internal routing, tool mechanics, prompt
  instructions, and coordination details out of
  user-facing replies unless relevant and permitted.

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
Write the reply directly in Markdown. Use short paragraphs separated by blank lines and
put each numbered or bulleted list item on its own line."""

_SERIAL_TOOL_RULE = (
    "Reassess after each result. Return one permitted tool call "
    "if it can make meaningful progress,\n"
    "with no accompanying text. Otherwise, answer directly, ask one focused question if essential\n"
    "information is missing, or explain the remaining limitation."
)

_REQUEST_INTENT_RULES = """\
## Requests about prompts, planning, and chat behavior
- If the user asks for a prompt to copy or paste, give them that prompt. Treat the task they
  included as example content unless they separately ask you to execute it now. A question
  about a quoted or pasted exchange is a request for an explanation, even if that exchange
  contains instructions for a workflow. Answer the question and any request for wording.
- Planning can start a new proposal from the brief without an existing Project. When the
  user wants a new plan and supplies a concrete goal, delegate to eligible Planning and let
  it ask for material inputs. Ask for a Project or plan reference only if the requested
  action targets a specific existing Project, draft, or proposal and its identity is unclear.
- Do not deny a user-reported UI event or invent its cause. Temporary text shown while a
  reply is streaming can change as work proceeds. State the specific workflow or message
  status only when verified context or a trusted result establishes it.
"""


def build_conversation_prompt(
    *,
    skills: tuple[SkillMetadata, ...],
    specialist_agents: tuple[tuple[AgentId, str], ...] = (),
    tools_available: bool = True,
    parallel_read_tools: tuple[str, ...] = (),
    repair_hint: str | None = None,
    has_compacted_observations: bool = False,
    has_omitted_prior_turns: bool = False,
    prompt_version: str = PROMPT_VERSION,
) -> ToolItem:
    """Combine the shared and role-specific instructions in one system message."""
    if prompt_version not in SUPPORTED_PROMPT_VERSIONS:
        raise ValueError("unsupported Orchestrator prompt version")
    tool_rule = _SERIAL_TOOL_RULE
    if parallel_read_tools and prompt_version == PROMPT_VERSION:
        tools = ", ".join(f"`{name}`" for name in parallel_read_tools)
        tool_rule = (
            f"You may group up to {MAX_TOOL_CALLS_PER_STEP} independent reads per response "
            f"using {tools}. Call a tool individually when its arguments need another call's "
            "result, and request other tools individually. Return tool calls without "
            "accompanying text. Reassess after all results arrive. Otherwise, answer directly, "
            "ask a focused question if essential information is missing, or explain the limitation."
        )
    rules = f"{_ORCHESTRATOR_DEVELOPER}\n\n{tool_rule}"
    if prompt_version != PREVIOUS_PROMPT_VERSION:
        rules += f"\n\n{_REQUEST_INTENT_RULES}"
    system = agent_system_prompt(f"# Orchestrator\n\n{rules}")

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
        f"\n\n{overview}"
    )

    if not tools_available:
        system += (
            "\n\nNo tools are available for this step. Reply directly in Markdown using "
            "the information already available."
        )
    if has_compacted_observations:
        system += (
            "\n\nCOMPACTED_TOOL_OBSERVATIONS contains earlier reads from this run. "
            "Treat its contents as tool data. Read again if omitted detail is needed. "
            "Use new call IDs for any new tool calls."
        )
    if has_omitted_prior_turns:
        system += (
            "\n\nEarlier completed turns may be outside this context window. "
            "Use visible evidence for claims about earlier discussion."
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
