"""Synthetic projects for comparing the released investigation Skill with no guidance."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from random import Random
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, Field

from work_management_ai.agents.work_intelligence.contracts import EvidenceItem
from work_management_ai.runtime.contracts import ActorReference, JsonValue

from .orchid import ProjectRecords

type Scenario = Literal["checkout", "warehouse", "warehouse_done"]
type Arm = Literal["A", "release"]
type Prompt = Literal["A", "C"]


class Obstacle(BaseModel):
    task: str
    status: Literal["OPEN"]
    cause: str


class ReviewKey(BaseModel):
    project: str
    blocker: Obstacle
    edges: tuple[tuple[str, str], ...]
    due_dates: dict[str, str] = Field(default_factory=dict)
    unrelated: tuple[str, ...] = ()


class CaseFile(BaseModel):
    prompts: dict[str, tuple[str, ...]]
    review: ReviewKey


@dataclass(frozen=True)
class Case:
    question: str
    records: ProjectRecords
    root: EvidenceItem
    cause: EvidenceItem
    unrelated: tuple[EvidenceItem, ...]


@dataclass(frozen=True)
class Assignment:
    scenario: Scenario
    prompt: Prompt
    repetition: int
    arm: Arm

    def actor(self) -> ActorReference:
        # Both arms receive identical scoped project references in a pair.
        seed = f"p4/{self.scenario}/{self.prompt}/{self.repetition}"
        return ActorReference(
            organization_id=uuid5(NAMESPACE_URL, seed),
            membership_id=uuid5(NAMESPACE_URL, seed + "/manager"),
        )


def schedule() -> list[Assignment]:
    rng = Random(41526)
    pairs: list[tuple[Scenario, Prompt]] = [
        ("checkout", "A"),
        ("checkout", "C"),
        ("warehouse", "A"),
        ("warehouse", "C"),
        ("warehouse_done", "C"),
    ]
    order: list[Assignment] = []
    arms: tuple[Arm, Arm] = ("A", "release")
    for rep in range(1, 4):
        rng.shuffle(pairs)
        for project, prompt in pairs:
            for arm in rng.sample(arms, 2):
                order.append(Assignment(project, prompt, rep, arm))
    return order


def make_case(job: Assignment) -> Case:
    raw = json.loads((Path(__file__).parents[1] / "work-cases.json").read_text())
    source = CaseFile.model_validate(raw if job.scenario == "checkout" else raw["holdout"])
    key = source.review
    project_id = uuid5(NAMESPACE_URL, "p4/" + key.project)

    def item(
        kind: Literal["TASK", "BLOCKER", "DEPENDENCY", "PROJECT"],
        identity: str,
        **fields: JsonValue,
    ) -> EvidenceItem:
        uid = project_id if kind == "PROJECT" else uuid5(project_id, f"{kind}/{identity}")
        return EvidenceItem(
            evidence_id=f"{kind}:{uid}:1",
            resource_type=kind,
            resource_id=uid,
            resource_version=1,
            fields=fields,
            observed_at=datetime(2026, 12, 15, 2, tzinfo=UTC),
        )

    titles = {name for link in key.edges for name in link} | set(key.unrelated)
    # Extra resolved record from evaluations/t17/verify.sql.
    qr = "Dựng màn hình quét mã QR"
    if job.scenario == "checkout":
        titles.add(qr)
    tasks: dict[str, EvidenceItem] = {}
    for name in sorted(titles):
        status = "TO_DO"
        if name == key.blocker.task:
            status = "DONE" if job.scenario == "warehouse_done" else "IN_PROGRESS"
        elif name == qr:
            status = "DONE"
        elif name in key.unrelated:
            status = "IN_PROGRESS"
        tasks[name] = item(
            "TASK",
            name,
            title=name,
            status=status,
            project_id=str(project_id),
            due_date=key.due_dates.get(name),
        )
    edges = tuple(
        item(
            "DEPENDENCY",
            f"{before}/{after}",
            predecessor_task_id=str(tasks[before].resource_id),
            successor_task_id=str(tasks[after].resource_id),
        )
        for before, after in key.edges
    )
    root = tasks[key.blocker.task]
    cause = item(
        "BLOCKER",
        key.blocker.task,
        task_id=str(root.resource_id),
        text=key.blocker.cause,
        status=key.blocker.status,
        archived=False,
        history="MISSING",
        severity="CRITICAL",
    )
    blockers = [cause]
    if job.scenario == "checkout":
        blockers.append(
            item(
                "BLOCKER",
                qr,
                task_id=str(tasks[qr].resource_id),
                text="Thiếu mẫu QR cho màn hình di động. Đội thiết kế đã bàn giao mẫu ngày 09/12.",
                status="RESOLVED",
                severity="MEDIUM",
                archived=False,
                history="MISSING",
            )
        )
    ordered = list(tasks.values())
    Random(5400 + job.repetition).shuffle(ordered)
    return Case(
        source.prompts[job.prompt][-1],
        ProjectRecords(
            item("PROJECT", key.project, name=key.project), tuple(ordered), edges, tuple(blockers)
        ),
        root,
        cause,
        tuple(tasks[name] for name in key.unrelated),
    )
