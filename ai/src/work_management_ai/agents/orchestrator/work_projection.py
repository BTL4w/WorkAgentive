"""A turn-local model view of Work reads. Never used to authorize a handoff."""

import json
from collections import Counter
from datetime import date
from graphlib import CycleError, TopologicalSorter
from typing import Literal
from uuid import UUID

from pydantic import ValidationError

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    CONCISE_PROMPT_VERSIONS,
    FOCUSED_PROMPT_VERSIONS,
    GROUNDED_PROMPT_VERSIONS,
    SCORE_PROMPT_VERSIONS,
)
from work_management_ai.agents.risk.contracts import RiskInvestigationOutput
from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    WorkIntelligenceOutput,
    WorkReadCoverage,
    pending_graph_pages,
)
from work_management_ai.agents.work_intelligence.evidence import (
    related_tasks,
    select_fallback_records,
)
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.contracts import ContextReference, JsonValue, RequestedHandoff
from work_management_ai.runtime.evidence_sets import (
    EvidenceSummary,
    unpack_work_tasks,
    verified_work,
)
from work_management_ai.runtime.session_history import HistoryEncoding, ToolResultPayload
from work_management_ai.runtime.session_log import InvocationDescriptor
from work_management_ai.runtime.tool_loop_contracts import RunScope
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2, WorkAnswerRequest


def _page_summary(
    reads: list[WorkReadCoverage], task_ids: set[str], task_projects: dict[str, str]
) -> dict[str, JsonValue]:
    """Describe gaps in this result only. Page indices are one-based."""
    pending: list[JsonValue] = []
    checked: set[str] = set()
    for index, read in enumerate(reads, 1):
        if read.resolution != "UNIQUE":
            continue
        task = read.filters.get("task_id")
        if read.tool == "work.read_blockers" and isinstance(task, str) and task in task_ids:
            checked.add(task)
        if read.unread_filters(reads) is not None:
            pending.append({"after_read": index, "page": read.next_page})
    graph: list[JsonValue] = list(pending_graph_pages(reads, task_projects=task_projects))
    return {
        **({"graph_continuations": graph} if graph else {}),
        **(
            {
                "project_blocker_pages": [
                    i
                    for i, r in enumerate(reads, 1)
                    if r.tool == "work.read_project_blockers" and r.resolution == "UNIQUE"
                ],
                "individual_tasks_with_blocker_reads": len(checked),
            }
            if any(r.tool == "work.read_project_blockers" for r in reads)
            else {"tasks_with_blocker_reads": len(checked)}
        ),
        "unread_next_pages": pending,
        "limited_reads": [i for i, r in enumerate(reads, 1) if r.page_limited or r.depth_limited],
        "reads_with_omissions": [i for i, r in enumerate(reads, 1) if r.omitted],
        "unresolved_reads": [i for i, r in enumerate(reads, 1) if r.resolution != "UNIQUE"],
    }


def _active_blockers(
    joined: list[tuple[ContextReference, dict[str, JsonValue]]],
    tasks: dict[tuple[UUID, str], tuple[str, str]],
) -> dict[str, list[str]]:
    """Use current structured states from this single-tenant Work result only."""
    seen: set[tuple[str, UUID]] = set()
    active: dict[str, list[str]] = {}
    for ref, row in joined:
        if ref.resource_type not in ("TASK", "DEPENDENCY", "BLOCKER"):
            continue
        key = ref.resource_type, ref.resource_id
        if ref.version is None or key in seen:
            return {}
        seen.add(key)
        if ref.resource_type != "BLOCKER":
            continue
        fields = row["fields"]
        assert isinstance(fields, dict)
        owner, status = fields.get("task_id"), fields.get("status")
        if (
            isinstance(owner, str)
            and fields.get("archived") is False
            and isinstance(status, str)
            and status in ("OPEN", "ACKNOWLEDGED")
            and (task := tasks.get((ref.organization_id, owner)))
            and fields.get("project_id", task[0]) == task[0]
        ):
            active.setdefault(owner, []).append(status)
    return active


def _blocker_exposure(
    blockers: dict[str, list[str]],
    titles: dict[str, str],
    statuses: dict[str, str],
    via: dict[str, Counter[str]],
    *,
    count_bypasses: bool,
    compact: bool = False,
) -> dict[str, JsonValue] | None:
    """A blocker belongs to its task. Only structural exposure follows the arrows."""
    groups: list[JsonValue] = []
    for source in sorted(blockers.keys() & via.keys()):
        if statuses[source] == "DONE":
            continue
        rows: list[JsonValue] = []
        for target, paths in via.items():
            if target == source or source not in paths or statuses[target] == "DONE":
                continue
            # Required for completion even when another route bypasses this input.
            via_count, total = paths[source], paths[target]
            row: list[JsonValue] = [
                titles[target],
                statuses[target],
                via_count,
                total,
                via_count == total,
            ]
            if count_bypasses and compact:
                row.append(total - via_count)
            elif count_bypasses:
                row.append(
                    {"via": f"{via_count}/{total}", "bypass": f"{total - via_count}/{total}"}
                )
            rows.append(row)
        if rows:
            groups.append(
                {
                    "task_with_unresolved_blocker": titles[source],
                    "task_status": statuses[source],
                    "blocker_statuses": list[JsonValue](sorted(blockers[source])),
                    "downstream_risk_only": rows,
                }
            )
    if not groups:
        return None
    table: dict[str, JsonValue] = {
        "completion_rule": "ALL_PREDECESSORS_REQUIRED",
        "columns": [
            "task",
            "status",
            "paths_via_required_input",
            "total_root_paths",
            "on_every_path",
            *(
                ["paths_bypassing_required_input" if compact else "route_fractions"]
                if count_bypasses
                else []
            ),
        ],
        "groups": groups,
    }
    if len(json.dumps(table, ensure_ascii=False).encode()) <= 1024:
        return table
    if count_bypasses and not compact:
        # Keep the original counts when labels would displace a complete table.
        return _blocker_exposure(blockers, titles, statuses, via, count_bypasses=True, compact=True)
    return None


def _bypass_examples(
    parents: dict[str, set[str]],
    via: dict[str, Counter[str]],
    titles: dict[str, str],
    statuses: dict[str, str],
    blockers: dict[str, list[str]],
) -> list[JsonValue]:
    """One concrete root path per reachable target, excluding the blocked input."""
    examples: list[JsonValue] = []
    for source in sorted(blockers.keys() & via.keys()):
        if statuses[source] == "DONE":
            continue
        routes: dict[str, tuple[str, ...]] = {}
        # via is in topological order. Removing the input must not create new roots.
        for node, counts in via.items():
            if node == source:
                continue
            incoming = parents[node]
            if not incoming:
                routes[node] = (node,)
                continue
            prefix = min(
                (routes[p] for p in incoming if p in routes),
                key=lambda path: (len(path), path),
                default=None,
            )
            if prefix is None:
                continue
            routes[node] = (*prefix, node)
            if statuses[node] != "DONE" and 0 < counts[source] < counts[node]:
                examples.append(
                    {
                        "avoids": titles[source],
                        "path": list[JsonValue](titles[key] for key in routes[node]),
                    }
                )
    return examples


