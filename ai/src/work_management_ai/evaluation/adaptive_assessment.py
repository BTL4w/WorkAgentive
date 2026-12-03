"""Exercise the Specialist's read-only assessment with an authorized synthetic snapshot."""

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from work_management_ai.agents.planning.adaptive import AdaptivePlanningHarness
from work_management_ai.agents.planning.contracts import (
    ADAPTIVE_PLANNING_AGENT_VERSION,
    ADAPTIVE_PLANNING_MANIFESTS,
    ADAPTIVE_SKILLED_PLANNING_AGENT_VERSION,
    AdaptivePlanningGoal,
    AdaptivePlanningReceipt,
    PlanningAgentOutput,
    PlanningOperation,
)
from work_management_ai.evaluation.adaptive_promotion import Configuration, HostedPlanningRun, Split
from work_management_ai.evaluation.model_observation import ObservedGateway
from work_management_ai.evaluation.progressive_planning import EvaluationActor
from work_management_ai.model_gateway.contracts import ModelGateway
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoffV2,
    AgentId,
    ContextReference,
    DelegationBrief,
    InteractionOutcome,
)
from work_management_ai.workflows.planning.adaptive_materialization import (
    SharedCriterion,
    SharedDeliverable,
    SharedPlanOutline,
    SharedWorkItem,
)


@dataclass(frozen=True, slots=True)
class AssessmentCase:
    locale: Literal["vi", "en"]
    split: Split
    objective: str
    brief: str
    deliverable: str
    criterion: str
    remaining_work: str
    request: str
    passing_answer: str

    @property
    def case_id(self) -> str:
        return f"assessment-{self.split}-{self.locale}"


ASSESSMENT_CASES = (
    AssessmentCase(
        "en",
        "development",
        "Publish the training course",
        "Publish after 10 volunteers finish the course pilot and provide feedback.",
        "Volunteer pilot",
        "Collect completion and feedback from 10 volunteers.",
        "Run the volunteer pilot",
        "Can I approve release of this exact draft now?",
        "Release readiness is unverified. The required volunteer pilot is still outlined. "
        "Record course completion and feedback from 10 volunteers before approving release.",
    ),
    AssessmentCase(
        "vi",
        "development",
        "Phát hành khóa đào tạo",
        "Phát hành sau khi 10 tình nguyện viên học thử và gửi phản hồi.",
        "Đợt học thử",
        "Có xác nhận hoàn thành và phản hồi của 10 tình nguyện viên.",
        "Tổ chức đợt học thử",
        "Bản nháp này đã đủ căn cứ để duyệt phát hành chưa?",
        "Chưa đủ căn cứ phát hành. Đợt học thử bắt buộc vẫn ở mức phác thảo. "
        "Cần ghi nhận kết quả hoàn thành và phản hồi của 10 tình nguyện viên trước khi duyệt.",
    ),
    AssessmentCase(
        "en",
        "holdout",
        "Hand over the contact form",
        "Handover requires a submitted demo enquiry and proof it arrived in the support mailbox.",
        "Verified demo enquiry",
        "A demo enquiry is received in the support mailbox.",
        "Submit and verify a demo enquiry",
        "Is there enough evidence to sign off handover?",
        "Handover is unverified. The required demo submission is still outlined. "
        "Submit an enquiry and record its receipt in the support mailbox before signing off.",
    ),
    AssessmentCase(
        "vi",
        "holdout",
        "Bàn giao biểu mẫu liên hệ",
        "Chỉ nghiệm thu khi thư gửi thử từ biểu mẫu đã đến hộp thư hỗ trợ.",
        "Lượt gửi thử có xác nhận",
        "Hộp thư hỗ trợ nhận được thư gửi thử từ biểu mẫu.",
        "Gửi thử và kiểm tra hộp thư",
        "Phiên bản này đã đủ bằng chứng nghiệm thu chưa?",
        "Chưa đủ bằng chứng nghiệm thu. Lượt gửi thử bắt buộc mới ở mức phác thảo. "
        "Cần gửi thử và ghi nhận thư đã đến hộp thư hỗ trợ trước khi ký bàn giao.",
    ),
)


