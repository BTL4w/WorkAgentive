"""Adaptive planning saves sufficient drafts and repairs only actionable failures."""

import json
from dataclasses import replace
from uuid import uuid4

import pytest
from pydantic import BaseModel

from work_management_ai.agents.planning.contracts import ADAPTIVE_PLANNING_MANIFESTS
from work_management_ai.model_gateway.contracts import (
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_graph import (
    AdaptivePlanningRejection,
    AdaptivePlanningState,
    PlanningRepairFeedback,
    run_adaptive_planning,
)
from work_management_ai.workflows.planning.adaptive_patch import (
    DraftPatch,
    RequestedChangeScope,
    allocate_candidate_ids,
)
from work_management_ai.workflows.planning.context import (
    PermittedPlanningContext,
    PlanningContextRequest,
)


def candidate() -> dict[str, object]:
    return {
        "schema_version": "planning-draft-candidate.v1",
        "objective": {
            "value": "Publish a one-page website",
            "status": "USER_STATED",
            "source_refs": ["brief"],
        },
        "deliverables": [
            {
                "id": "site",
                "title": "Company website",
                "requiredness": "REQUIRED",
                "acceptance_criteria": [
                    {"id": "live", "statement": "Website loads", "requiredness": "REQUIRED"}
                ],
            }
        ],
        "work_items": [
            {
                "plan_item_id": "publish",
                "kind": "TASK",
                "parent_id": "site",
                "title": "Publish website",
                "maturity": "DETAILED",
                "acceptance_criteria": [
                    {"id": "url", "statement": "URL is accessible", "requiredness": "REQUIRED"}
                ],
            }
        ],
    }


class Context:
    async def load_permitted_context(
        self, request: PlanningContextRequest
    ) -> PermittedPlanningContext:
        return PermittedPlanningContext(("brief",), (), {"initial_goal_source": "brief"})


class Store:
    def __init__(self, error: str | None = None) -> None:
        self.calls: int = 0
        self.error = error
        self.binding = DraftBinding(draft_id=uuid4(), draft_version=1, fingerprint="f" * 64)
        self.last_repair: tuple[tuple[str, ...], str | None] | None = None

    async def record_repair(
        self,
        codes: tuple[str, ...],
        candidate_digest: str | None,
        *,
        feedback: tuple[PlanningRepairFeedback, ...] = (),
    ) -> None:
        self.last_repair = codes, candidate_digest

    async def save_candidate(self, candidate: PlanningDraftCandidate) -> DraftBinding:
        self.calls += 1
        if self.error is not None:
            raise AdaptivePlanningRejection((self.error,))
        return self.binding

    async def patch_draft(
        self, patch: DraftPatch, requested_scope: RequestedChangeScope
    ) -> DraftBinding:
        raise AssertionError("this fixture only creates drafts")


def state() -> AdaptivePlanningState:
    return AdaptivePlanningState(uuid4(), uuid4(), uuid4(), "MANAGER", "en", "Publish a website")


@pytest.mark.asyncio
async def test_small_plan_stops_when_candidate_is_sufficient() -> None:
    store = Store()
    result = await run_adaptive_planning(
        state(),
        gateway=MockModelGateway(fixtures={"planning.adaptive.en.create": {"draft": candidate()}}),
        context_port=Context(),
        persistence=store,
    )
    assert result.outcome == "DRAFT_AVAILABLE"
    assert result.binding == store.binding and result.model_calls_used == store.calls == 1


@pytest.mark.asyncio
async def test_repeated_rejected_candidate_stops_without_duplicate_write() -> None:
    store = Store(error="DEPENDENCY_CYCLE")
    result = await run_adaptive_planning(
        state(),
        gateway=MockModelGateway(fixtures={"planning.adaptive.en.create": {"draft": candidate()}}),
        context_port=Context(),
        persistence=store,
    )
    assert result.safe_error_code == "PLANNING_NO_PROGRESS"
    assert result.model_calls_used == 2 and store.calls == 1


@pytest.mark.asyncio
async def test_graph_repairs_rejected_draft_without_unnecessary_extra_call() -> None:
    class FirstRejected(Store):
        async def save_candidate(self, candidate: PlanningDraftCandidate) -> DraftBinding:
            self.calls += 1
            if self.calls == 1:
                raise AdaptivePlanningRejection(("SOURCE_NOT_PERMITTED",))
            return self.binding

    first = candidate()
    bad = {
        **first,
        "objective": {"value": "Wrong provenance", "status": "USER_STATED", "source_refs": ["bad"]},
    }
    model = MockModelGateway(
        fixtures={},
        sequence_fixtures={"planning.adaptive.en.create": ({"draft": bad}, {"draft": first})},
    )
    store: Store = FirstRejected()
    result = await run_adaptive_planning(
        state(), gateway=model, context_port=Context(), persistence=store
    )
    assert result.binding == store.binding and result.model_calls_used == store.calls == 2
    model.assert_complete()


@pytest.mark.asyncio
async def test_graph_repair_points_to_invalid_field_without_echoing_candidate_text() -> None:
    class CaptureGateway(MockModelGateway):
        repair_payload: dict[str, object]

        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            assert request.model_policy == "structured_proposal_only"
            self.repair_payload = json.loads(request.messages[-1].content)
            return await super().generate_structured(request)

    valid = candidate()
    invalid = {**valid, "horizon_days": "private invalid value"}
    gateway = CaptureGateway(
        fixtures={},
        sequence_fixtures={
            "planning.adaptive.en.create": (
                {"draft": invalid},
                {"draft": valid},
            )
        },
    )
    store = Store()
    result = await run_adaptive_planning(
        state(), gateway=gateway, context_port=Context(), persistence=store
    )

    assert result.binding == store.binding and store.calls == 1
    assert gateway.repair_payload["repair_codes"] == ["INVALID_SHAPE"]
    assert "draft.horizon_days" in json.dumps(gateway.repair_payload["repair_feedback"])
    assert "private invalid value" not in json.dumps(gateway.repair_payload)


@pytest.mark.asyncio
async def test_restarted_graph_recognizes_a_candidate_rejected_before_crash() -> None:
    store = Store(error="DEPENDENCY_CYCLE")
    model = MockModelGateway(fixtures={"planning.adaptive.en.create": {"draft": candidate()}})
    first = await run_adaptive_planning(
        replace(state(), max_model_calls=1),
        gateway=model,
        context_port=Context(),
        persistence=store,
    )
    assert store.last_repair is not None
    codes, digest = store.last_repair
    assert digest is not None
    result = await run_adaptive_planning(
        replace(
            state(),
            model_calls_used=first.model_calls_used,
            repair_codes=codes,
            rejected_candidate_digests=(digest,),
        ),
        gateway=model,
        context_port=Context(),
        persistence=store,
    )
    assert result.safe_error_code == "PLANNING_NO_PROGRESS"
    assert store.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["create", "revise", "unbound", "ablated"])