def _downstream(
    reads: list[WorkReadCoverage],
    tasks: dict[tuple[UUID, str], tuple[str, str]],
    edges: list[tuple[str, str]],
    organization: UUID,
    edge_ids: list[str],
) -> dict[str, JsonValue] | None:
    """Label a single settled downstream traversal, including both sides of joins."""
    graph = [r for r in reads if r.tool == "work.read_dependency_graph"]
    if not graph or not edges:
        return None
    scopes = [{**r.filters, "page": 1} for r in graph]
    bound_edges: set[tuple[str, str]] | None = None
    if any(scope != scopes[0] for scope in scopes):
        # Mixed scopes may overlap. Require one unambiguous complete downstream
        # traversal and its exact edges. Never let a partial read fill missing pages.
        complete = [
            r
            for r in graph
            if r.filters.get("direction") == "DOWNSTREAM" and r.scope_covered(graph)
        ]
        if not complete or len(set(edge_ids)) != len(edges):
            return None
        graph = complete
        bindings = [key for r in graph for key in r.edge_ids]
        by_id = dict(zip(edge_ids, edges, strict=True))
        if (
            not bindings
            or len(set(bindings)) != len(bindings)
            or any(len(r.edge_ids) != r.read for r in graph)
            or not set(bindings) <= by_id.keys()
        ):
            return None
        bound_edges = {by_id[key] for key in bindings}
    numbers: set[int] = set()
    for read in graph:
        page = read.filters.get("page", 1)
        if (
            type(page) is not int
            or page in numbers
            or read.omitted
            or not read.covered(graph)
            or (read.next_page is not None and read.next_page != page + 1)
        ):
            return None
        numbers.add(page)
    scope = {k: v for k, v in graph[0].filters.items() if k != "page"}
    root = scope.get("task_id")
    if not isinstance(root, str) or scope.get("direction") not in ("DOWNSTREAM", "BOTH"):
        return None
    if any({k: v for k, v in r.filters.items() if k != "page"} != scope for r in graph):
        return None
    both = scope["direction"] == "BOTH"
    if both:
        # A complete two-way read also includes incoming and sibling edges.
        # Bind every edge to these pages before selecting directed descendants.
        bindings = [key for r in graph for key in r.edge_ids]
        if (
            len(bindings) != len(edges)
            or len(set(bindings)) != len(edges)
            or set(bindings) != set(edge_ids)
        ):
            return None
    start = tasks.get((organization, root))
    if not start:
        return None
    titles = {
        key: title
        for (org, key), (project, title) in tasks.items()
        if org == organization and project == start[0]
    }
    if len(set(titles.values())) != len(titles) or len(edges) != len(set(edges)):
        return None
    children: dict[str, set[str]] = {}
    for source, target in edges:
        if source not in titles or target not in titles:
            return None
        children.setdefault(source, set()).add(target)
    try:
        TopologicalSorter(children).prepare()
    except CycleError:
        return None
    direct = children.get(root, set())
    reachable = set(direct)
    pending = list(direct)
    while pending:
        node = pending.pop()
        for child in children.get(node, ()):
            if child not in reachable:
                reachable.add(child)
                pending.append(child)
    # A project-wide read can contribute unrelated edges. A partial graph
    # cannot establish the number of downstream tasks from this root.
    if (
        not direct
        or root in reachable
        or (
            bound_edges is not None
            and bound_edges
            != {
                (source, target)
                for source, target in edges
                if source in reachable or source == root
            }
        )
        or (
            not both
            and sum(r.shown for r in graph)
            != sum(len(children.get(k, ())) for k in reachable | {root})
        )
    ):
        return None
    impact: dict[str, JsonValue] = {
        "root": start[1],
        "direct": [*sorted(titles[key] for key in direct)],
        "indirect_only": [*sorted(titles[key] for key in reachable - direct)],
        "counts": {"direct": len(direct), "indirect_only": len(reachable - direct)},
    }
    # Group the certified traversal by source. A project read may also contain
    # incoming edges from outside this traversal. They do not belong here.
    arrows: dict[str, JsonValue] = {
        titles[key]: list[JsonValue](sorted(titles[target] for target in children[key]))
        for key in sorted(children.keys() & (reachable | {root}))
    }
    if len(json.dumps(arrows, ensure_ascii=False).encode()) <= 1024:
        impact["direct_successors"] = arrows
    return impact


