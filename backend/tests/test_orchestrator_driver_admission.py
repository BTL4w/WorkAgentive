"""The server admits a pinned candidate only within pilot configuration."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.assistant.api.schemas import PostAssistantMessageRequest
from app.modules.assistant.domain.session import SessionError
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole


def test_admission_keeps_routes_and_is_scoped_to_pilot_membership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        build_candidate_artifacts,
    )

    pilot = uuid4()
    monkeypatch.delenv("APP_ORCHESTRATOR_DRIVER", raising=False)
    monkeypatch.delenv("APP_ORCHESTRATOR_TOOL_LOOP_ORGANIZATIONS", raising=False)
    defaults = Settings()
    settings = Settings(
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(pilot,),
        ai_provider="mock",
        ai_model="main-model",
        ai_smaller_llm_model="auxiliary-model",
    )
    actor = AuthenticatedActor(
        user_id=uuid4(),
        email="actor@example.test",
        display_name="Minh",
        membership_id=uuid4(),
        organization_id=pilot,
        organization_name="Pilot",
        role=MembershipRole.MANAGER,
    )
    assert defaults.orchestrator_driver == "legacy"
    assert defaults.orchestrator_tool_loop_organizations == ()
    artifacts = build_candidate_artifacts()
    admission = DriverAdmission(settings, artifacts)
    pin = admission.select(actor, verified_action=False, continuation_source=None)
    assert pin is not None
    assert pin.driver == "tool_loop"
    assert pin.agent_version == "2.0.0"
    assert {tool.reference for tool in pin.tool_versions} == {
        "get_agent_capabilities@1",
        "delegate_agent@2",
        "explore_projects@1",
        "read_project_context@1",
        "read_actor_context@1",
    }
    assert pin.skill_versions == ()
    assert pin.tool_versions[0].fingerprint
    retrieve = next(item for item in pin.specialist_versions if item.reference == "retrieve")
    assert retrieve.version == "1.3.0"
    risk = next(item for item in pin.specialist_versions if item.reference == "risk")
    assert risk.version == "1.2.0"
    assert pin.model_ref == "main-model"
    assert settings.ai_smaller_llm_model == "auxiliary-model"
    assert admission.select(actor, verified_action=True, continuation_source=None) is None
    assert admission.select(actor, verified_action=False, continuation_source="legacy") is None
    foreign = AuthenticatedActor(
        user_id=actor.user_id,
        email=actor.email,
        display_name=actor.display_name,
        membership_id=uuid4(),
        organization_id=uuid4(),
        organization_name="Other",
        role=MembershipRole.MANAGER,
    )
    assert admission.select(foreign, verified_action=False, continuation_source=None) is None
    rollback = DriverAdmission(
        settings.model_copy(update={"orchestrator_driver": "legacy"}), artifacts
    )
    assert rollback.select(actor, verified_action=False, continuation_source=None) is None
    assert rollback.resolve_saved(pin) == pin
    planning_settings = settings.model_copy(
        update={
            "adaptive_planning_enabled": True,
            "adaptive_planning_skills_enabled": True,
            "retrieval_enabled": True,
            "retrieval_core_exit_verified": True,
        }
    )
    without_web = DriverAdmission(
        planning_settings.model_copy(update={"retrieval_provider": "disabled"}), artifacts
    ).select(actor, verified_action=False, continuation_source=None)
    with_web = DriverAdmission(
        planning_settings.model_copy(update={"retrieval_provider": "mock"}), artifacts
    ).select(actor, verified_action=False, continuation_source=None)
    assert without_web is not None and with_web is not None
    assert (
        next(
            item.version for item in without_web.specialist_versions if item.reference == "planning"
        )
        == "2.2.0"
    )
    assert (
        next(item.version for item in with_web.specialist_versions if item.reference == "planning")
        == "2.5.0"
    )
    assert rollback.resolve_saved(without_web) == without_web
    assert rollback.resolve_saved(with_web) == with_web
    old_retrieve = retrieve.model_copy(
        update={
            "version": "1.1.0",
            "fingerprint": "cfa859c94d2a6a03d3949ebbc93feddd2075c432718f041b5c9896342456d0dd",
        }
    )
    old_pin = pin.model_copy(
        update={
            "specialist_versions": tuple(
                old_retrieve if item is retrieve else item for item in pin.specialist_versions
            )
        }
    )
    assert rollback.resolve_saved(old_pin) == old_pin
    from work_management_ai.runtime.manifests import (
        canonical_manifest_fingerprint,
        load_agent_manifest_resource,
    )

    previous_risk = load_agent_manifest_resource("work_management_ai.agents.risk", "agent.v2.yaml")
    old_risk = risk.model_copy(
        update={
            "version": "1.1.0",
            "fingerprint": canonical_manifest_fingerprint(previous_risk),
        }
    )
    old_pin_with_risk = old_pin.model_copy(
        update={
            "specialist_versions": tuple(
                old_risk if item.reference == "risk" else item
                for item in old_pin.specialist_versions
            )
        }
    )
    assert rollback.resolve_saved(old_pin_with_risk) == old_pin_with_risk
    previous_research = {
        "retrieve": load_agent_manifest_resource(
            "work_management_ai.agents.retrieve", "agent.v2.yaml"
        ),
        "planning": load_agent_manifest_resource(
            "work_management_ai.agents.planning", "agent.adaptive-skills.v4.yaml"
        ),
    }
    previous_research_pin = with_web.model_copy(
        update={
            "specialist_versions": tuple(
                item.model_copy(
                    update={
                        "version": previous_research[item.reference].agent.version,
                        "fingerprint": canonical_manifest_fingerprint(
                            previous_research[item.reference]
                        ),
                    }
                )
                if item.reference in previous_research
                else item
                for item in with_web.specialist_versions
            )
        }
    )
    assert rollback.resolve_saved(previous_research_pin) == previous_research_pin
    assert previous_research["retrieve"].runtime.timeout_seconds == 40
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        rollback.resolve_saved(
            old_pin.model_copy(
                update={
                    "specialist_versions": tuple(
                        item.model_copy(update={"fingerprint": "a" * 64})
                        if item.reference == "retrieve"
                        else item
                        for item in old_pin.specialist_versions
                    )
                }
            )
        )
    previous_prompt = pin.model_copy(update={"prompt_version": "orchestrator-tool-loop.v11"})
    assert rollback.resolve_saved(previous_prompt) == previous_prompt
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        rollback.resolve_saved(pin.model_copy(update={"prompt_version": "unknown-prompt"}))
    for pin_name, pins in (
        ("tool_versions", pin.tool_versions),
        ("specialist_versions", pin.specialist_versions),
    ):
        with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
            rollback.resolve_saved(pin.model_copy(update={pin_name: pins[1:]}))
        changed = pins[0].model_copy(update={"fingerprint": "changed-with-the-same-version"})
        with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
            rollback.resolve_saved(pin.model_copy(update={pin_name: (changed, *pins[1:])}))
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        unexpected_skill = pin.model_copy(update={"skill_bundle_fingerprints": pin.tool_versions})
        rollback.resolve_saved(unexpected_skill)


@pytest.mark.parametrize("field", ["driver_pin", "orchestrator_driver", "organization_id"])
def test_message_contract_rejects_client_driver_and_tenant_selection(field: str) -> None:
    with pytest.raises(ValidationError) as invalid:
        PostAssistantMessageRequest.model_validate(
            {"message": "Hello", "locale": "en", field: str(uuid4())}
        )
    assert invalid.value.errors()[0]["loc"] == (field,)
    assert invalid.value.errors()[0]["type"] == "extra_forbidden"


def test_investigation_prompt_is_opt_in_and_survives_rollback() -> None:
    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        build_candidate_artifacts,
    )

    actor = AuthenticatedActor(
        user_id=uuid4(),
        email="manager@example.test",
        display_name="Manager",
        membership_id=uuid4(),
        organization_id=uuid4(),
        organization_name="Demo",
        role=MembershipRole.MANAGER,
    )
    settings = Settings(
        orchestrator_driver="tool_loop",
        ai_provider="mock",
        orchestrator_tool_loop_organizations=(actor.organization_id,),
    )
    artifacts = build_candidate_artifacts()
    default = DriverAdmission(settings, artifacts)
    pilot = DriverAdmission(
        settings.model_copy(
            update={"orchestrator_investigation_organizations": (actor.organization_id,)}
        ),
        artifacts,
    )
    normal = default.select(actor, verified_action=False, continuation_source=None)
    trial = pilot.select(actor, verified_action=False, continuation_source=None)
    assert normal and trial
    assert normal.prompt_version == "orchestrator-tool-loop.v13"
    old_trial = normal.model_copy(update={"prompt_version": "orchestrator-tool-loop.v16"})
    assert default.resolve_saved(old_trial) == old_trial
    assert trial == old_trial.model_copy(update={"specialist_versions": trial.specialist_versions})
    assert [
        (p.reference, p.version)
        for p in trial.specialist_versions
        if p not in normal.specialist_versions
    ] == [("work_intelligence", "1.3.0")]
    assert default.select(actor, verified_action=False, continuation_source=trial) == trial
    earlier = old_trial.model_copy(update={"prompt_version": "orchestrator-tool-loop.v14"})
    assert default.resolve_saved(earlier) == earlier
    previous = old_trial.model_copy(update={"prompt_version": "orchestrator-tool-loop.v15"})
    assert default.resolve_saved(previous) == previous
    assert pilot.select(actor, verified_action=False, continuation_source=normal) == normal