async def test_adaptive_skills_activate_for_matching_goals_and_skip_unneeded_skill(
    mode: str,
) -> None:
    class RecordingGateway(MockModelGateway):
        prompts: list[str]

        def __init__(self, fixtures: dict[str, object]) -> None:
            super().__init__(fixtures=fixtures)
            self.prompts = []

        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            assert request.max_output_tokens is None
            assert request.limits is None
            self.prompts.append("\n".join(message.content for message in request.messages))
            return await super().generate_structured(request)

    class PatchStore(Store):
        async def patch_draft(
            self, patch: DraftPatch, requested_scope: RequestedChangeScope
        ) -> DraftBinding:
            self.calls += 1
            return patch.binding

    store = PatchStore()
    request = replace(
        state(),
        skill_refs=()
        if mode == "ablated"
        else ("construct_project_plan@1", "maintain_project_plan@1", "evaluate_plan@1"),
    )
    reply: dict[str, object] = {"draft": candidate()}
    if mode in {"revise", "unbound"}:
        draft, ids = allocate_candidate_ids(PlanningDraftCandidate.model_validate(candidate()))
        target = ids["publish"]
        scope = RequestedChangeScope(
            target_ids=(target,),
            operations=("update_item",),
            evidence_refs=("brief",),
            field_masks={target: frozenset({"title"})},
        )
        request = replace(
            request,
            current_draft=draft,
            current_binding=store.binding,
            authorized_scope=scope if mode == "revise" else None,
        )
        reply = {
            "patch": {
                "binding": store.binding,
                "operations": [
                    {"op": "update_item", "target_id": target, "title": "Publish approved page"},
                ],
            },
            "requested_scope": scope,
        }
    gateway = RecordingGateway(
        {
            f"planning.adaptive.en.{'revise' if mode == 'revise' else 'create'}": reply,
        }
    )
    result = await run_adaptive_planning(
        request, gateway=gateway, context_port=Context(), persistence=store
    )
    if mode == "unbound":
        assert result.outcome == "NEEDS_INPUT"
        assert not gateway.prompts and store.calls == 0
        return
    assert result.outcome == "DRAFT_AVAILABLE"
    assert len(gateway.prompts) == store.calls == 1
    prompt = gateway.prompts[0]
    assert ("# Construct a project plan" in prompt) == (mode == "create")
    assert ("# Maintain a project plan" in prompt) == (mode == "revise")
    assert "# Evaluate a plan" not in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("skills", [(), ("construct_project_plan@1",)])