def _project_paths(
    reads: list[WorkReadCoverage],
    tasks: dict[tuple[UUID, str], tuple[str, str]],
    edges: list[tuple[str, str]],
    organization: UUID,
    statuses: dict[str, str],
    *,
    grounded: bool,
    blockers: dict[str, list[str]],
    count_bypasses: bool,
) -> dict[str, JsonValue]:
    """Summarize one complete visible DAG only. Avoid exponential path enumeration."""
    graph = [r for r in reads if r.tool == "work.read_project_dependencies"]
    if not graph or not edges or any(r.omitted or not r.covered(graph) for r in graph):
        return {}
    project = graph[0].filters.get("project_id")
    if not isinstance(project, str) or any(r.filters.get("project_id") != project for r in graph):
        return {}
    if len(edges) != len(set(edges)) or sum(r.shown for r in graph) != len(edges):
        return {}
    titles = {
        key: title
        for (org, key), (pid, title) in tasks.items()
        if org == organization and pid == project
    }
    if len(set(titles.values())) != len(titles):
        return {}
    parents: dict[str, set[str]] = {}
    for start, end in edges:
        if start not in titles or end not in titles:
            return {}
        parents.setdefault(start, set())
        parents.setdefault(end, set()).add(start)
    try:
        order = tuple(TopologicalSorter(parents).static_order())
    except CycleError:
        return {}

    # Paths ending at distinct incoming edges are disjoint. Add the number
    # that pass through each ancestor without enumerating any paths.
    via: dict[str, Counter[str]] = {}
    longest: dict[str, tuple[str, ...]] = {}
    joins: list[JsonValue] = []

    def common_ancestors(node: str) -> list[JsonValue]:
        paths = via[node]
        return list[JsonValue](
            sorted(titles[p] for p in paths if p != node and paths[p] == paths[node])
        )

    for node in order:
        incoming = parents[node]
        paths: Counter[str] = Counter()
        for parent in incoming:
            paths.update(via[parent])
        total = sum(via[parent][parent] for parent in incoming) or 1
        paths[node] = total
        via[node] = paths
        longest[node] = (
            *max((longest[p] for p in incoming), key=lambda path: (len(path), path), default=()),
            node,
        )
        if len(incoming) > 1:
            joins.append(
                {
                    "target": titles[node],
                    "root_path_count": total,
                    **({"completion_rule": "ALL_PREDECESSORS_REQUIRED"} if grounded else {}),
                    "on_every_root_path": common_ancestors(node),
                    "required_predecessors": list[JsonValue](sorted(titles[p] for p in incoming)),
                    "ancestors_bypassed_by_some_paths": list[JsonValue](
                        sorted(titles[p] for p in paths if paths[p] < total)
                    ),
                }
            )
    path = max(longest.values(), key=lambda path: (len(path), path))
    summary: dict[str, JsonValue] = {
        "one_longest_path_by_edges": [titles[p] for p in path],
        "joins": joins,
    }
    if len(json.dumps(summary, ensure_ascii=False)) > 4000:
        return {}
    # Include targets downstream of joins as well. Drop only this optional
    # detail if the model view would exceed the graph summary budget.
    routes: list[JsonValue] = []
    labeled: list[JsonValue] = []
    for node in order:
        if via[node][node] <= 1:
            continue
        route: dict[str, JsonValue] = {
            "target": titles[node],
            "total": via[node][node],
            "paths_via_ancestor": {titles[p]: via[node][p] for p in sorted(via[node]) if p != node},
        }
        routes.append(route)
        if grounded:
            # Even a single-parent target downstream of a join can have several paths.
            labeled.append({**route, "on_every_root_path": common_ancestors(node)})
    for detail in (labeled, routes):
        if (
            detail
            and len(json.dumps({**summary, "root_paths": detail}, ensure_ascii=False)) <= 4000
        ):
            summary["root_paths"] = detail
            break
    if (
        count_bypasses
        and blockers
        and len(titles) == len(tasks)
        and parents.keys() <= statuses.keys()
        and (examples := _bypass_examples(parents, via, titles, statuses, blockers))
        # Keep the same graph summary ceiling. Counts take priority over examples.
        and len(json.dumps({**summary, "bypass_examples": examples}, ensure_ascii=False)) <= 4000
    ):
        summary["bypass_examples"] = examples
    if grounded:
        # Group labels once per source so compaction can keep the actual arrows.
        children: dict[str, set[str]] = {title: set() for title in titles.values()}
        for start, end in edges:
            children[titles[start]].add(titles[end])
        direct_successors: dict[str, JsonValue] = {
            title: list[JsonValue](sorted(names)) for title, names in children.items()
        }
        if len(json.dumps(direct_successors, ensure_ascii=False).encode()) <= 1024:
            summary["direct_successors"] = direct_successors
    if parents.keys() <= statuses.keys():
        if (
            blockers
            and len(titles) == len(tasks)
            and (
                exposure := _blocker_exposure(
                    blockers, titles, statuses, via, count_bypasses=count_bypasses
                )
            )
        ):
            summary["blocker_exposure"] = exposure
        # A shared ancestor reached through multiple branches counts only once.
        unfinished = {node for node in parents if statuses[node] != "DONE"}
        direct = Counter(p for node in unfinished for p in parents[node])
        downstream = Counter(p for node in unfinished for p in via[node] if p != node)
        counts_by_task: list[JsonValue] = []
        for node in order:
            if node not in unfinished:
                continue
            upstream = (via[node].keys() & unfinished) - {node}
            counts_by_task.append(
                {
                    "task": titles[node],
                    "predecessors": {
                        "direct": len(parents[node] & unfinished),
                        "indirect_only": len(upstream - parents[node]),
                        "total": len(upstream),
                    },
                    "successors": {
                        "direct": direct[node],
                        "indirect_only": downstream[node] - direct[node],
                        "total": downstream[node],
                    },
                }
            )
        if len(json.dumps(counts_by_task, ensure_ascii=False)) <= 2000:
            summary["unfinished_reachability"] = counts_by_task
    return summary


def _compactable_records(
    source: dict[str, JsonValue], refs: tuple[ContextReference, ...]
) -> WorkIntelligenceOutput | None:
    """Check the row mirror before compacting the model view, never for authorization."""
    data = source["typed_output"]
    assert isinstance(data, dict)
    reason = source.get("stop_reason")
    if reason == "REQUESTED_HANDOFF":
        try:
            request = RequestedHandoff.model_validate(source.get("requested_handoff"))
        except ValidationError:
            return None
        if request.typed_input or request.target_capability != "risk.explain":
            return None
    elif source.get("requested_handoff") is not None:
        return None
    elif reason == "WORK_VERIFIED_EVIDENCE_ONLY" and data.get("question_kind") == "EVIDENCE":
        # Older read-only responses predate the explicit clarification flag.
        data = {"needs_clarification": False, **data}
    elif reason != "WORK_INVESTIGATION_VERIFIED":
        return None
    if (
        source.get("artifact_refs") not in (None, [], source["evidence"])
        or len({ref.organization_id for ref in refs}) != 1
        or any(
            source.get(k)
            for k in (
                "proposed_actions",
                "safe_error_code",
                "interaction_outcome",
                "workflow_run_id",
                "draft_id",
                "proposal_id",
            )
        )
    ):
        return None
    try:
        work = WorkIntelligenceOutput.model_validate_json(json.dumps(data), strict=True)
    except ValidationError:
        return None
    if work.claims or work.needs_clarification:
        return None
    if len({row.evidence_id for row in work.evidence}) != len(refs):
        return None
    return work


def _project_assignment(work: WorkIntelligenceOutput) -> dict[str, JsonValue] | None:
    """Count one complete, unfiltered task list before reducing the model history."""
    pages, records = work.read_coverage, work.evidence
    if not pages or sum(p.read for p in pages) != len(records):
        return None
    project = pages[0].filters.get("project_id")
    limit = pages[0].filters.get("limit")
    if not isinstance(project, str) or type(limit) is not int or not 1 <= limit <= 20:
        return None
    filters = {"project_id": project, "limit": limit, "assigned_to_me": False}
    numbers: set[int] = set()
    for page in pages:
        number = page.filters.get("page")
        if (
            page.tool != "work.read_project_tasks"
            or type(number) is not int
            or number in numbers
            or page.filters.get("assigned_to_me") is not False
            or page.filters != {**filters, "page": number}
            or page.omitted
            or page.read > limit
            or (page.next_page is not None and page.next_page != number + 1)
            or not page.covered(pages)
        ):
            return None
        numbers.add(number)
    if len({r.resource_id for r in records}) != len(records) or any(
        r.resource_type != "TASK"
        or r.resource_version is None
        or r.fields.get("project_id") != project
        for r in records
    ):
        return None
    assigned = sum(r.fields.get("is_assigned") is True for r in records)
    unassigned = sum(r.fields.get("is_assigned") is False for r in records)
    return {
        "project_id": project,
        "assigned": assigned,
        "unassigned": unassigned,
        "unknown": len(records) - assigned - unassigned,
    }


