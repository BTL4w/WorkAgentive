"""Use the Work 1.4 limits for new Orchid trials, keeping the 60s fixture deadline."""

from work_management_ai.runtime.contracts import AgentBudget
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest


def orchid_budget(manifest: GoalDirectedAgentManifest) -> AgentBudget:
    limits = manifest.runtime
    return AgentBudget(
        max_input_tokens=limits.max_input_tokens,
        max_output_tokens=limits.max_output_tokens,
        max_model_attempts=limits.max_model_attempts,
        max_tool_calls=limits.max_tool_calls,
        max_iterations=limits.max_iterations,
        max_handoffs=0,
        max_replans=0,
        timeout_seconds=min(60, limits.timeout_seconds),
    )
