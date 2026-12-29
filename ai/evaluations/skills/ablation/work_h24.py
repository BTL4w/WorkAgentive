"""Run the v21 Orchestrator and Work 1.7 together over synthetic, read-only records."""

from dataclasses import dataclass, replace
from uuid import UUID, uuid5

from pydantic import BaseModel

from evaluations.skills.ablation.orchid import OrchidReads
from evaluations.skills.ablation.work_live import checkout
from tests.fixtures.checkout_history import CheckoutTurn
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.agents.work_intelligence.tool_loop import WorkInvestigation
from work_management_ai.evaluation.tool_loop_harness import InMemoryBudget, make_harness
from work_management_ai.model_gateway.tool_contracts import NativeToolGateway
from work_management_ai.runtime.contracts import (
    AgentId,
    DelegationBrief,
    JsonValue,
    TextResponseBlock,
)
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.run_budget import BudgetReceipt, UsageReservation
from work_management_ai.runtime.tool_loop_contracts import (
    BackendToolResult,
    RunLease,
    RunScope,
    ToolInvocationContext,
)
from work_management_ai.runtime.tool_pipeline import ToolPolicyError
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
)

ASSIGNMENT = (
    "Trong dự án Sao Mai Checkout có bao nhiêu công việc đã giao và chưa giao? "
    "Nêu tên các việc chưa giao. Đã kiểm tra hết dự án chưa?"
)


@dataclass(frozen=True)
class Case:
    size: int
    unassigned: int | None = None
    question: str = ASSIGNMENT


CASES = {
    "complete": Case(10),
    "last": Case(24, 24),
    "large": Case(60, 1),
    "date": Case(
        10,
        question="Dự án Sao Mai Checkout có bao nhiêu việc đã xong? "
        "Chốt quy tắc ghi nhận giao dịch hoàn thành thực tế ngày nào?",
    ),
}


class Turn(CheckoutTurn):
    """Use the checkout discovery fixture, replacing its canned delegation with Work."""

    def __init__(self, key: str, gateway: NativeToolGateway):
        super().__init__("work")
        self.case_data = CASES[key]
        self.gateway = gateway
        self.base, original = checkout(self.case_data.question, resource="agent.v1_7.yaml")
        records = original.records
        tasks = list(records.tasks)
        for i in range(len(tasks) + 1, self.case_data.size + 1):
            uid = uuid5(records.project.resource_id, f"h24-{i}")
            tasks.append(
                tasks[0].model_copy(
                    update={
                        "resource_id": uid,
                        "evidence_id": f"TASK:{uid}:1",
                        "resource_version": 1,
                        "fields": {
                            **tasks[0].fields,
                            "status": "TO_DO",
                            "title": f"Kiểm tra quầy {i:02}",
                        },
                    }
                )
            )
        assigned = tuple(
            task.model_copy(
                update={"fields": {**task.fields, "is_assigned": i != self.case_data.unassigned}}
            )
            for i, task in enumerate(tasks, 1)
        )
        self.records = replace(records, tasks=assigned)
        self.children: list[dict[str, JsonValue]] = []

    async def delegate(self, ctx: ToolInvocationContext, args: BaseModel) -> BackendToolResult:
        actor = self.base.handoff.actor
        known = {ref.reference_id: ref for ref in self.allowed}
        if (
            not isinstance(args, DelegateAgentInputV2)
            or args.agent_id != AgentId.WORK_INTELLIGENCE
            or not args.context_ref_ids
            or args.evidence_set_ref is not None
            or not set(args.context_ref_ids).issubset(known)
            or actor.organization_id != ctx.scope.organization_id
            or actor.membership_id != ctx.scope.membership_id
        ):
            raise ToolPolicyError("WORK_CONTEXT_CHANGED")
        # Preserve discovery identities. A Work read of the same project has
        # a different binding and does not carry discovery's fingerprint.
        refs = tuple(known[key] for key in args.context_ref_ids)
        if any(ref.organization_id != actor.organization_id for ref in refs):
            raise ToolPolicyError("WORK_CONTEXT_CHANGED")
        reads = OrchidReads(actor, self.records, prior_reads=refs)
        handoff = self.base.handoff.model_copy(
            update={
                "brief": DelegationBrief(
                    objective=args.objective,
                    expected_result=args.expected_result,
                    constraints=args.constraints,
                ),
                "context_references": refs,
                "project_completion_only": bool(
                    args.work_request and args.work_request.completion_lookup
                ),
                "completion_task_titles": (
                    args.work_request.completion_task_titles
                    if args.work_request and args.work_request.completion_lookup
                    else None
                ),
                "completion_task_title": (
                    args.work_request.completion_task_title
                    if args.work_request and args.work_request.completion_lookup
                    else None
                ),
                "prefer_task_assignments": bool(
                    args.work_request and args.work_request.assignment_status
                ),
                "source_turn_ref": ctx.scope.turn_id,
                "orchestration_run_id": ctx.scope.orchestration_run_id,
                "idempotency_key": str(ctx.invocation_id),
            }
        )
        work = WorkInvestigation(
            handoff, self.base.manifest, reads, self.base.actor_resolver, reads
        )
        result = await work.run(self.gateway)
        self.allowed.extend(result.evidence)
        visible = {ref.resource_id for ref in result.evidence if ref.resource_type == "TASK"}
        self.children.append(
            dict(
                assignment=args.work_request.assignment_status if args.work_request else None,
                stop=result.stop_reason,
                tools=[r.tool_id for r in reads.requests],
                pages=result.typed_output.get("read_coverage", []),
                observed=len(
                    {x.resource_id for x in reads.delivered.values() if x.resource_type == "TASK"}
                ),
                visible=len(visible),
                visible_unassigned=sum(
                    item.resource_id in visible and item.fields["is_assigned"] is False
                    for item in self.records.tasks
                ),
                scope_ok=reads.scope_ok,
            )
        )
        output = work_delegation_output(work.run_id, result)
        return BackendToolResult(output=output, evidence=result.evidence)


