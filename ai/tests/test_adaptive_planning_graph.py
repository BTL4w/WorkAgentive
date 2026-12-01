"""Adaptive planning saves sufficient drafts and repairs only actionable failures."""

from uuid import uuid4

import pytest

from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_graph import (
    AdaptivePlanningRejection,
    AdaptivePlanningState,
    run_adaptive_planning,
)
from work_management_ai.workflows.planning.adaptive_patch import DraftPatch, RequestedChangeScope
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

    async def record_repair(self, codes: tuple[str, ...], candidate_digest: str | None) -> None:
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
async def test_restarted_graph_recognizes_a_candidate_rejected_before_crash() -> None:
    from dataclasses import replace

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
