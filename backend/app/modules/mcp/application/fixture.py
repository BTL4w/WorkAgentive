from typing import Literal
from uuid import UUID

from mcp import types
from mcp.server import ServerRequestContext
from pydantic import BaseModel, ConfigDict, ValidationError


class GetTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: UUID


class Task(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: UUID
    title: str
    status: Literal["IN_PROGRESS"]
    version: int


TASK = Task(
    id=UUID("11111111-1111-4111-8111-111111111111"),
    title="Kiểm tra giao diện đăng nhập",
    status="IN_PROGRESS",
    version=1,
)
TOOL = types.Tool(
    name="get_task",
    description=(
        "Read a mock task by UUID for local testing only. Returns id, title, status and "
        "version. Check the fixture UUID if not found. Never accesses or changes real tasks."
    ),
    input_schema=GetTask.model_json_schema(),
    output_schema=Task.model_json_schema(),
    annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
)


async def list_tools(
    _: ServerRequestContext[dict[str, object]], params: types.PaginatedRequestParams | None
) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[TOOL])


def error(message: str) -> types.CallToolResult:
    return types.CallToolResult(
        is_error=True, content=[types.TextContent(type="text", text=message)]
    )


async def call_tool(
    _: ServerRequestContext[dict[str, object]], params: types.CallToolRequestParams
) -> types.CallToolResult:
    if params.name != TOOL.name:
        return error("Unknown tool. Use tools/list.")
    try:
        args = GetTask.model_validate(params.arguments)
    except ValidationError:
        return error("Provide only task_id as a UUID.")
    if args.task_id != TASK.id:
        return error("Mock task not found. Check the fixture UUID.")
    return types.CallToolResult(
        structured_content=TASK.model_dump(mode="json"),
        content=[types.TextContent(type="text", text=TASK.model_dump_json())],
    )
