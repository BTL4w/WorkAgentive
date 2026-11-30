"""Read packaged capability metadata through the current Specialist selector."""

from collections.abc import Callable, Iterable

import yaml
from pydantic import BaseModel

from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.manifests import load_yaml_resource
from work_management_ai.runtime.tool_loop_contracts import (
    BackendToolResult,
    RunScope,
    ToolInvocationContext,
)
from work_management_ai.runtime.tool_pipeline import ToolPolicyError
from work_management_ai.tools.agent_capabilities.contracts import (
    AgentCapabilitiesInput,
    AgentCapabilitiesOutput,
)

CAPABILITIES_TOOL = "get_agent_capabilities@1"
CAPABILITIES_TOOL_RESOURCE = ("work_management_ai.tools.agent_capabilities", "tool.yaml")


class AgentCapabilitiesBackend:
    def __init__(self, specialists: Callable[[RunScope], Iterable[tuple[AgentId, str]]]) -> None:
        self._specialists = specialists

    def _read(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> AgentCapabilitiesOutput:
        if context.tool_reference != CAPABILITIES_TOOL or context.tool_version != "1.0.0":
            raise ToolPolicyError("CAPABILITIES_TOOL_MISMATCH", stop_segment=True)
        value = AgentCapabilitiesInput.model_validate(arguments.model_dump())
        eligible = next(
            (
                agent_id
                for agent_id, _ in self._specialists(context.scope)
                if agent_id.value == value.agent_id and agent_id is not AgentId.ORCHESTRATOR
            ),
            None,
        )
        if eligible is None:
            return AgentCapabilitiesOutput(agent_id=value.agent_id, capabilities=())
        try:
            result = load_yaml_resource(
                f"work_management_ai.agents.{eligible.value}",
                "capabilities.yaml",
                AgentCapabilitiesOutput,
            )
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise ToolPolicyError("CAPABILITY_METADATA_UNAVAILABLE", stop_segment=True) from error
        if result.agent_id != value.agent_id or not result.capabilities:
            raise ToolPolicyError("CAPABILITY_METADATA_INVALID", stop_segment=True)
        return result

    async def execute(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> BackendToolResult:
        return BackendToolResult(output=self._read(context, arguments))

    async def reconcile(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> BackendToolResult:
        return await self.execute(context, arguments)

    async def revalidate_result(
        self, context: ToolInvocationContext, result: BackendToolResult
    ) -> None:
        if result.output != self._read(context, context.canonical_arguments):
            raise ToolPolicyError("CAPABILITY_DETAILS_STALE", stop_segment=True)