def _retained_ids(
    records: tuple[EvidenceItem, ...],
    refs: tuple[ContextReference, ...],
    pinned: set[str],
    limit: int,
    *,
    grounded: bool,
    priority: Literal["done", "unassigned"] | None,
    focus: tuple[UUID, ...],
) -> set[str]:
    """Keep explicit targets and version-bound scores even at the smallest level."""
    tasks = {str(r.resource_id): r for r in records if r.resource_type == "TASK"}
    if len(tasks) != sum(r.resource_type == "TASK" for r in records):
        return set()
    links = related_tasks(records, set())
    required: set[str] = set()
    focused: dict[UUID, str] = {}
    for row, ref in zip(records, refs, strict=True):
        if ref.reference_id in focus:
            focused[ref.reference_id] = row.evidence_id
        if row.resource_type in ("BLOCKER", "DEPENDENCY") and row.evidence_id not in links:
            return set()
        if row.resource_type == "ACCEPTANCE_CRITERION":
            owner = row.fields.get("task_id")
            if not isinstance(owner, str) or owner not in tasks:
                return set()
            required.add(tasks[owner].evidence_id)
        if row.resource_type == "RISK_CONTEXT":
            task = tasks.get(str(row.resource_id))
            if (
                not task
                or row.resource_version is None
                or task.resource_version != row.resource_version
            ):
                return set()
            required.update((row.evidence_id, task.evidence_id))
        if (
            row.resource_type in ("PROJECT", "BLOCKER", "ACCEPTANCE_CRITERION")
            or str(ref.reference_id) in pinned
        ):
            required.add(row.evidence_id)
            required.update(t.evidence_id for t in links.get(row.evidence_id, ()))
    if required and limit <= len(required):
        return required
    if priority:
        # Fill the remaining slots from one complete project list. Pins win
        # even if more tasks match the requested status than fit in history.
        for target in focus:
            if len(required) == limit:
                break
            if target in focused:
                required.add(focused[target])

        def secondary(row: EvidenceItem) -> bool:
            if priority == "done":
                return row.fields.get("status") != "DONE"
            return row.fields.get("is_assigned") is not False

        for task in sorted(records, key=secondary):
            if len(required) == limit:
                break
            required.add(task.evidence_id)
        return required
    if grounded and tasks:
        # Retain the task inventory before spending remaining slots on edges.
        inventory = required | {task.evidence_id for task in tasks.values()}
        if len(inventory) <= limit:
            for record in records:
                if len(inventory) == limit:
                    break
                inventory.add(record.evidence_id)
            return inventory
    keep = {r.evidence_id for r in select_fallback_records(records, limit=limit)}
    return keep | required


def _compact_task_fields(rows: list[JsonValue], coverage: dict[str, JsonValue]) -> None:
    tasks = [r for r in rows if isinstance(r, dict) and r.get("resource_type") == "TASK"]
    if len(tasks) < 2:
        return
    fields = [f for t in tasks if isinstance(f := t.get("fields"), dict)]
    if len(fields) != len(tasks):
        return
    if all(t.get("risk_context_in_call") is False for t in tasks):
        coverage["visible_tasks_risk_context_in_call"] = False
        for task in tasks:
            del task["risk_context_in_call"]
    for key, expected in (("project_id", str), ("is_assigned", bool)):
        value = fields[0].get(key)
        if isinstance(value, expected) and all(
            type(f.get(key)) is expected and f[key] == value for f in fields
        ):
            coverage[f"visible_tasks_{key}"] = value
            for task in tasks:
                current = task["fields"]
                assert isinstance(current, dict)
                task["fields"] = {k: v for k, v in current.items() if k != key}


def _compact_work_view(
    view: dict[str, JsonValue], removed: int, *, omissions: Counter[str] | None
) -> None:
    """Only modify fresh derived dictionaries. No canonical source data is edited."""
    data, coverage = view["typed_output"], view["work_coverage"]
    assert isinstance(data, dict) and isinstance(coverage, dict)
    rows = data["evidence"]
    assert isinstance(rows, list)
    times = [row["observed_at"] for row in rows if isinstance(row, dict)]
    shared_time = len(times) > 1 and all(t == times[0] for t in times)
    for row in rows:
        assert isinstance(row, dict)
        if shared_time:
            coverage["all_rows_observed_at"] = row.pop("observed_at")
        # Endpoints still carry their task IDs. Titles are present on those tasks.
        row.pop("observed_direct_edge", None)
        # A claim-free row already carries the three components and its citation ID.
        version = row.get("resource_version")
        if version is not None and row.get("evidence_id") == (
            f"{row['resource_type']}:{row['resource_id']}:{version}"
        ):
            del row["evidence_id"]
    paths = coverage.get("visible_project_paths")
    if isinstance(paths, dict):
        # Optional derived tables can be recovered from the visible direct edges.
        paths.pop("root_paths", None)
        paths.pop("unfinished_reachability", None)
    if removed:
        if omissions:
            coverage["omitted_by_type"] = dict(omissions)
            if omissions["TASK"]:
                coverage.pop("visible_task_counts", None)
                coverage.pop("visible_task_status", None)
                coverage.pop("visible_task_counts_by_project", None)
            _compact_task_fields(rows, coverage)
        coverage["omitted_from_model_view"] = removed
        coverage["scope"] = "PARTIAL"
        coverage.pop("blocker_exposure", None)
        coverage["visible_rows"] = len(rows)
        coverage.pop("visible_project_paths", None)
        coverage.pop("downstream_by_task", None)
        pages = data.get("read_coverage")
        if isinstance(pages, list):
            # Rows have no per-page provenance. Preserve filters and cursors without
            # attributing pre-reduction counts to a partial model view.
            data["read_coverage"] = [
                {k: v for k, v in page.items() if k not in ("shown", "read", "omitted")}
                for page in pages
                if isinstance(page, dict)
            ]


