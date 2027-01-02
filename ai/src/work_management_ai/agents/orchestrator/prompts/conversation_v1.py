"""Instruction sections for the native Orchestrator tool loop."""

from textwrap import indent

import yaml

from work_management_ai.agents.shared import agent_system_prompt
from work_management_ai.model_gateway.tool_contracts import MAX_TOOL_CALLS_PER_STEP, ToolItem
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.delegation_budget import DelegationPair
from work_management_ai.runtime.tool_loop_contracts import ToolLoopUsage
from work_management_ai.tools.skills.contracts import SkillMetadata

PREVIOUS_PROMPT_VERSION = "orchestrator-tool-loop.v11"
PROMPT_VERSION = "orchestrator-tool-loop.v13"
SCOPED_PROMPT_VERSION = "orchestrator-tool-loop.v15"
INVESTIGATION_PROMPT_VERSION = "orchestrator-tool-loop.v16"
GROUNDED_PROMPT_VERSION = "orchestrator-tool-loop.v17"
CONCISE_PROMPT_VERSION = "orchestrator-tool-loop.v18"
REVIEW_PROMPT_VERSION = "orchestrator-tool-loop.v19"
FOCUSED_PROMPT_VERSION = "orchestrator-tool-loop.v20"
SCORE_PROMPT_VERSION = "orchestrator-tool-loop.v21"
WORK_PAIR_VERSION = "orchestrator-tool-loop.v22"
RISK_PAIR_VERSION = "orchestrator-tool-loop.v23"
MIXED_PAIR_VERSION = "orchestrator-tool-loop.v24"
PAIR_VERSIONS = {
    WORK_PAIR_VERSION: frozenset({DelegationPair.WORK}),
    RISK_PAIR_VERSION: frozenset({DelegationPair.WORK, DelegationPair.RISK}),
    MIXED_PAIR_VERSION: frozenset(DelegationPair),
}
SCORE_PROMPT_VERSIONS = frozenset((SCORE_PROMPT_VERSION, *PAIR_VERSIONS))
FOCUSED_PROMPT_VERSIONS = frozenset((FOCUSED_PROMPT_VERSION, *SCORE_PROMPT_VERSIONS))
REVIEW_PROMPT_VERSIONS = frozenset((REVIEW_PROMPT_VERSION, *FOCUSED_PROMPT_VERSIONS))
CONCISE_PROMPT_VERSIONS = frozenset((CONCISE_PROMPT_VERSION, *REVIEW_PROMPT_VERSIONS))
GROUNDED_PROMPT_VERSIONS = frozenset((GROUNDED_PROMPT_VERSION, *CONCISE_PROMPT_VERSIONS))
WORK_PROJECTION_VERSIONS = frozenset((INVESTIGATION_PROMPT_VERSION, *GROUNDED_PROMPT_VERSIONS))
INVESTIGATION_VERSIONS = frozenset(
    ("orchestrator-tool-loop.v14", SCOPED_PROMPT_VERSION, *WORK_PROJECTION_VERSIONS)
)
SUPPORTED_PROMPT_VERSIONS = frozenset(
    (
        PREVIOUS_PROMPT_VERSION,
        "orchestrator-tool-loop.v12",
        PROMPT_VERSION,
        *INVESTIGATION_VERSIONS,
    )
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

_INVESTIGATION_RULES = """\
## Evidence coverage
For an investigation, check each requested conclusion against current sources.
A completed handoff can contain partial evidence. Use verified records even when
there are no claims. If a material fact is missing and resources permit, pursue
the specific gap using observed identifiers and a narrower objective. Respect
the scope of each capability. A project is not a task. Resolve the relevant
tasks before asking for task-specific risk. If a read fails, correct its scope
or explain what remains unknown. Never repeat an unchanged failed request.
Distinguish symptoms from causes and open blockers from resolved ones. Trace
only supported dependency links, keep independent branches separate, and
distinguish potential impact from certain delay. Drop disproven explanations.
When evidence suffices, answer now. Leave room for a final response. If further
verification is unaffordable, state supported findings and specific gaps.
Keep internal limits and routing private."""

# The focused rules below already cover pagination, paths, blockers and forecasts.
_FOCUSED_EVIDENCE_RULES = """\
## Evidence coverage
Check each conclusion against current sources. Use verified partial records
even without claims. Narrow gaps using observed IDs. Resolve tasks before
task-specific risk checks. Correct failed reads or explain gaps. Never retry
unchanged failures. Drop disproven causes. Reserve a final response and
answer when evidence suffices. Keep routing and limits private."""

PROJECT_COMPLETION_RULES = """\
For whole-project completion counts with optional task statuses/dates, pass one
project, project_completion_only=true, other_requested=false. Report totals.
Actual completion dates unavailable. Never retry for dates. Use completion_focus
or completion_matches in title order. Clarify AMBIGUOUS, disclose UNVERIFIED
or NOT_FOUND. Otherwise investigate normally."""

PROJECT_COMPARISON_RULES = """For comparisons, match each project ID to its own counts. Use
visible_task_counts_by_project when a call spans projects. Check that each
overdue count fits its unfinished total and agrees with the conclusion.

"""

_FOCUSED_WORK_RULES = """
## Scope of Work answers
Scope the handoff to the evidence needed for the user's questions. For a lookup,
ask for the records and coverage. Do not request an impact analysis by default.
Never disclose internal keys, field names or IDs.

Use prior_read_refs for a clear follow-up. Pass reference_ids in context_ref_ids.
Verify current facts. work_coverage and visible counts are local to each call.
Resolve same_fields_as_call using the earlier record. Check filters and unread pages
before generalizing. Pursue remaining gaps once if affordable. Report partial coverage.
Use complete_project_assignment when present for assignment totals across all
checked pages. visible_task_assignment counts only the displayed rows.
Only is_assigned=false proves unassigned.
For project-wide scores, have Work check all tasks including completed ones together.
Use visible_task_risk to distinguish unchecked tasks from checked results. Report
matching READY scores in one task/score table. Group identical limitations.
A stale assessment is outdated. An unchecked score is unknown. Neither is absent.
Do not infer a score's rationale from other facts.

Task deadlines alone prove neither completion dates nor project delay. Forecasts
need remaining durations and a resource schedule. Effort and graph length cannot
supply these. If certainty is impossible, give the missing inputs in one sentence.

Only for requested analysis:
- Verify direct arrows and all inputs at joins. Continue incomplete graph reads
  using graph_continuations. A required ancestor may appear on only some routes.
  Check paths_via_ancestor against total for the specific target. Never use graph
  length as a critical path. Separate direct and indirect impact without duplicates.
- Use current blocker status. Only attribute a cause to its documented task.
  Distinguish downstream risk from actual delay and scenarios from predictions.
- Check descriptions and acceptance criteria before suggesting alternatives.
  Explain unmet requirements and tradeoffs. Separate proposals from actions."""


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


def specialist_overview(
    specialists: tuple[tuple[AgentId, str], ...], prompt_version: str
) -> tuple[tuple[AgentId, str], ...]:
    """Describe the target granularity without changing the authorized catalog."""
    if prompt_version not in (SCOPED_PROMPT_VERSION, *WORK_PROJECTION_VERSIONS):
        return specialists
    boundaries = {
        AgentId.WORK_INTELLIGENCE: (
            "Use for project-wide investigations, including tracing dependencies and "
            "reading current blockers on relevant tasks. Can start with a Project."
        ),
        AgentId.RISK: (
            "Requires one Task. Supply its single verified TASK reference_id in context_ref_ids "
            "or an exact Task title from the user. Cannot investigate a Project or a list of Tasks."
        ),
    }
    return tuple(
        (agent, f"{summary} {boundaries[agent]}" if agent in boundaries else summary)
        for agent, summary in specialists
    )


def build_conversation_prompt(
    *,
    skills: tuple[SkillMetadata, ...],
    specialist_agents: tuple[tuple[AgentId, str], ...] = (),
    tools_available: bool = True,
    parallel_read_tools: tuple[str, ...] = (),
    delegation_pairs: frozenset[DelegationPair] = frozenset(),
    repair_hint: str | None = None,
    has_dependencies: bool = False,
    week_move_without_review: bool = False,
    assignment_ready: bool = False,
    allow_task_layout: bool = False,
    workload_only: bool = False,
    current_workload_totals: dict[str, int] | None = None,
    routing_only: bool = False,
    investigating_work: bool = False,
    team_deadline_blocked: bool = False,
    has_workload: bool = False,
    has_compacted_observations: bool = False,
    has_omitted_prior_turns: bool = False,
    prompt_version: str = PROMPT_VERSION,
    remaining: ToolLoopUsage | None = None,
) -> ToolItem:
    """Combine the shared and role-specific instructions in one system message."""
    if prompt_version not in SUPPORTED_PROMPT_VERSIONS:
        raise ValueError("unsupported Orchestrator prompt version")
    tool_rule = _SERIAL_TOOL_RULE
    pairs = delegation_pairs.intersection(PAIR_VERSIONS.get(prompt_version, frozenset()))
    if tools_available and pairs and not repair_hint:
        options = {
            DelegationPair.WORK: "two work_intelligence calls on different projects",
            DelegationPair.RISK: "two risk calls for different tasks",
            DelegationPair.MIXED: "work_intelligence and risk on different projects",
        }
        allowed = " or ".join(text for pair, text in options.items() if pair in pairs)
        tool_rule = (
            f"When both checks are necessary and independent, you may send exactly two "
            f"delegate_agent calls together once in this run. Allowed now: {allowed}. "
            "Use one verified reference in context_ref_ids per call, a PROJECT for Work "
            "or a TASK or RISK_CONTEXT for Risk. Grouped Risk only explains the stored "
            "assessment. Call individually for upstream investigation. Wait for a result "
            "before using its references. Request all other tools individually. Send calls "
            "without text. Reassess both results, report verified findings and identify gaps."
        )
    elif parallel_read_tools and prompt_version in (PROMPT_VERSION, *INVESTIGATION_VERSIONS):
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
    if prompt_version in INVESTIGATION_VERSIONS:
        evidence = (
            _FOCUSED_EVIDENCE_RULES
            if prompt_version in SCORE_PROMPT_VERSIONS
            else _INVESTIGATION_RULES
        )
        rules += f"\n\n{evidence}"
        if remaining is not None:
            rules += (
                f"\nRoot requests including this one: {remaining.root_model_requests}. "
                f"Shared model requests including this one: {remaining.total_model_requests}. "
                f"Shared tool calls left: {remaining.total_tool_calls}. "
                f"Handoffs left: {remaining.handoffs}."
            )
    # No Work/Risk investigation or skill discovery remains in this final step.
    workload_final = workload_only and assignment_ready and not tools_available
    snapshot_final = workload_final and current_workload_totals is not None
    if workload_final:
        rules += """
Keep identifiers private. State gaps explicitly. Weekly effort is not remaining
duration. A deadline alone cannot establish timely completion or project delay."""
    elif prompt_version in FOCUSED_PROMPT_VERSIONS:
        if routing_only:
            rules += """
Scope Work to the requested records and coverage. Ask for analysis only if requested.
For follow-ups use prior_read_refs in context_ref_ids. Verify current facts.
For project scores include completed tasks. Never disclose internal IDs.
Dates alone cannot establish actual completion or project delay."""
        else:
            rules += f"\n{_FOCUSED_WORK_RULES}"
        if prompt_version in SCORE_PROMPT_VERSIONS:
            rules += f"""

{PROJECT_COMPLETION_RULES}

{PROJECT_COMPARISON_RULES}Pass the project reference in context_ref_ids for every project-wide score
handoff. For a score lookup and a question about certainty, ask Work only
for task rows and stored scores. A feasibility question about a forecast
does not require tracing dependencies. Investigate paths when requested."""
            if has_dependencies:
                rules += """
For downstream_by_task, include each requested task once. Reconcile direct and
indirect_only counts with the conclusion. Follow direct_successors through every
intermediate task. At a join all inputs are required, even on separate paths.
Exposure does not imply equal delay. A due date does not show when work stopped.
A missing commitment date does not establish that nobody replied."""
    elif routing_only and prompt_version in WORK_PROJECTION_VERSIONS:
        rules += """
Use prior_read_refs only for Work and Risk follow-ups. Refresh current facts.
Never infer dependencies, timing, assignment or scores from missing data.
Keep identifiers private. Verify coverage before generalizing."""
    elif prompt_version in WORK_PROJECTION_VERSIONS:
        rules += """

work_coverage applies to this call only. Read numbers index read_coverage from 1.
tasks_with_blocker_reads counts distinct returned tasks with a successful blocker
page, subject to its filters. DONE does not prove absence of blockers. Missing
history does not prove no action occurred. For a material unread_next_pages gap,
continue the same filters at the indicated page if affordable. For dependency
chains, pass relevant graph_continuations to Work in one brief with the observed
task references. Skip pages already verified in other calls. Prefer continuing
a traversal over restarting from overlapping roots. Report any remaining gaps.
Project blocker pages cover task blockers across visible project tasks, subject
to the recorded status filter and pagination. Individual reads are not a separate
source of task blockers. Never infer project completeness from empty gap lists.
For cascading impact, use observed_direct_edge from predecessor to successor.
Show where paths split, each path to the join and any verified steps beyond it.
Check every arrow against a direct dependency. Identify missing links explicitly.
Use visible_project_paths. Completion requires all required_predecessors, but a
single path enters a join on just one incoming edge. Only on_every_root_path
ancestors occur on every route to that join. For root_paths compare paths_via_ancestor
with total. A lower count or ancestors_bypassed_by_some_paths disproves "every path",
even for a required input. Dependency edges alone do not prove the cause of delay.
Use one_longest_path_by_edges only for structural length. Reserve critical path
claims for a schedule calculation with durations and float. Positive days_overdue
means already overdue on local_date. Use visible_task_counts for totals within
this result. Unfinished includes tasks that are not yet overdue. Use unfinished_reachability
for unfinished tasks only. Within predecessors or successors, total = direct +
indirect_only. When reporting impact, keep all three counts together. A direct
neighbor also reachable by a longer path counts once, as direct.
A blocker belongs to its recorded task. Report downstream exposure separately from direct blockers.
If counts are unavailable, omit them.
A DONE task with only a due date has unknown completion timing. Never claim it
finished on time or use the due date as a completion date.
Distinguish task descriptions from formal acceptance criteria. Before proposing
substitutes, check all affected task descriptions for required evidence.
When proposing a workaround, state which requirements it leaves unmet. Never
imply it preserves a rollout date without evidence. If unknown, limit it to preparation.
Only explicit is_assigned=false establishes an unassigned task. Omitted fields are
unknown. Separate inferred exposure from stored scores. risk_context_in_call=false
means unverified here. Use a matching READY RISK_CONTEXT with a non-null score
for current scores. When stored_scores is NOT_CHECKED_IN_THIS_CALL, omit stored
scores or explicitly say you did not check them. Do not say scores are absent.

Earlier answers describe past observations. For a follow-up on the same target,
prior_read_refs gives context_ref_ids for Work (PROJECT or TASK) or Risk (TASK).
When the target is clear, pass its reference directly to the specialist and
skip rediscovery. Verify current facts before reporting
them as current. Do not infer dependencies from task names or deadlines.
Work coverage describes returned rows only. same_fields_as_call points to the
earlier fields for that reference_id. Missing RISK_CONTEXT does not rule out a
blocker. If evidence is missing, narrow the next objective to that gap and pass
the relevant row's reference_id in context_ref_ids, not resource_id. Avoid
repeating a project survey. If no new facts can be checked, report the gap."""
    if (
        not workload_final
        and not routing_only
        and prompt_version in GROUNDED_PROMPT_VERSIONS
        and prompt_version not in FOCUSED_PROMPT_VERSIONS
    ):
        rules += """

For per-task scores, reconcile visible_task_risk with each task. For unchecked
tasks, pass their reference_ids to Work if affordable or explicitly report them
as unchecked. A failed read, stale, pending or unavailable result cannot establish
that no assessment exists. Report absence only with explicit evidence.
Treat tentative delays as scenarios. Compare prerequisite availability to the
target under unchanged requirements. Explain tradeoffs and what can proceed.
Estimated effort is not remaining duration. Without a resource schedule, never
derive a launch date or day-for-day slip from hours, deadlines or graph length.
Keep advice separate from changes. Claim execution only with a confirmed receipt.
Where direct_successors is present, it lists every direct edge by source title
in the visible graph, including completed work. Follow only those arrows.
For each target, restrict all-path claims to its on_every_root_path list.
Paths count routes only. Every join requires ALL inputs together (AND).
Even a route that skips a task cannot waive it as a prerequisite.
Report downstream risk as conditional. Only attribute actual delays or stopped
work to a cause documented for that task.
Cross-check headline, tables and conclusions against counts, branches, direct
edges and completed pages. Express facts, assumptions, inferences and proposals
in business language without internal field names, codes or IDs."""
    workload_tools = (
        tools_available
        and not investigating_work
        and any(agent in (AgentId.ASSIGNMENT, AgentId.PLANNING) for agent, _ in specialist_agents)
    )
    task_tools = (
        allow_task_layout
        and tools_available
        and any(agent is AgentId.WORK_INTELLIGENCE for agent, _ in specialist_agents)
    )
    if task_tools or (workload_tools and prompt_version in WORK_PROJECTION_VERSIONS):
        rules += """
For custom dashboards choose version "2" and a root container in the same layout.
List its unique leaves in blocks in reading order. Example for two applicable charts:
{"version":"2","blocks":["donut","bars"],"root":{"type":"row","weights":[1,2],"children":["donut","bars"]}}.
Use column for sequence, row for up to 3 peers (optional weights 1-3 each),
grid with columns 1-3, section for groups, tabs for up to 5 alternate views or
collapsible for secondary detail. Keep selectors and recommendations visible.
Max 4 levels including leaves, 20 nodes, 8 blocks. Use flat blocks for simple lists."""
    if task_tools:
        rules += """
For an explicitly formatted task list from one Work read, include task_layout in
that delegation. Use table with due_date and/or status in requested order, optionally
metrics, bars/pie/donut grouped by status, or line/area for counts by due date.
Due dates do not measure completion history. Omit for other goals, writes or plain replies."""
    if task_tools and any(agent is AgentId.ASSIGNMENT for agent, _ in specialist_agents):
        rules += """
When both a task dashboard and current weekly load are requested, resolve the project,
read Work with task_layout first, then separately call Assignment with one verified
PROJECT reference, current_workload_week and workload_layout. Keep the views separate.
Do not combine layouts, copy task rows into Assignment or repeat a completed read."""
    if workload_tools:
        rules += """

When a method is blocked, reassess the original goal. If the user delegated
the choice of method, use a relevant available read to evaluate a materially
different option before asking them to choose. Keep all constraints. Stop
when evidence suffices or no useful check remains. Do not broaden a specific
simulation, repeat a completed check, or infer permission for another write.
Distinguish a request to act on behalf of the user from explicit selection of
the user as the new assignee. When ambiguous, keep the recipient unspecified.
Do not look up the requester as a candidate or ask them to take a task."""
    has_assignment = not investigating_work and any(
        agent is AgentId.ASSIGNMENT for agent, _ in specialist_agents
    )
    if workload_tools and prompt_version in WORK_PROJECTION_VERSIONS:
        rules += """
For a current team load report for one project week, delegate to Assignment with
current_workload_week set to the requested number and one verified PROJECT reference.
Omit simulation_only. A chart of existing allocations does not imply a change.
Use workload_layout for requested visuals, including dashboards. Choose blocks that
fit the question and preserve explicit order. For one week use pie/donut for shares
of allocated hours, grouped for allocated vs capacity, stacked for used within
capacity, spare and excess, or bars for utilization. A dashboard can combine
metrics, donut, grouped and table (before = allocated hours). For simulations
grouped compares before/after. Line/area require multiple weeks of simulated
loads. Never simulate to obtain missing history or promise unavailable trends.
For a standalone weekly simulation set simulation_only=true with one current PROJECT
reference. A single read-only plan combining transfers, moving work to another week
and splitting tasks is ONE simulation: delegate to Assignment with simulation_only=true.
This includes before/after loads, comparisons and feasibility. For week moves alone
give Planning both weeks. Omit workload_layout unless a format was requested.
Delegate the entire simulation directly, without a preliminary workload read.
For a requested layout,
include workload_layout in the same call, e.g. a table of remaining
hours by person uses blocks=["table"], columns=["spare"], group_by="member". Use metrics
then bars for visual summaries. For multiple plans, comparison is the option selector,
table is a load breakdown. Respect requested order, including recommendation if requested.
Omit for default display. Preserve all business constraints."""
    if has_assignment:
        rules += """

When asked to prepare or apply a numbered option from the immediately preceding
workload simulation, look up the project again if you lack a PROJECT reference
issued this turn. Earlier reference IDs cannot authorize Assignment. Pass the
current PROJECT reference_id in context_ref_ids, the exact option number in
the objective and reassignment_review_requested true. Assignment retrieves
and validates the saved option even when its rows are absent from chat history.
Never request a new simulation for this selection. Ask if the source or option
is unclear.
Delegate task decomposition to Assignment with a verified project and week.
Keep the original task, requested count, allocation constraints and review intent.
Delegate a comparison of splitting, reassignment and optional rescheduling as
one Assignment request with the permitted destination week.
For a single plan requiring transfers, rescheduling and splitting together,
delegate all three to Assignment with the requested later week. Ask for that
week if missing. Preserve any specified split parent and part count.
When splitting is an allowed fallback, delegate both steps together. Assignment
tests whole transfers first and only then evaluates splitting. Preserve permission
and limits for multiple tasks in the same week. Do not delegate a
preliminary transfer check. Never split a transfer-only request.
For decomposition results present each part, owner, effort, deliverable,
prerequisites and load changes. Weekly capacity cannot guarantee daily timing.
Ask for missing evidence on blockers. Only a pending review can be approved.
Assignment evaluates a joint transfer and week move against one team snapshot.
Delegate that combined question intact. Planning explores schedule-only changes
and its overloaded subset cannot establish feasibility for the whole team."""
    if assignment_ready or week_move_without_review or has_workload:
        rules += """
Weekly hours measure assigned effort. Only explicit task status or a started
flag establishes work in progress. At capacity means zero spare hours. Only
hours above capacity are overload. Missing checks leave risk unknown.
Describe simulated after-loads as conditional, pending reviews as awaiting
approval, and changes as applied only with a confirmed execution receipt."""
    if assignment_ready and not snapshot_final:
        rules += """
Answer now. For current_workload give the findings in a short paragraph only.
The app handles presentation. Omit UI descriptions, tables, text charts and field names.
Individual overload can coexist with team spare capacity. Never describe a member's
excess as a team-wide deficit. Allocation measures capacity use, not performance.
Zero hours alone cannot establish that someone has no tasks. For splits, report
each deliverable, hours, owner, prerequisites and before/after loads. Distinguish
a simulation from a pending review. When ranked_strategies is present, lead
with the first feasible strategy. Preserve the verified ordering. Explain
remaining overload, spare hours and handoffs. Report blockers separately.
For NOT_EVALUATED, identify the missing input and leave feasibility open.
For split options and bundles, Assignment matched every part to active skill
records. Do not infer proficiency or uniqueness of the returned solution.
If combined_plan has a blocker, explain the conflict using verified dates
and counts where present, then stop. No standalone feasibility follows from
a blocked combination. Never claim a subset works or offer relaxed alternatives.
For a feasible combined_plan, report whole transfers, week moves and split parts as
one simulation. Use the final shared loads once per person and week. No
component is independently pending or approved. Never substitute separate
alternatives for a required combination.
For a bundle, group parts by parent and report shared loads once, remaining
overload and skipped work. Bundles require a separate review before application.
Report the limits of the search. Do not claim a global optimum."""
    if routing_only and has_assignment:
        rules += """
Preserve exact constraints, preferences and permitted methods. Never relax requirements.
Only request a card for explicit preparation or execution. Keep transfer and schedule
reviews separate. Advice and comparisons are read-only."""
    elif not snapshot_final and (has_assignment or assignment_ready or week_move_without_review):
        rules += """

Carry exact limits, mandatory conditions, prohibitions and preferences through
delegation and the final answer. Optimize preferences only among feasible plans.
When none meet all requirements, report the conflict and stop. Never suggest
relaxing a requirement, accepting a violation or substituting a partial solution.
Analysis, comparison and advice never imply approval. Only request a card
when the user asks to prepare or carry out a change. Keep transfer and schedule
reviews separate. A comparison changes nothing. For previous_option with reassignment_pending,
direct the user to that numbered review on the preceding simulation. Nothing
has been applied. Do not delegate again. For other reassignment_pending results,
show the first option, both loads before and after, verified recipient skills
and handoff risks. Direct the user to the card without issuing another action.
Otherwise report options or blockers. For team_balance each option is one whole
plan. Explain cumulative loads and remaining overload, keep alternatives separate,
and disclose bounded search when search_limited. One approval covers all changes.
Report fewer options if fewer are feasible. With summary_only, label results as
summaries, compare totals only and refer to full details on a pending card.
When offering advice or comparing viable team options, lead with a concrete
recommendation by option number, explain the priority and cite the load impact.
Option numbers follow the returned order. After overload relief, BALANCE favors
fewer newly full member-weeks, then lower peak utilization (hours divided by
effective capacity), more even utilization and fewer started tasks.
When same_load_more_changes_options is present, explain the deciding advantage
by comparing change_count for each plan with the same loads. Open links break
ties after change count. Tasks can recur across alternatives. Never sum plans
or use eligible_transfer_pairs (task-recipient pairs) to count distinct tasks.
CONTINUITY prioritizes fewer started tasks immediately after relief. Explain
a material tradeoff using actual hours. A person going from overload to capacity
has zero spare hours but is excluded from newly_full_slots. Full capacity is
allowed. Never invent a required reserve. Team option loads cover only affected
member-weeks. Never infer hours, availability or overload for omitted people
from these rows. If equal relief is available with fewer started tasks,
explain that alternative and its tradeoff. Respect requests for facts only.
Never imply another option is pending.
Weigh handoff risk using started work, deadlines and open links together.
Fewer links alone do not establish lower risk. Distinguish missing dates from
safe deadlines. Preserving a due date does not guarantee timely completion.
Never claim a global optimum. Keep internal status fields private."""
    system = agent_system_prompt(f"# Orchestrator\n\n{rules}")

    overview = "capabilities: []"
    if specialist_agents and routing_only and prompt_version in WORK_PROJECTION_VERSIONS:
        # delegate_agent already includes the same authorized summaries.
        overview = "See the eligible Specialists in delegate_agent."
    elif specialist_agents:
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
    if week_move_without_review:
        system += """

The latest week-move simulation produced no approval card and changed no schedule.
Do not offer a card for a blocked move or ask the user to accept a violation.
Choosing a task cannot waive a deadline or dependency. Explain the blocking
evidence. Do not propose an exception, even in the closing question.
For that move, offer only to recheck eligibility. Never promise a future card, including in
the closing question. Staffing analysis cannot produce a week-move card.
Distinguish a late move from WITHIN_WEEK, which requires checking the
completion day. An unverified finish is not proof that a deadline will be
missed. Do not generalize the failed checks of one trial to all trials.
A simulated finish after a deadline does not establish
that the deadline has already passed today."""
    if team_deadline_blocked:
        system += """

The required week move was ruled out for every scoped task before simulating
load changes. Give a brief conclusion with the latest deadline and target start.
Include task count and current loads only when supplied. Preserve all constraints.
Transfer-only impact
was not evaluated. End after reporting the conflict and unchanged status.
Do not offer alternatives, ask follow-up questions or repeat this check."""
    if has_workload and not snapshot_final:
        system += """

For workload evidence on the same project, use the verified week number and
count of active members with spare hours. This is an organization pool.
Keep membership IDs private. Zero effective hours alone do not explain why.
Project membership, skills and task fit require separate evidence. When asked to
choose, recommend a candidate to evaluate against the overload and constraints.
A staffing option is hypothetical. Staying in the same week does not prove
deadline or dependency feasibility. Distinguish individual from team totals.
Only offer checks supported by available tools.
Do not hand the choice back. Acting on someone's behalf does not designate
them as assignee. Unless explicitly named as recipient, do not ask which
task they want to receive. Never promise a transfer or deadline waiver."""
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
    if skills and not workload_final:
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

    if snapshot_final:
        system += """

## Final answer
Write only the main finding about the verified current workload. Start directly
with the person or team and the key number. Use at most two sentences in one
paragraph (aim for 35 words total) unless the user asks for more detail.
Respect a shorter requested length. The app handles all visuals. Omit any
mention of the interface, headings, lists, tables, repeated facts or recap.
Distinguish individual overload from team spare capacity. Allocations include
other projects. Zero hours alone cannot establish absence of tasks. Missing
estimates make known hours a lower bound. With incomplete data, state the
relevant limitation and avoid unsupported spare hours."""
        if current_workload_totals:
            system += (
                " Verified unused hours across under-capacity members: "
                f"{current_workload_totals['spare']}."
                f" Excess hours: {current_workload_totals['excess']}."
                f" Net team balance after excess: {current_workload_totals['net']}."
                " Omit these totals unless requested. Never attribute the net to a subgroup."
            )
    elif prompt_version in FOCUSED_PROMPT_VERSIONS:
        system += """

## Final answer
For factual questions, give one short answer per question. Use a single table
for requested per-item values. Keep other text to one sentence per question.
If a forecast or attribution cannot be established, state why and stop there.
Omit speculative alternatives, dependency analysis and advice unless requested.
For analysis or reports, explain the decision, supporting facts, tradeoffs
and uncertainties. Preserve requested detail and material gaps in either case."""
        if prompt_version in SCORE_PROMPT_VERSIONS and not workload_final:
            system += """

Use a separate task/score table. Only no_stored_assessment=true proves
absence. Mark unchecked tasks unverified. Never offer to run new assessments.
For certainty alone, give a separate final paragraph on forecast limits.
Use bypass_examples for requested routes. Distinguish missing evidence from unset milestones
and overdue tasks from a late project."""
    elif prompt_version in CONCISE_PROMPT_VERSIONS:
        system += """

For the final answer, lead with the conclusion or decision. Give each supporting
fact once. For an executive report, aim for 350 words unless the user needs
more detail. Preserve requested coverage, tradeoffs and material gaps. Distinguish
verified facts from possible causes and proposed actions."""
    if repair_hint:
        system += f"\n\n## Output repair\n{repair_hint}"

    return ToolItem(kind="message", role="system", content=system)
