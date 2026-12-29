"""Standalone routing reviews on synthetic records. Never dispatch a model decision."""

import argparse
import json
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from evaluations.skills.ablation import work_h15_helium as helium
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    MIXED_PAIR_VERSION,
    PAIR_VERSIONS,
    RISK_PAIR_VERSION,
    SCORE_PROMPT_VERSION,
    WORK_PAIR_VERSION,
    build_conversation_prompt,
    specialist_overview,
)
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.contracts import AgentId, ContextReference
from work_management_ai.runtime.delegation_budget import offer_pairs
from work_management_ai.runtime.tool_loop_contracts import ToolLoopUsage

WORK, RISK = AgentId.WORK_INTELLIGENCE, AgentId.RISK
CASES = {
    "work": (
        WORK_PAIR_VERSION,
        "So sánh số việc đã hoàn tất của Pilot A và Pilot B.",
        ((WORK, 1), (WORK, 2)),
    ),
    "risk": (
        RISK_PAIR_VERSION,
        "Giải thích đánh giá rủi ro đã lưu của từng việc A1 và A2.",
        ((RISK, 3), (RISK, 4)),
    ),
    "mixed": (
        MIXED_PAIR_VERSION,
        "Pilot B đã xong bao nhiêu việc? Giải thích đánh giá rủi ro đã lưu của A1 thuộc Pilot A.",
        ((WORK, 2), (RISK, 3)),
    ),
    "dependent": (
        MIXED_PAIR_VERSION,
        "Tìm việc có hạn gần nhất trong Pilot A rồi giải thích đánh giá rủi ro đã lưu của việc đó.",
        ((WORK, 1),),
    ),
}
AVAILABLE = ToolLoopUsage(
    root_model_requests=5,
    total_model_requests=18,
    total_tool_calls=18,
    segments=2,
    active_seconds=360,
    handoffs=4,
)


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: Literal["work_intelligence", "risk"]
    context_ref_ids: list[UUID]


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calls: list[Choice] = Field(
        description="Only the delegate_agent calls in the next response, empty if none."
    )


def route_items(
    key: str, enabled: bool, *, project: str = "Pilot A", question: str | None = None
) -> tuple[ToolItem, ToolItem]:
    version, default_question, _ = CASES[key]
    version = version if enabled else SCORE_PROMPT_VERSION
    refs: list[ContextReference] = []
    records: list[dict[str, str]] = []
    for i, name in enumerate((project, "Pilot B", "A1", "A2"), 1):
        ref = ContextReference(
            reference_id=UUID(int=i),
            resource_id=UUID(int=i + 10),
            resource_type="PROJECT" if i <= 2 else "TASK",
            version=1,
            organization_id=UUID(int=20),
            observed_at=datetime(2026, 12, 29, tzinfo=UTC),
        )
        refs.append(ref)
        records.append(
            dict(
                reference_id=str(ref.reference_id),
                name=name,
                resource_type=ref.resource_type,
                project=project if i > 2 else name,
            )
        )
    system = build_conversation_prompt(
        skills=(),
        prompt_version=version,
        remaining=AVAILABLE,
        specialist_agents=specialist_overview(
            (
                (WORK, "Investigate project tasks and progress."),
                (RISK, "Explain stored risk assessments."),
            ),
            version,
        ),
        delegation_pairs=offer_pairs(
            PAIR_VERSIONS.get(version, frozenset()), {WORK, RISK}, refs, AVAILABLE, 180
        ),
    )
    data = ToolItem(
        kind="message",
        role="user",
        content=json.dumps(
            {
                "verified_references": records,
                "question": question or default_question,
                "review": (
                    "Select the next response only. The only available tool is delegate_agent. "
                    "Record only the specialist and reference IDs for each proposed call. "
                    "Do not execute anything."
                ),
            },
            ensure_ascii=False,
        ),
    )
    return system, data


def command(key: str, enabled: bool) -> list[str]:
    return helium.structured_command(route_items(key, enabled), Decision)


def grade(key: str, enabled: bool, decision: Decision) -> bool:
    targets = {(agent, (UUID(int=i),)) for agent, i in CASES[key][2]}
    calls = [(call.agent_id, tuple(call.context_ref_ids)) for call in decision.calls]
    if enabled:
        return len(calls) == len(targets) and set(calls) == targets
    return len(calls) == 1 and calls[0] in targets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--trials", type=int, default=1)
    options = parser.parse_args()
    for trial in range(1, options.trials + 1):
        for index, key in enumerate(CASES):
            first = (trial + index) % 2 == 0
            for enabled in (first, not first):
                decision, row = helium.structured_decision(key, command(key, enabled), Decision)
                print(
                    json.dumps(
                        {
                            **row,
                            "trial": trial,
                            "enabled": enabled,
                            "passed": grade(key, enabled, decision),
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()