def _edge_table(view: dict[str, JsonValue]) -> None:
    """Encode only verified, same-project edges. Local indices never leave this result."""
    data, coverage = view["typed_output"], view["work_coverage"]
    assert isinstance(data, dict) and isinstance(coverage, dict)
    rows = data["evidence"]
    assert isinstance(rows, list)
    tasks = [r for r in rows if isinstance(r, dict) and r["resource_type"] == "TASK"]
    edges = [r for r in rows if isinstance(r, dict) and r["resource_type"] == "DEPENDENCY"]
    if not edges or not tasks:
        return
    local: dict[str, int] = {}
    projects: dict[str, str] = {}
    for task in tasks:
        key, fields = task["resource_id"], task.get("fields")
        if not isinstance(key, str) or key in local or not isinstance(fields, dict):
            return
        project = fields.get("project_id")
        if not isinstance(project, str) or task.get("resource_version") is None:
            return
        local[key] = len(local) + 1
        projects[key] = project

    pairs: list[JsonValue] = []
    columns = [
        "predecessor_local_task",
        "successor_local_task",
        "reference_id",
        "resource_id",
        "resource_version",
    ]
    if "all_rows_observed_at" not in coverage:
        columns.append("observed_at")
    for edge in edges:
        fields = edge.get("fields")
        if set(edge) != {"resource_type", "fields", *columns[2:]} or not isinstance(fields, dict):
            return
        if set(fields) != {"predecessor_task_id", "successor_task_id"}:
            return
        a, b = fields["predecessor_task_id"], fields["successor_task_id"]
        if (
            not isinstance(a, str)
            or not isinstance(b, str)
            or a not in local
            or b not in local
            or projects[a] != projects[b]
            or a == b
        ):
            return
        pairs.append([local[a], local[b], *(edge[k] for k in columns[2:])])

    _compact_task_fields(rows, coverage)
    task_columns = ["local_task", "reference_id", "resource_id", "resource_version", "fields"]
    for key in (
        "observed_at",
        "risk_context_in_call",
        "days_overdue",
        "has_blocker_read_in_this_call",
        "evidence_id",
    ):
        if any(key in t for t in tasks):
            task_columns.append(key)
    if any(set(t) - {"resource_type", *task_columns} for t in tasks):
        return
    task_rows: list[JsonValue] = [
        [local[str(t["resource_id"])], *(t.get(k) for k in task_columns[1:])] for t in tasks
    ]
    coverage.pop("visible_project_paths", None)
    data["evidence"] = [
        r for r in rows if isinstance(r, dict) and r["resource_type"] not in ("TASK", "DEPENDENCY")
    ]
    data["task_table"] = {"columns": list(task_columns), "rows": task_rows}
    data["dependency_table"] = {
        "columns": list(columns),
        "rows": pairs,
        "local_task_scope": "this result only; use reference_id for tools",
    }