class WorkTimeoutBudget(InMemoryBudget):
    """Diagnostic arm. Only the parent handoff deadline follows the Work manifest."""

    def __init__(self, seconds: float):
        super().__init__()
        self.seconds = seconds

    async def reserve(
        self, scope: RunScope, reservation: UsageReservation, *, lease: RunLease
    ) -> BudgetReceipt:
        receipt = await super().reserve(scope, reservation, lease=lease)
        if reservation.kind == "HANDOFF":
            return receipt.model_copy(update={"seconds_remaining": self.seconds})
        return receipt


async def run_case(
    key: str, gateway: NativeToolGateway, model_ref: str, *, work_timeout: bool = False
) -> dict[str, object]:
    turn = Turn(key, gateway)
    actor = turn.base.handoff.actor
    scope = RunScope(
        organization_id=actor.organization_id,
        membership_id=actor.membership_id,
        conversation_id=UUID(int=3),
        turn_id=UUID(int=4),
        orchestration_run_id=UUID(int=5),
    )
    orch, value, scope, lease, *_ = make_harness(
        scope=scope,
        message=turn.case_data.question,
        responses=(),
        prompt_version=SCORE_PROMPT_VERSION,
        backends=turn.backends,
        use_packaged_manifest=True,
        model_ref=model_ref,
        specialists=((AgentId.WORK_INTELLIGENCE, turn.base.manifest.delegation_summary),),
    )
    if work_timeout:
        orch.budget = WorkTimeoutBudget(turn.base.manifest.runtime.timeout_seconds)
    orch.gateway = gateway
    outcome = await orch.run_segment(value, scope=scope, lease=lease, checkpoint=None)
    row: dict[str, object] = dict(case=key, children=turn.children, kind=outcome.kind)
    if isinstance(outcome, PublishedResponse):
        row.update(
            status=outcome.output.status.value,
            stop=outcome.output.stop_reason,
            answer="\n".join(
                b.text for b in outcome.output.blocks if isinstance(b, TextResponseBlock)
            ),
        )
    return row