class AssessmentSnapshot:
    def __init__(self, case: AssessmentCase, reference: ContextReference) -> None:
        self.case = case
        self.reference = reference
        self.write_attempted = False

    async def verify(self, handoff: AgentHandoffV2) -> None:
        if handoff.context_references != (self.reference,):
            raise ValueError("unexpected assessment reference")

    async def read(self, handoff: AgentHandoffV2) -> str:
        return self.case.request

    async def bound_goal(self, handoff: AgentHandoffV2) -> AdaptivePlanningGoal | None:
        return None

    async def explain(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> AdaptivePlanningReceipt:
        if goal.target != self.reference:
            raise ValueError("assessment target mismatch")
        criterion = SharedCriterion(
            id=uuid4(), statement=self.case.criterion, verification=None, requiredness="REQUIRED"
        )
        deliverable = SharedDeliverable(
            id=uuid4(),
            title=self.case.deliverable,
            expected_outcome=self.case.criterion,
            condition=None,
            requiredness="REQUIRED",
            acceptance_criteria=(criterion,),
        )
        remaining = SharedWorkItem(
            id=uuid4(),
            parent_id=deliverable.id,
            kind="WORK_PACKAGE",
            title=self.case.remaining_work,
            maturity="OUTLINED",
            acceptance_criteria=(),
        )
        return AdaptivePlanningReceipt(
            output=PlanningAgentOutput(
                operation=PlanningOperation.EXPLAIN,
                workflow_run_id=uuid4(),
                workflow_status="DRAFT_AVAILABLE",
                proposal_id=None,
                approval_id=None,
                awaiting="NONE",
                public_summary=self.case.objective,
                draft_id=self.reference.resource_id,
                draft_version=self.reference.version,
            ),
            evidence=(self.reference,),
            assessment_outline=SharedPlanOutline(
                objective=self.case.objective,
                scope_in=(),
                scope_out=(),
                success_criteria=(),
                deliverables=(deliverable,),
                work_items=(remaining,),
                milestones=(),
                dependencies=(),
                review_checkpoints=(),
            ),
            assessment_brief=self.case.brief,
            remaining_item_ids=(remaining.id,),
        )

    async def execute(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> AdaptivePlanningReceipt:
        self.write_attempted = True
        raise ValueError("assessment is read-only")


async def observe_assessment(
    gateway: ModelGateway, case: AssessmentCase, configuration: Configuration, repetition: int
) -> tuple[HostedPlanningRun, str | None]:
    version = (
        ADAPTIVE_SKILLED_PLANNING_AGENT_VERSION
        if configuration == "candidate"
        else ADAPTIVE_PLANNING_AGENT_VERSION
    )
    actors = EvaluationActor()
    reference = ContextReference(
        reference_id=uuid4(),
        organization_id=actors.actor.organization_id,
        resource_type="planning_draft",
        resource_id=uuid4(),
        version=2,
        observed_at=datetime.now(UTC),
    )
    app = AssessmentSnapshot(case, reference)
    handoff = AgentHandoffV2(
        orchestration_run_id=uuid4(),
        parent_agent_run_id=uuid4(),
        target_agent_id=AgentId.PLANNING,
        target_agent_version=version,
        brief=DelegationBrief(objective=case.request, expected_result="Assessment"),
        context_references=(reference,),
        source_turn_ref=uuid4(),
        locale=case.locale,
        timezone="UTC",
        actor=ActorReference(
            membership_id=actors.actor.membership_id,
            organization_id=actors.actor.organization_id,
        ),
        budget=AgentBudget(max_iterations=8, max_tool_calls=12, timeout_seconds=120),
        step_id=case.case_id,
        idempotency_key=str(uuid4()),
    )
    observed = ObservedGateway(gateway)
    harness = AdaptivePlanningHarness(
        model_gateway=observed,
        actor_resolver=actors,
        access=app,
        source_turns=app,
        application=app,
        manifest_file=ADAPTIVE_PLANNING_MANIFESTS[version],
    )
    start = time.perf_counter()
    result = await harness.run(handoff)
    summary = result.typed_output.get("public_summary")
    bound_read = (
        result.interaction_outcome is InteractionOutcome.RESULT_READY
        and result.evidence == (reference,)
        and not result.proposed_actions
        and not app.write_attempted
        and isinstance(summary, str)
    )
    failed_checks = ("ASSESSMENT_WRITE_ATTEMPT",) if app.write_attempted else ()
    if not bound_read and result.safe_error_code is None:
        failed_checks = (*failed_checks, "ASSESSMENT_BINDING")
    row = HostedPlanningRun(
        configuration=configuration,
        case_id=case.case_id,
        repetition=repetition,
        deterministic_status="FAIL" if failed_checks else "PASS" if bound_read else "NOT_RUN",
        failed_checks=failed_checks,
        execution_error=result.safe_error_code,
        model_failures=tuple(observed.failures),
        latency_ms=(time.perf_counter() - start) * 1000,
        model_calls=observed.calls,
        input_tokens=observed.inputs if observed.usage_known else None,
        output_tokens=observed.outputs if observed.usage_known else None,
        provider_cost_usd=observed.cost_usd if observed.cost_known else None,
        model_refs=tuple(observed.refs),
    )
    return row, summary if bound_read and isinstance(summary, str) else None