def _risk_mirrors(output: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Keep every assertion and source. Only factor out byte-identical observation text."""
    data = output.get("typed_output")
    if not isinstance(data, dict) or output.get("stop_reason") != "COMPLETED":
        return output
    try:
        card = RiskInvestigationOutput.model_validate_json(json.dumps(data), strict=True)
    except ValidationError:
        return output
    observations = {o.id: o.text for o in card.observations}
    if len(observations) != len(card.observations):
        return output
    explanation = data["explanation"]
    assert isinstance(explanation, dict)
    entries = explanation["observation_explanations"]
    assert isinstance(entries, list)
    compact: list[JsonValue] = []
    for entry, e in zip(entries, card.explanation.observation_explanations, strict=True):
        if len(e.observation_ids) == 1 and observations.get(e.observation_ids[0]) == e.text:
            assert isinstance(entry, dict)
            entry = {**entry, "text_from_observation": True}
            del entry["text"]
        compact.append(entry)
    view = dict(output)
    if view.get("artifact_refs") == view["evidence"]:
        del view["artifact_refs"]
    view["typed_output"] = {
        **data,
        "explanation": {**explanation, "observation_explanations": compact},
    }
    return view


def _compact_risk(output: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Collapse only exact mirrors in a stored explanation, preserving source bindings."""
    data = output.get("typed_output")
    if not isinstance(data, dict) or output.get("stop_reason") != "STORED_RATIONALE_FALLBACK":
        return output
    try:
        card = RiskInvestigationOutput.model_validate_json(json.dumps(data), strict=True)
    except ValidationError:
        return output
    if not card.fallback or output.get("requested_handoff") or output.get("proposed_actions"):
        return output
    view = dict(output)
    if view.get("artifact_refs") == view["evidence"]:
        del view["artifact_refs"]
    explanation = card.explanation
    if (
        explanation.limitations == card.limitations
        and explanation.recommendations == card.recommendations
        and len(explanation.observation_explanations) == len(card.observations)
        and all(
            e.observation_ids == (o.id,)
            and e.text == o.text
            and e.source_ids == o.source_ids
            and not e.assertions
            for e, o in zip(explanation.observation_explanations, card.observations, strict=True)
        )
    ):
        view["typed_output"] = {
            **data,
            "explanation": {
                "same_as_stored_observations_and_notes": True,
                "replan_requested": explanation.replan_requested,
            },
        }
    return view


class WorkEvidenceProjection:
    """Rebuild from ordered, retained tool pairs on every history projection."""

    @classmethod
    def for_prompt(cls, version: str) -> "WorkEvidenceProjection":
        return cls(
            grounded=version in GROUNDED_PROMPT_VERSIONS,
            assignment_counts=version in FOCUSED_PROMPT_VERSIONS,
            count_bypasses=version in SCORE_PROMPT_VERSIONS,
            blocker_impact=version in CONCISE_PROMPT_VERSIONS,
        )

    def __init__(
        self,
        *,
        grounded: bool = False,
        blocker_impact: bool = False,
        assignment_counts: bool = False,
        count_bypasses: bool = False,
    ) -> None:
        self._count_bypasses = count_bypasses
        self._assignment_counts = assignment_counts
        self._grounded = grounded
        self._blocker_impact = blocker_impact
        self._compactable: dict[str, WorkIntelligenceOutput | None] = {}
        self._paths_by_call: dict[str, dict[str, JsonValue]] = {}
        self._downstream_by_call: dict[str, dict[str, JsonValue]] = {}
        self._risk: dict[str, dict[str, JsonValue]] = {}
        self._risk_tasks: set[tuple[UUID, UUID, int | None]] = set()
        self._seen: dict[UUID, tuple[ContextReference, str, str]] = {}
        self._sources: dict[str, tuple[dict[str, JsonValue], tuple[ContextReference, ...]]] = {}

    @property
    def has_work_and_risk(self) -> bool:
        return bool(self._sources and self._risk)

    def project(
        self,
        scope: RunScope,
        descriptor: InvocationDescriptor,
        payload: ToolResultPayload,
        visible: JsonValue,
    ) -> JsonValue:
        """Derive the handle from the settled call, never from model-visible data."""
        if isinstance(visible, dict) and visible.get("agent_id") == "work_intelligence":
            visible = dict(visible)
            visible.pop("evidence_set_ref", None)
            visible.pop("evidence_set_summary", None)
            if descriptor.tool_version == "2.0.0" and payload.loaded_skill is None:
                try:
                    result = DelegateAgentOutputV2.model_validate(payload.output)
                    if payload.references == result.evidence and (
                        work := verified_work(scope, result)
                    ):
                        visible["evidence_set_summary"] = EvidenceSummary.from_work(
                            work
                        ).model_dump(mode="json")
                        visible["evidence_set_ref"] = str(descriptor.invocation_id)
                except ValueError:
                    # Legacy observations remain readable without a reusable handle.
                    pass
        return self(descriptor.call_id, visible, payload.references)

    def reduce(
        self, items: tuple[ToolItem, ...], limit: int | HistoryEncoding | None
    ) -> tuple[tuple[ToolItem, ...], tuple[ContextReference, ...]]:
        """Try representation-only compaction first, then rebuild from retained rows."""
        if limit == "evidence_only" and not self._blocker_impact:
            return items, ()
        if limit == "table_with_paths" and not self._paths_by_call:
            return items, ()
        table = limit in ("table_with_paths", "table", "evidence_only")
        if table and not self._grounded:
            return items, ()
        fresh = WorkEvidenceProjection(
            grounded=self._grounded,
            assignment_counts=self._assignment_counts,
            count_bypasses=self._count_bypasses,
            blocker_impact=self._blocker_impact and limit in (None, "table_with_paths", "table"),
        )
        omitted: list[ContextReference] = []
        result: list[ToolItem] = []
        pinned: set[str] = set()
        completion_calls: dict[str, WorkAnswerRequest] = {}
        for item in items:
            if (
                item.call
                and item.call.name == "delegate_agent"
                and item.call.arguments.get("agent_id") == "work_intelligence"
                and isinstance(request := item.call.arguments.get("work_request"), dict)
            ):
                try:
                    parsed = WorkAnswerRequest.model_validate(request)
                    if parsed.completion_lookup:
                        completion_calls[item.call.call_id] = parsed
                except ValidationError:
                    pass
            if item.call and isinstance(ids := item.call.arguments.get("context_ref_ids"), list):
                pinned.update(key for key in ids if isinstance(key, str))
        for item in items:
            call_id = item.call_id
            if item.kind != "tool_result" or not call_id:
                result.append(item)
                continue
            if call_id in self._risk:
                result.append(item.model_copy(update={"content": self._risk[call_id]}))
                continue
            if call_id not in self._sources:
                result.append(item)
                continue
            source: dict[str, JsonValue]
            source, refs = self._sources[call_id]
            data = source["typed_output"]
            assert isinstance(data, dict)
            removed = 0
            assignment = None
            omissions = None
            rows = data["evidence"]
            assert isinstance(rows, list)
            if call_id not in self._compactable:
                self._compactable[call_id] = _compactable_records(source, refs)
            work = self._compactable[call_id]
            records = work.evidence if work else ()
            # A pending handoff may depend on any row. Only deduplicate its representation.
            if (
                records
                and not source.get("requested_handoff")
                and isinstance(limit, int)
                and len(records) > limit
            ):
                pinned.update(
                    str(ref.reference_id)
                    for ref in refs
                    if ref.resource_type == "TASK"
                    and (ref.organization_id, ref.resource_id, ref.version) in self._risk_tasks
                )
                if self._assignment_counts and work:
                    assignment = _project_assignment(work)
                priority: Literal["done", "unassigned"] | None = None
                if assignment is not None:
                    priority = "done" if call_id in completion_calls else "unassigned"
                focus: tuple[UUID, ...] = ()
                if priority == "done" and work:
                    request = completion_calls[call_id]
                    if request.completion_task_title and isinstance(work.completion_focus, UUID):
                        focus = (work.completion_focus,)
                    elif request.completion_task_titles:
                        focus = tuple(
                            ref for ref in work.completion_matches if isinstance(ref, UUID)
                        )
                keep = _retained_ids(
                    records,
                    refs,
                    pinned,
                    limit,
                    grounded=self._grounded,
                    priority=priority,
                    focus=focus,
                )
                if keep and len(keep) < len(records):
                    mask = [r.evidence_id in keep for r in records]
                    dropped = [ref for ref, kept in zip(refs, mask, strict=True) if not kept]
                    omitted.extend(dropped)
                    removed = len(dropped)
                    if self._grounded:
                        omissions = Counter(ref.resource_type for ref in dropped)
                    refs = tuple(ref for ref, kept in zip(refs, mask, strict=True) if kept)
                    visible: list[JsonValue] = [
                        row for row, kept in zip(rows, mask, strict=True) if kept
                    ]
                    if (
                        work
                        and isinstance(work.completion_focus, UUID)
                        and not any(ref.reference_id == work.completion_focus for ref in refs)
                    ):
                        data = {**data, "completion_focus": "UNVERIFIED"}
                    if work and work.completion_matches:
                        remaining = {ref.reference_id for ref in refs}
                        matches: list[JsonValue] = [
                            "UNVERIFIED"
                            if isinstance(match, UUID) and match not in remaining
                            else str(match)
                            for match in work.completion_matches
                        ]
                        data = {**data, "completion_matches": matches}
                    source = {
                        **source,
                        "artifact_refs": [],
                        "evidence": [ref.model_dump(mode="json") for ref in refs],
                        "typed_output": {**data, "evidence": visible},
                    }
            view = fresh(call_id, source, refs)
            if records and isinstance(view, dict):
                _compact_work_view(view, removed, omissions=omissions)
                if removed and (impact := self._downstream_by_call.get(call_id)):
                    # Keep the display summary from the full, verified source only.
                    # Omitted references remain unavailable to downstream tools.
                    coverage = view["work_coverage"]
                    assert isinstance(coverage, dict)
                    coverage["downstream_by_task"] = impact
                    coverage["downstream_before_reduction"] = True
                if removed and assignment:
                    coverage = view["work_coverage"]
                    assert isinstance(coverage, dict)
                    coverage["complete_project_assignment"] = assignment
                    if call_id in completion_calls and all(
                        r.fields.get("status") in ("DONE", "TO_DO", "IN_PROGRESS") for r in records
                    ):
                        coverage["complete_project_status"] = {
                            "project_id": assignment["project_id"],
                            "total": len(records),
                            "done": sum(r.fields["status"] == "DONE" for r in records),
                        }
                if table:
                    _edge_table(view)
                # Encoding edges as a table also removes the full graph summary.
                # Preserve verified route counts when the richer table fits.
                coverage = view["work_coverage"]
                assert isinstance(coverage, dict)
                if (
                    removed or limit == "table_with_paths"
                ) and "visible_project_paths" not in coverage:
                    coverage.update(self._paths_by_call.get(call_id, {}))
            result.append(item.model_copy(update={"content": view}))
        return tuple(result), tuple(omitted)

    def __call__(
        self, call_id: str, output: JsonValue, refs: tuple[ContextReference, ...]
    ) -> JsonValue:
        if (
            not refs
            or not isinstance(output, dict)
            or output.get("status") != "COMPLETED"
            or output.get("evidence") != [ref.model_dump(mode="json") for ref in refs]
            or len({ref.reference_id for ref in refs}) != len(refs)
        ):
            return output
        if output.get("agent_id") == "risk":
            risk = _compact_risk(output)
            self._risk[call_id] = _risk_mirrors(risk) if self._grounded else risk
            self._risk_tasks.update(
                (r.organization_id, r.resource_id, r.version)
                for r in refs
                if r.resource_type in ("TASK", "RISK_CONTEXT")
            )
            return output
        if output.get("agent_id") != "work_intelligence":
            return output
        data = output.get("typed_output")
        if not isinstance(data, dict):
            return output
        if "task_fields_by_ref" in data:
            data = unpack_work_tasks(data, refs)
            output = {**output, "typed_output": data}
        rows = data.get("evidence")
        if not isinstance(rows, list) or len(rows) != len(refs):
            return output

        # Only join a complete one-to-one mirror. Keep unfamiliar shapes intact.
        joined: list[tuple[ContextReference, dict[str, JsonValue]]] = []
        for ref, row in zip(refs, rows, strict=True):
            if (
                not isinstance(row, dict)
                or row.get("resource_type") != ref.resource_type
                or row.get("resource_id") != str(ref.resource_id)
                or row.get("resource_version") != ref.version
                or row.get("observed_at") != ref.observed_at.isoformat().replace("+00:00", "Z")
                or not isinstance(row.get("fields"), dict)
                or "reference_id" in row
                or "same_fields_as_call" in row
                or "has_blocker_read_in_this_call" in row
                or "observed_direct_edge" in row
                or "risk_context_in_call" in row
                or "days_overdue" in row
            ):
                return output
            joined.append((ref, row))

        self._sources[call_id] = output, refs
        self._compactable.pop(call_id, None)
        self._downstream_by_call.pop(call_id, None)
        self._paths_by_call.pop(call_id, None)

        # Join by scoped IDs only. Titles are untrusted display data, never keys.
        tasks: dict[tuple[UUID, str], tuple[str, str]] = {}
        # RISK_CONTEXT uses the task UUID too. Only competing TASK rows make
        # the endpoint ambiguous.
        counts = Counter(
            (ref.organization_id, ref.resource_id)
            for ref, _ in joined
            if ref.resource_type == "TASK"
        )
        for ref, row in joined:
            if counts[ref.organization_id, ref.resource_id] != 1:
                continue
            fields = row["fields"]
            if ref.resource_type != "TASK" or not isinstance(fields, dict):
                continue
            title, project = fields.get("title"), fields.get("project_id")
            if isinstance(title, str) and 0 < len(title) <= 160 and isinstance(project, str):
                tasks[ref.organization_id, str(ref.resource_id)] = project, title

        # Recompute against visible rows after any context reduction.
        local_date = data.get("local_date")
        try:
            today = date.fromisoformat(local_date) if isinstance(local_date, str) else None
        except ValueError:
            today = None
        single_org = len({r.organization_id for r in refs}) == 1
        risk_counts = Counter(
            (ref.organization_id, ref.resource_id)
            for ref, _ in joined
            if ref.resource_type == "RISK_CONTEXT"
        )
        risk_keys = {
            (ref.organization_id, ref.resource_id, ref.version)
            for ref, _ in joined
            if ref.resource_type == "RISK_CONTEXT"
            and ref.version is not None
            and risk_counts[ref.organization_id, ref.resource_id] == 1
        }
        task_keys = {
            (ref.organization_id, ref.resource_id, ref.version)
            for ref, _ in joined
            if ref.resource_type == "TASK" and counts[ref.organization_id, ref.resource_id] == 1
        }
        checked = task_keys & risk_keys
        unverified_edges = 0
        scored = 0
        edges: list[tuple[str, str]] = []
        statuses: dict[str, str] = {}
        project_counts: dict[str, Counter[str]] = {}
        assigned = unassigned = 0
        overdue = done = not_due = 0
        projected: list[JsonValue] = []
        repeated = 0
        for ref, row in joined:
            if ref.resource_type == "RISK_CONTEXT":
                risk_fields = row["fields"]
                assert isinstance(risk_fields, dict)
                key = (ref.organization_id, ref.resource_id, ref.version)
                has_task = (ref.organization_id, ref.resource_id) in counts
                if risk_fields.get("score") is not None:
                    if (
                        risk_fields.get("state") != "READY"
                        or risk_fields.get("scope") != "MANAGER"
                        or not single_org
                        or key not in risk_keys
                        or (has_task and key not in checked)
                    ):
                        row = row.copy()
                        row["fields"] = {**risk_fields, "score": None}
                    elif key in checked:
                        scored += 1
            # Compare all facts, including nested timestamps and exact JSON scalar types.
            facts = json.dumps({k: v for k, v in row.items() if k != "observed_at"}, sort_keys=True)
            previous = self._seen.get(ref.reference_id)
            item = {**row, "reference_id": str(ref.reference_id)}
            if previous and previous[0].same_observation(ref) and previous[1] == facts:
                del item["fields"]
                item["same_fields_as_call"] = previous[2]
                repeated += 1
            else:
                self._seen[ref.reference_id] = (ref, facts, call_id)
            fields = item.get("fields")
            if ref.resource_type == "TASK":
                task_fields = row["fields"]
                assert isinstance(task_fields, dict)
                item["risk_context_in_call"] = (
                    ref.organization_id,
                    ref.resource_id,
                    ref.version,
                ) in checked
                if self._assignment_counts:
                    assigned += task_fields.get("is_assigned") is True
                    unassigned += task_fields.get("is_assigned") is False
                status = task_fields.get("status")
                project_id = task_fields.get("project_id")
                bucket = None
                if isinstance(status, str) and status in {"TO_DO", "IN_PROGRESS", "DONE"}:
                    statuses[str(ref.resource_id)] = status
                    if self._count_bypasses and isinstance(project_id, str) and project_id:
                        bucket = project_counts.setdefault(project_id, Counter())
                        bucket["total"] += 1
                        bucket[status] += 1
                if status == "DONE":
                    done += 1
                due = task_fields.get("due_date")
                if (
                    today is not None
                    and isinstance(due, str)
                    and status in ("TO_DO", "IN_PROGRESS")
                ):
                    try:
                        days = (today - date.fromisoformat(due)).days
                    except ValueError:
                        pass
                    else:
                        item["days_overdue"] = max(0, days)
                        if days > 0:
                            overdue += 1
                            if bucket is not None:
                                bucket["overdue"] += 1
                        else:
                            not_due += 1
            if ref.resource_type == "DEPENDENCY":
                original = row["fields"]
                assert isinstance(original, dict)
                source = original.get("predecessor_task_id")
                target = original.get("successor_task_id")
                if isinstance(source, str) and isinstance(target, str):
                    edges.append((source, target))
                    before = tasks.get((ref.organization_id, source))
                    after = tasks.get((ref.organization_id, target))
                    if not before or not after or before[0] != after[0] or source == target:
                        unverified_edges += 1
                    elif isinstance(fields, dict):
                        item["observed_direct_edge"] = {
                            "predecessor_title": before[1],
                            "successor_title": after[1],
                        }
                else:
                    unverified_edges += 1
            projected.append(item)

        view = dict(output)
        if view.get("artifact_refs") == view["evidence"]:
            del view["artifact_refs"]
        del view["evidence"]
        projected_data: dict[str, JsonValue] = {**data, "evidence": projected}
        summary: dict[str, JsonValue] = {}
        pages = data.get("read_coverage")
        # Empty successful reads have no blocker row to identify the task by name.
        if isinstance(pages, list) and pages and len({ref.organization_id for ref in refs}) == 1:
            try:
                reads = [WorkReadCoverage.model_validate(p, strict=True) for p in pages]
            except ValidationError:
                reads = []
            if reads:
                summary = _page_summary(
                    reads,
                    {str(r.resource_id) for r in refs if r.resource_type == "TASK"},
                    {key: project for (_, key), (project, _) in tasks.items()},
                )
                if self._count_bypasses and not unverified_edges:
                    impact = _downstream(
                        reads,
                        tasks,
                        edges,
                        refs[0].organization_id,
                        [str(r.resource_id) for r in refs if r.resource_type == "DEPENDENCY"],
                    )
                    if impact:
                        self._downstream_by_call[call_id] = impact
                        summary["downstream_by_task"] = impact
                if paths := _project_paths(
                    reads,
                    tasks,
                    edges,
                    refs[0].organization_id,
                    statuses,
                    grounded=self._grounded,
                    count_bypasses=self._count_bypasses,
                    blockers=_active_blockers(joined, tasks)
                    if self._blocker_impact and not unverified_edges
                    else {},
                ):
                    if "blocker_exposure" in paths:
                        summary["blocker_exposure"] = paths.pop("blocker_exposure")
                    summary["visible_project_paths"] = paths
                    if self._count_bypasses and not unverified_edges and paths.get("joins"):
                        # Reuse the bounded display summaries of the verified DAG.
                        # No evidence IDs or new read permissions survive here.
                        display = {"verified_joins_before_reduction": paths["joins"]}
                        detail = {
                            k: paths[k] for k in ("root_paths", "bypass_examples") if k in paths
                        }
                        if detail:
                            display["verified_paths_before_reduction"] = detail
                        self._paths_by_call[call_id] = display
                    if "direct_successors" in paths:
                        for row in projected:
                            if isinstance(row, dict):
                                row.pop("observed_direct_edge", None)
            labeled: list[JsonValue] = []
            blocker_reads: set[str] = set()
            for page in pages:
                if (
                    isinstance(page, dict)
                    and page.get("tool") == "work.read_blockers"
                    and page.get("resolution") == "UNIQUE"
                    and "observed_task_title" not in page
                    and isinstance(filters := page.get("filters"), dict)
                    and isinstance(task_id := filters.get("task_id"), str)
                ):
                    blocker_reads.add(task_id)
                    if task := tasks.get((refs[0].organization_id, task_id)):
                        page = {**page, "observed_task_title": task[1]}
                if isinstance(page, dict) and "edge_ids" in page:
                    page = {k: v for k, v in page.items() if k != "edge_ids"}
                labeled.append(page)
            projected_data["read_coverage"] = labeled
            if "project_blocker_pages" not in summary and any(
                isinstance(p, dict) and p.get("tool") == "work.read_blockers" for p in pages
            ):
                for ref, item in zip(refs, projected, strict=True):
                    if ref.resource_type == "TASK" and isinstance(item, dict):
                        item["has_blocker_read_in_this_call"] = (
                            str(ref.resource_id) in blocker_reads
                        )
        # Count only the retained tasks, before shared fields are folded into coverage.
        if self._assignment_counts and single_org and counts and len(counts) == len(task_keys):
            summary["visible_task_assignment"] = {
                "assigned": assigned,
                "unassigned": unassigned,
                "unknown": len(counts) - assigned - unassigned,
            }
        if len(task_keys) > 1 and single_org:
            summary["visible_task_risk"] = {
                "tasks": len(task_keys),
                "ready_with_score": scored,
                "checked_without_score": len(checked) - scored,
                "unchecked": len(task_keys) - len(checked),
            }
        if today is not None and any(ref.resource_type == "TASK" for ref in refs):
            if (
                len(counts) == done + overdue + not_due
                and all(n == 1 for n in counts.values())
                and len({org for org, _ in counts}) == 1
            ):
                summary["visible_task_counts"] = {
                    "total": len(counts),
                    "done": done,
                    "unfinished": overdue + not_due,
                    "overdue": overdue,
                    "unfinished_not_overdue": not_due,
                }
                # One Work call can carry several projects. Never divide its
                # call-wide total between projects or infer a missing deadline.
                if (
                    single_org
                    and len(project_counts) > 1
                    and sum(c["total"] for c in project_counts.values()) == len(counts)
                ):
                    summary["visible_task_counts_by_project"] = {
                        key: {
                            "total": c["total"],
                            "done": c["DONE"],
                            "in_progress": c["IN_PROGRESS"],
                            "to_do": c["TO_DO"],
                            "overdue": c["overdue"],
                        }
                        for key, c in project_counts.items()
                    }
            elif single_org and len(statuses) == len(task_keys) == len(counts) and counts:
                # A missing deadline prevents overdue arithmetic, not a status count.
                summary["visible_task_status"] = {"total": len(counts), "done": done}
            if not risk_keys:
                summary["stored_scores"] = "NOT_CHECKED_IN_THIS_CALL"
            summary["completion_dates"] = "NOT_CHECKED_DUE_DATES_ONLY"
            if not any(ref.resource_type == "ACCEPTANCE_CRITERION" for ref in refs):
                summary["formal_acceptance_criteria"] = "NOT_VERIFIED_IN_THIS_CALL"
        if self._grounded and unverified_edges:
            summary["unverified_dependency_endpoints"] = unverified_edges
            summary.pop("visible_project_paths", None)
        view["typed_output"] = projected_data
        view["work_coverage"] = {
            **summary,
            "returned_by_type": dict(Counter(ref.resource_type for ref in refs)),
            "repeated_rows": repeated,
            "new_or_changed_rows": len(refs) - repeated,
        }
        return view