async def test_new_plan_prompt_guides_verifiable_criteria_for_stated_outcomes_and_deadlines(
    skills: tuple[str, ...],
) -> None:
    class PromptCaptureGateway(MockModelGateway):
        system_prompt: str = ""

        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            self.system_prompt = request.messages[0].content
            return await super().generate_structured(request)

    gateway = PromptCaptureGateway(fixtures={"planning.adaptive.en.create": {"draft": candidate()}})
    result = await run_adaptive_planning(
        replace(state(), skill_refs=skills),
        gateway=gateway,
        context_port=Context(),
        persistence=Store(),
    )

    assert result.outcome == "DRAFT_AVAILABLE"
    assert "success_criteria" in gateway.system_prompt
    assert "14 days" not in gateway.system_prompt
    assert "small-brief" not in gateway.system_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("agent_version", "construct_ref", "uses_revised_guidance"),
    [("2.1.0", "construct_project_plan@1", False), ("2.2.0", "construct_project_plan@2", True)],
)
async def test_construct_guidance_is_selected_by_saved_agent_version(
    agent_version: str, construct_ref: str, uses_revised_guidance: bool
) -> None:
    class RecordingGateway(MockModelGateway):
        system_prompt: str = ""

        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            self.system_prompt = request.messages[0].content
            return await super().generate_structured(request)

    manifest = load_yaml_resource(
        "work_management_ai.agents.planning",
        ADAPTIVE_PLANNING_MANIFESTS[agent_version],
        GoalDirectedAgentManifest,
    )
    assert manifest.agent.version == agent_version
    assert construct_ref in manifest.allowed_skills
    gateway = RecordingGateway(fixtures={"planning.adaptive.en.create": {"draft": candidate()}})
    result = await run_adaptive_planning(
        replace(state(), skill_refs=manifest.allowed_skills),
        gateway=gateway,
        context_port=Context(),
        persistence=Store(),
    )

    assert result.outcome == "DRAFT_AVAILABLE"
    assert "# Construct a project plan" in gateway.system_prompt
    assert (
        "including any stated delivery deadline rather than leaving it only in the objective"
        in gateway.system_prompt
    ) is uses_revised_guidance
