# pyright: reportUnknownParameterType=false, reportMissingParameterType=false

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.modules.assistant.adapters.work_tools import RecordingToolExecutor, WorkToolExecutor
from app.modules.assistant.domain.models import InvocationStatus, ToolInvocation
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.domain.live_plan_change import DeliverableProgress
from app.modules.work.domain.approved_plan_outline import ApprovedPlanOutlineV1
from app.modules.work.domain.projects import Project
from app.modules.work.planning.domain.acceptance_criteria import AcceptanceCriterion
from work_management_ai.runtime.contracts import (
    ActorReference,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.runtime.manifests import ToolManifest, load_yaml_resource
from work_management_ai.runtime.tool_registry import ToolRegistry
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_materialization import SharedPlanOutline
from work_management_ai.workflows.planning.planning_assessment import (
    AssessedOutlineSource,
    CompletionAssessment,
    PlanningForecast,
)


class Resolver:
    async def resolve(self, **kwargs):
        raise AssertionError("actor resolution must happen after allowlist validation")


def registry() -> ToolRegistry:
    return ToolRegistry(
        (
            load_yaml_resource(
                "work_management_ai.tools.work.read_my_tasks", "tool.yaml", ToolManifest
            ),
            load_yaml_resource(
                "work_management_ai.tools.work.read_resource", "tool.yaml", ToolManifest
            ),
        )
    )


@pytest.mark.asyncio
async def test_tool_manifest_allowlist_denies_work_mutation_name() -> None:
    executor = WorkToolExecutor(
        actor_resolver=Resolver(),
        tool_registry=registry(),
        task_service=object(),  # type: ignore[arg-type]
        project_service=object(),  # type: ignore[arg-type]
        planning_service=object(),  # type: ignore[arg-type]
    )
    result = await executor.execute(
        ToolExecutionRequest(
            agent_run_id=uuid4(),
            tool_id="work.update_task",
            tool_version="1",
            call_id="call",
            actor=ActorReference(membership_id=uuid4(), organization_id=uuid4()),
            typed_input={},
            idempotency_key="idempotency",
        )
    )
    assert result.status == "REJECTED"
    assert result.safe_error_code == "TOOL_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_tool_registry_accepts_exact_semantic_manifest_version() -> None:
    executor = WorkToolExecutor(
        actor_resolver=Resolver(),
        tool_registry=registry(),
        task_service=object(),  # type: ignore[arg-type]
        project_service=object(),  # type: ignore[arg-type]
        planning_service=object(),  # type: ignore[arg-type]
    )

    with pytest.raises(AssertionError, match="allowlist validation"):
        await executor.execute(
            ToolExecutionRequest(
                agent_run_id=uuid4(),
                tool_id="work.read_my_tasks",
                tool_version="1.0.0",
                call_id="call",
                actor=ActorReference(membership_id=uuid4(), organization_id=uuid4()),
                typed_input={"limit": 10},
                idempotency_key="idempotency",
            )
        )


@pytest.mark.asyncio
async def test_completed_tool_invocation_replays_without_second_service_call() -> None:
    organization_id = uuid4()
    request = ToolExecutionRequest(
        agent_run_id=uuid4(),
        tool_id="work.read_my_tasks",
        tool_version="1.0.0",
        call_id="read:1",
        actor=ActorReference(membership_id=uuid4(), organization_id=organization_id),
        typed_input={"limit": 10},
        idempotency_key="read-once",
    )
    stored = ToolInvocation(
        id=uuid4(),
        organization_id=organization_id,
        agent_run_id=request.agent_run_id,
        tool_id=request.tool_id,
        tool_version=request.tool_version,
        risk_level="READ_ONLY",
        typed_input=request.typed_input,
        typed_output={"resolution": "NOT_FOUND", "evidence": [], "next_task_id": None},
        context_references=(),
        status=InvocationStatus.SUCCEEDED,
        idempotency_key=request.idempotency_key,
        dedupe_key=request.call_id,
        safe_error_code=None,
        completed_at=None,
    )

    class Repo:
        async def get_tool_invocation(self, **_):
            return stored

    class Transaction:
        repository = Repo()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def commit(self):
            return None

    class Backend:
        async def execute(self, _: ToolExecutionRequest):
            raise AssertionError("completed invocation must replay")

    executor = RecordingToolExecutor(
        transaction_factory=lambda _: Transaction(),  # type: ignore[arg-type]
        tool_registry=registry(),
        backend=Backend(),  # type: ignore[arg-type]
    )

    result = await executor.execute(request)

    assert result.status == "SUCCEEDED"
    assert result.typed_output["resolution"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_acceptance_criterion_read_reuses_manual_visibility_service() -> None:
    organization_id, membership_id = uuid4(), uuid4()
    actor = AuthenticatedActor(
        user_id=uuid4(),
        email="employee@example.test",
        display_name="Employee",
        membership_id=membership_id,
        organization_id=organization_id,
        organization_name="Tenant",
        role=MembershipRole.EMPLOYEE,
    )
    criterion = AcceptanceCriterion(
        id=uuid4(),
        organization_id=organization_id,
        task_id=uuid4(),
        text="Result is reviewable",
        position=1,
        version=3,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    class ActorResolver:
        async def resolve(
            self, *, organization_id: UUID, membership_id: UUID
        ) -> AuthenticatedActor | None:
            return actor

    class Planning:
        async def get_acceptance_criterion(
            self, *, actor: AuthenticatedActor, criterion_id: UUID
        ) -> AcceptanceCriterion:
            assert criterion_id == criterion.id
            return criterion

    executor = WorkToolExecutor(
        actor_resolver=ActorResolver(),
        tool_registry=registry(),
        task_service=object(),  # type: ignore[arg-type]
        project_service=object(),  # type: ignore[arg-type]
        planning_service=Planning(),  # type: ignore[arg-type]
    )

    result = await executor.execute(
        ToolExecutionRequest(
            agent_run_id=uuid4(),
            tool_id="work.read_resource",
            tool_version="1.0.0",
            call_id="criterion:1",
            actor=ActorReference(membership_id=membership_id, organization_id=organization_id),
            typed_input={
                "resource_type": "ACCEPTANCE_CRITERION",
                "reference": str(criterion.id),
            },
            idempotency_key="criterion-read",
        )
    )

    assert result.status == "SUCCEEDED"
    assert result.typed_output["resolution"] == "UNIQUE"
    assert result.evidence[0].resource_id == criterion.id


@pytest.mark.asyncio
async def test_project_assessment_evidence_is_scoped_and_revalidated() -> None:
    now = datetime.now(UTC)
    actor = AuthenticatedActor(
        user_id=uuid4(),
        email="manager@example.test",
        display_name="Manager",
        membership_id=uuid4(),
        organization_id=uuid4(),
        organization_name="Tenant",
        role=MembershipRole.MANAGER,
    )
    project = Project(uuid4(), actor.organization_id, "Release", None, 1, now, now)
    source = AssessedOutlineSource(proposal_id=uuid4(), proposal_version=1, approval_id=uuid4())
    outline = ApprovedPlanOutlineV1(
        proposal_id=source.proposal_id,
        proposal_version=1,
        approval_id=source.approval_id,
        review_fingerprint="a" * 64,
        draft_binding=DraftBinding(draft_id=uuid4(), draft_version=1, fingerprint="b" * 64),
        outline=SharedPlanOutline(
            objective="Launch",
            scope_in=(),
            scope_out=(),
            success_criteria=(),
            deliverables=(),
            work_items=(),
            milestones=(),
            dependencies=(),
            review_checkpoints=(),
        ),
        remaining_item_ids=(),
        task_ids_by_plan_item={},
        milestone_ids_by_plan_item={},
    )
    current_actor = actor
    status = "INCOMPLETE"
    reads = 0

    class ActorResolver:
        async def resolve(
            self, *, organization_id: UUID, membership_id: UUID
        ) -> AuthenticatedActor:
            return current_actor

    class Projects:
        async def get_project(self, *, actor: AuthenticatedActor, project_id: UUID) -> Project:
            assert actor.organization_id == project.organization_id and project_id == project.id
            return project

        async def get_approved_plan_outline(
            self, *, actor: AuthenticatedActor, project_id: UUID
        ) -> ApprovedPlanOutlineV1:
            assert actor.organization_id == project.organization_id and project_id == project.id
            return outline

    class Progress:
        async def read_deliverable_progress(
            self, *, actor: AuthenticatedActor, project_id: UUID
        ) -> DeliverableProgress:
            nonlocal reads
            assert actor.role is MembershipRole.MANAGER and project_id == project.id
            reads += 1
            captured_at = now + timedelta(seconds=reads)
            return DeliverableProgress(
                project_id=project_id,
                captured_at=captured_at,
                outline_available=True,
                completion_assessment=CompletionAssessment(
                    project_id=project_id,
                    observed_at=captured_at,
                    outline_source=source,
                    status="INCOMPLETE" if status == "INCOMPLETE" else "UNKNOWN",
                    criteria=(),
                    deliverables=(),
                ),
                forecast=PlanningForecast(
                    status="UNKNOWN",
                    observed_at=captured_at,
                    comparison_basis=None,
                    reason="COMPARISON_BASIS_UNAVAILABLE",
                ),
            )

    executor = WorkToolExecutor(
        actor_resolver=ActorResolver(),
        tool_registry=registry(),
        task_service=object(),  # type: ignore[arg-type]
        project_service=Projects(),  # type: ignore[arg-type]
        planning_service=object(),  # type: ignore[arg-type]
        project_progress=Progress(),
    )
    request = ToolExecutionRequest(
        agent_run_id=uuid4(),
        tool_id="work.read_resource",
        tool_version="1.0.0",
        call_id="project",
        actor=ActorReference(
            membership_id=actor.membership_id, organization_id=actor.organization_id
        ),
        typed_input={"resource_type": "PROJECT", "reference": str(project.id)},
        idempotency_key="project-read",
    )
    result = await executor.execute(request)
    assert "INCOMPLETE" in str(result.typed_output["evidence"])
    assert "COMPARISON_BASIS_UNAVAILABLE" in str(result.typed_output["evidence"])
    assert await executor.verify_reference(actor, result.evidence[0])
    status = "UNKNOWN"
    assert not await executor.verify_reference(actor, result.evidence[0])
    current_actor = replace(actor, role=MembershipRole.EMPLOYEE)
    stored = ToolInvocation(
        id=uuid4(),
        organization_id=actor.organization_id,
        agent_run_id=request.agent_run_id,
        tool_id=request.tool_id,
        tool_version=request.tool_version,
        risk_level="READ_ONLY",
        typed_input=dict(request.typed_input),
        typed_output=dict(result.typed_output),
        context_references=tuple(ref.model_dump(mode="json") for ref in result.evidence),
        status=InvocationStatus.SUCCEEDED,
        idempotency_key=request.idempotency_key,
        dedupe_key=request.call_id,
        safe_error_code=None,
    )

    class Repo:
        async def get_tool_invocation(self, **_):
            return stored

    class Transaction:
        repository = Repo()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def commit(self):
            return None

    recording = RecordingToolExecutor(
        transaction_factory=lambda _: Transaction(),  # type: ignore[arg-type]
        tool_registry=registry(),
        backend=executor,
    )
    employee_result = await recording.execute(request)
    assert "UNVERIFIED" in str(employee_result.typed_output["evidence"])
    assert "COMPARISON_BASIS_UNAVAILABLE" not in str(employee_result.typed_output["evidence"])
    assert not await executor.verify_reference(current_actor, result.evidence[0])
    assert await executor.verify_reference(actor, employee_result.evidence[0])
    assert reads == 3


@pytest.mark.asyncio
async def test_schedule_preview_replay_rechecks_authority() -> None:
    organization_id = uuid4()
    request = ToolExecutionRequest(
        agent_run_id=uuid4(),
        tool_id="automation.preview",
        tool_version="1.0.0",
        call_id="read:1",
        actor=ActorReference(membership_id=uuid4(), organization_id=organization_id),
        typed_input={"limit": 10},
        idempotency_key="read-once",
    )
    stored = ToolInvocation(
        id=uuid4(),
        organization_id=organization_id,
        agent_run_id=request.agent_run_id,
        tool_id=request.tool_id,
        tool_version=request.tool_version,
        risk_level="PROPOSAL_ONLY",
        typed_input=request.typed_input,
        typed_output={"resolution": "NOT_FOUND", "evidence": [], "next_task_id": None},
        context_references=(),
        status=InvocationStatus.SUCCEEDED,
        idempotency_key=request.idempotency_key,
        dedupe_key=request.call_id,
        safe_error_code=None,
        completed_at=None,
    )

    class Repo:
        async def get_tool_invocation(self, **_):
            return stored

    class Transaction:
        repository = Repo()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def commit(self):
            return None

    class Backend:
        async def execute(self, _: ToolExecutionRequest):
            return ToolExecutionResult(
                status="REJECTED", typed_output={}, safe_error_code="ACTOR_INACTIVE"
            )

    executor = RecordingToolExecutor(
        transaction_factory=lambda _: Transaction(),  # type: ignore[arg-type]
        tool_registry=ToolRegistry(
            (load_yaml_resource("work_management_ai.tools.automation", "tool.yaml", ToolManifest),)
        ),
        backend=Backend(),  # type: ignore[arg-type]
    )

    result = await executor.execute(request)

    assert result.status == "REJECTED"
    assert result.safe_error_code == "ACTOR_INACTIVE"


@pytest.mark.asyncio
async def test_task_reference_revalidates_exact_historical_field_set() -> None:
    import json
    from hashlib import sha256
    from unittest.mock import AsyncMock

    from app.modules.work.domain.tasks import Task, TaskNotFoundError, TaskStatus
    from work_management_ai.agents.work_intelligence.contracts import EvidenceItem
    from work_management_ai.agents.work_intelligence.evidence import context_reference

    actor = AuthenticatedActor(
        uuid4(), "test@example.test", "Test", uuid4(), uuid4(), "Tenant", MembershipRole.MANAGER
    )
    subject = ActorReference(
        organization_id=actor.organization_id, membership_id=actor.membership_id
    )
    now = datetime.now(UTC)
    task = Task(
        id=uuid4(),
        organization_id=actor.organization_id,
        project_id=uuid4(),
        milestone_id=None,
        title="Kiểm tra cổng thanh toán",
        description="Check credentials",
        assignee_membership_id=None,
        assignee_display_name=None,
        status=TaskStatus.IN_PROGRESS,
        due_date=now.date(),
        version=3,
        created_at=now,
        updated_at=now,
    )
    tasks = AsyncMock()
    tasks.get_task.return_value = task
    executor = WorkToolExecutor(
        actor_resolver=Resolver(),
        tool_registry=registry(),
        task_service=tasks,
        project_service=AsyncMock(),
        planning_service=AsyncMock(),
    )
    legacy = EvidenceItem(
        evidence_id=f"TASK:{task.id}:{task.version}",
        resource_type="TASK",
        resource_id=task.id,
        resource_version=task.version,
        observed_at=now,
        fields={
            "title": task.title,
            "project_id": str(task.project_id),
            "status": "IN_PROGRESS",
            "due_date": now.date().isoformat(),
        },
    )
    current = legacy.model_copy(
        update={"fields": {**legacy.fields, "description": task.description, "is_assigned": False}}
    )

    def bind(item: EvidenceItem):
        body = json.dumps(item.fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return context_reference(item, subject, fingerprint=sha256(body.encode()).hexdigest())

    old, new = bind(legacy), bind(current)
    assert old.reference_id != new.reference_id
    assert new == bind(current)
    assert await executor.verify_reference(actor, old)
    assert await executor.verify_reference(actor, new)
    assert not await executor.verify_reference(
        actor, old.model_copy(update={"fingerprint": "invalid"})
    )
    tasks.get_task.return_value = replace(task, description="Different")
    assert not await executor.verify_reference(actor, new)
    for changed in (
        replace(task, version=4),
        replace(task, title="Changed"),
        replace(task, project_id=uuid4()),
    ):
        tasks.get_task.return_value = changed
        assert not await executor.verify_reference(actor, old)
    tasks.get_task.side_effect = TaskNotFoundError()
    assert not await executor.verify_reference(actor, old)
    tasks.get_task.assert_called_with(actor=actor, task_id=task.id)
