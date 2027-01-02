"""Compare GUI.9 weekly JSON with the lossless model projection. No provider calls."""

import json
from argparse import ArgumentParser
from statistics import median
from timeit import repeat

from tokenizers import Tokenizer

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import build_conversation_prompt
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.delegation import filtered_delegate_v2_tool_schema
from work_management_ai.runtime.session_history import _workload_table
from work_management_ai.runtime.tool_registry import ToolRegistry


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("tokenizer", help="Local tokenizer.json")
    tokenizer = Tokenizer.from_file(parser.parse_args().tokenizer)
    registry = ToolRegistry.from_resources(
        (("work_management_ai.tools.delegation", "delegate.v2.yaml"),)
    )
    schema = registry.candidate_definitions(("delegate_agent@2",))[0].schema
    agents = (
        (AgentId.ASSIGNMENT, "Read weekly workload."),
        (AgentId.WORK_INTELLIGENCE, "Read tasks."),
    )
    prompt = build_conversation_prompt(
        skills=(),
        specialist_agents=agents,
        tools_available=True,
        allow_task_layout=True,
        prompt_version="orchestrator-tool-loop.v16",
    ).content
    tool = filtered_delegate_v2_tool_schema(
        schema, allowed_specialists=agents, allow_task_layout=True
    )
    for name, value in (
        ("prompt", str(prompt)),
        ("schema", json.dumps(tool.parameters, separators=(",", ":"))),
    ):
        print(name, len(tokenizer.encode(value, add_special_tokens=False).ids), "tokens")
    for count in (1, 12, 100):
        source = {
            "current_workload": {
                "week": 1,
                "project_tasks": 9,
                "rows": [
                    {
                        "member": f"Member {i}",
                        "allocated": i,
                        "capacity": 40,
                        "unknown_efforts": i % 2,
                    }
                    for i in range(count)
                ],
            }
        }

        def payload(compact: bool, data=source) -> str:
            return json.dumps(_workload_table(data) if compact else data, separators=(",", ":"))

        for compact in (False, True):
            tokens = len(tokenizer.encode(payload(compact), add_special_tokens=False).ids)
            elapsed = median(repeat(lambda compact=compact: payload(compact), number=100, repeat=5))
            print(
                count, "V2" if compact else "V1", tokens, "tokens", round(elapsed * 10000, 1), "us"
            )


if __name__ == "__main__":
    main()
