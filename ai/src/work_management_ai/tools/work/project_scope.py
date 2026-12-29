"""Reads with a project key or a task whose owner the Work service can check."""

from uuid import UUID

from work_management_ai.runtime.contracts import ContextReference, JsonValue

PROJECT_PAGES = frozenset(
    {
        "work.read_project_tasks",
        "work.search_tasks",
        "work.read_project_dependencies",
        "work.read_project_blockers",
    }
)
SCOPED_READS = PROJECT_PAGES | {
    "work.read_resource",
    "work.read_dependency_graph",
    "work.read_blockers",
}


def allows_project_read(
    project: ContextReference, tool: str, arguments: dict[str, JsonValue]
) -> bool:
    if (
        project.resource_type.upper() != "PROJECT"
        or project.version is None
        or not project.freshness_required
        or tool not in SCOPED_READS
    ):
        return False
    if tool in PROJECT_PAGES:
        return arguments.get("project_id") == str(project.resource_id)
    target = arguments.get("task_id")
    if tool == "work.read_resource":
        target = arguments.get("reference")
        if arguments.get("resource_type") == "PROJECT":
            return target == str(project.resource_id)
        if arguments.get("resource_type") != "TASK":
            return False
    # Never resolve an unscoped title. The backend checks the task's current project.
    try:
        return isinstance(target, str) and str(UUID(target)) == target
    except ValueError:
        return False
