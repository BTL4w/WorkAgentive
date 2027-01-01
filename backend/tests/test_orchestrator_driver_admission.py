"""The server admits a pinned candidate only within pilot configuration."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.assistant.adapters.skill_release import (
    WORK_AUTO_RELEASE,
    WORK_FORCED_RELEASE,
    resolve_release,
)
from app.modules.assistant.adapters.tool_loop_runtime import (
    DriverAdmission,
    build_candidate_artifacts,
)
from app.modules.assistant.api.schemas import PostAssistantMessageRequest
from app.modules.assistant.application.driver_admission import PinnedDriver
from app.modules.assistant.application.skill_policy import SkillPolicySnapshot
from app.modules.assistant.domain.session import SessionError
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
from app.worker import build_worker_registry
from work_management_ai.runtime.agent_registry import AgentRegistryError
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.skill_registry import SkillRegistryError


def test_admission_keeps_routes_and_is_scoped_to_pilot_membership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        == "2.7.1"
    )
    assert (
        next(item.version for item in with_web.specialist_versions if item.reference == "planning")
        == "2.7.0"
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


@pytest.mark.parametrize(
    "field",
    [
        "driver_pin",
        "orchestrator_driver",
        "organization_id",
        "tenant_id",
        "arm",
        "version",
        "mode",
        "agent_version",
        "contract_version",
        "prompt_version",
        "skill_release",
        "release_id",
    ],
)
def test_message_contract_rejects_client_driver_and_tenant_selection(field: str) -> None:
    with pytest.raises(ValidationError) as invalid:
        PostAssistantMessageRequest.model_validate(
            {"message": "Hello", "locale": "en", field: str(uuid4())}
        )
    assert invalid.value.errors()[0]["loc"] == (field,)
    assert invalid.value.errors()[0]["type"] == "extra_forbidden"


@pytest.fixture
def actor() -> AuthenticatedActor:
    return AuthenticatedActor(
        user_id=uuid4(),
        email="manager@example.test",
        display_name="Manager",
        membership_id=uuid4(),
        organization_id=uuid4(),
        organization_name="Demo",
        role=MembershipRole.MANAGER,
    )


def test_investigation_prompt_is_opt_in_and_survives_rollback(actor: AuthenticatedActor) -> None:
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
    ] == [("work_intelligence", "1.5.0")]
    assert default.select(actor, verified_action=False, continuation_source=trial) == trial
    earlier = old_trial.model_copy(update={"prompt_version": "orchestrator-tool-loop.v14"})
    assert default.resolve_saved(earlier) == earlier
    previous = old_trial.model_copy(update={"prompt_version": "orchestrator-tool-loop.v15"})
    assert default.resolve_saved(previous) == previous
    assert pilot.select(actor, verified_action=False, continuation_source=normal) == normal


@pytest.fixture
def demo_settings(actor: AuthenticatedActor) -> Settings:
    return Settings(
        environment="test",
        ai_provider="mock",
        ai_model="test-model",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(actor.organization_id,),
        orchestrator_investigation_organizations=(actor.organization_id,),
        adaptive_planning_enabled=False,
    )


@pytest.fixture
def admission(demo_settings: Settings) -> DriverAdmission:
    return DriverAdmission(demo_settings, build_candidate_artifacts())


@pytest.fixture
def old_pin_json(demo_settings: Settings, actor: AuthenticatedActor) -> dict[str, Any]:
    admission = DriverAdmission(
        demo_settings,
        build_candidate_artifacts(pre_evidence_sets=True),
        demo_release_id=WORK_AUTO_RELEASE,
    )
    old = admission.select(actor, verified_action=False, continuation_source=None)
    assert old and old.contract_version == "2.0"
    # Byte-for-byte v16 / Work 1.3 pin from before the Specialist release contract.
    assert sha256(old.model_dump_json().encode()).hexdigest() == (
        "ef7a62610256e4e8c4804640f5def67d622a705176e58da707fae76923dc2970"
    )
    assert "skill_release" not in old.model_dump(mode="json")
    return old.model_dump(mode="json")


def _policy(actor: AuthenticatedActor, release_id: str) -> SkillPolicySnapshot:
    return SkillPolicySnapshot(
        revision=1,
        release_id=release_id,
        admit_new=True,
        blocked_refs=frozenset(),
        blocked_digests=frozenset(),
        covered_refs=frozenset({"investigate_project_risk@1"}),
        organization_id=actor.organization_id,
        membership_id=actor.membership_id,
    )


def test_admission_requires_complete_current_tenant_policy(
    demo_settings: Settings, actor: AuthenticatedActor
) -> None:
    demo = DriverAdmission(
        demo_settings, build_candidate_artifacts(), demo_release_id=WORK_AUTO_RELEASE
    )
    policy = _policy(actor, WORK_AUTO_RELEASE)
    for unavailable in (
        None,
        replace(policy, organization_id=uuid4()),
        replace(policy, membership_id=uuid4()),
        replace(policy, covered_refs=frozenset()),
        replace(policy, admit_new=False),
        replace(policy, release_id=WORK_FORCED_RELEASE),
        replace(policy, blocked_refs=policy.covered_refs),
        replace(
            policy,
            blocked_digests=frozenset(
                {resolve_release(WORK_AUTO_RELEASE).bindings[0].pins[0].manifest_sha256}
            ),
        ),
    ):
        pin = demo.select(
            actor, verified_action=False, continuation_source=None, policy=unavailable
        )
        assert pin and pin.contract_version == "2.0" and pin.prompt_version.endswith(".v16")
    for environment in ("local", "production"):
        with pytest.raises(ValidationError, match="SKILL_DEMO_REQUIRES_TEST"):
            Settings.model_validate(
                {
                    "environment": environment,
                    "session_secure_cookie": True,
                    "orchestrator_skill_demo_release": WORK_FORCED_RELEASE,
                }
            )


@pytest.fixture
def work_release_pin(demo_settings: Settings, actor: AuthenticatedActor) -> PinnedDriver:
    demo = DriverAdmission(
        demo_settings, build_candidate_artifacts(), demo_release_id=WORK_FORCED_RELEASE
    )
    pin = demo.select(
        actor,
        verified_action=False,
        continuation_source=None,
        policy=_policy(actor, WORK_FORCED_RELEASE),
    )
    assert pin is not None
    return pin


def test_pin_roundtrip(
    admission: DriverAdmission,
    old_pin_json: dict[str, Any],
    work_release_pin: PinnedDriver,
    actor: AuthenticatedActor,
) -> None:
    old = PinnedDriver.model_validate(old_pin_json)
    assert admission.resolve_saved(old) == old
    assert old.model_dump(mode="json") == old_pin_json
    pin = PinnedDriver.model_validate(work_release_pin.model_dump(mode="json"))
    assert pin == PinnedDriver.model_validate_json(pin.model_dump_json()) == work_release_pin
    assert admission.resolve_saved(pin) == pin
    with pytest.raises(SessionError, match="SKILL_POLICY_UNAVAILABLE"):
        admission.select(actor, verified_action=False, continuation_source=pin)
    paused = replace(_policy(actor, WORK_FORCED_RELEASE), admit_new=False)
    assert (
        admission.select(actor, verified_action=False, continuation_source=pin, policy=paused)
        == pin
    )
    assert pin.contract_version == "2.1"
    assert pin.prompt_version == old.prompt_version == "orchestrator-tool-loop.v16"
    assert pin.skill_versions == old.skill_versions == ()
    assert pin.skill_bundle_fingerprints == old.skill_bundle_fingerprints == ()
    assert [
        (p.reference, p.version)
        for p in pin.specialist_versions
        if p not in old.specialist_versions
    ] == [("work_intelligence", "1.4.0")]
    assert pin.skill_release and pin.skill_release.mode == "forced"
    (binding,) = pin.skill_release.bindings
    assert binding.agent_id is AgentId.WORK_INTELLIGENCE
    assert binding.agent_version == "1.4.0" and binding.operation == "work.answer_question"
    (skill,) = binding.pins
    assert (skill.ref, skill.version) == ("investigate_project_risk@1", "1.0.1")
    assert "SKILL.md" not in pin.model_dump_json()


def test_only_demo_in_v16_scope_can_request_a_release(
    demo_settings: Settings, actor: AuthenticatedActor, work_release_pin: PinnedDriver
) -> None:
    artifacts = build_candidate_artifacts()
    auto = DriverAdmission(demo_settings, artifacts, demo_release_id=WORK_AUTO_RELEASE)
    pin = auto.select(
        actor,
        verified_action=False,
        continuation_source=None,
        policy=_policy(actor, WORK_AUTO_RELEASE),
    )
    assert pin and pin.skill_release and work_release_pin.skill_release
    assert pin.skill_release.mode == "auto"
    assert pin.skill_release.release_id != work_release_pin.skill_release.release_id
    assert pin.skill_release.bindings == work_release_pin.skill_release.bindings
    assert auto.resolve_saved(work_release_pin) == work_release_pin
    assert auto.resolve_saved(pin) == pin
    assert auto.select(actor, verified_action=True, continuation_source=None) is None
    disabled = demo_settings.model_copy(update={"orchestrator_investigation_organizations": ()})
    default = DriverAdmission(disabled, artifacts, demo_release_id=WORK_AUTO_RELEASE)
    normal = default.select(actor, verified_action=False, continuation_source=None)
    assert normal and normal.skill_release is None and normal.prompt_version.endswith(".v13")
    assert default.resolve_saved(pin) == pin
    production = DriverAdmission(
        demo_settings.model_copy(update={"environment": "production"}),
        artifacts,
        demo_release_id=WORK_FORCED_RELEASE,
    )
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        production.select(actor, verified_action=False, continuation_source=None)
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        production.resolve_saved(work_release_pin)


def test_revocation_precedes_bundle_read(
    actor: AuthenticatedActor,
    demo_settings: Settings,
    work_release_pin: PinnedDriver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.assistant.adapters import tool_loop_runtime

    demo = DriverAdmission(
        demo_settings, build_candidate_artifacts(), demo_release_id=WORK_FORCED_RELEASE
    )
    snapshot = _policy(actor, WORK_FORCED_RELEASE)
    blocked = replace(snapshot, blocked_refs=snapshot.covered_refs)

    def unexpected_read(release_id: str) -> None:
        pytest.fail(f"Read revoked release {release_id}")

    monkeypatch.setattr(tool_loop_runtime, "resolve_release", unexpected_read)
    pin = demo.select(actor, verified_action=False, continuation_source=None, policy=blocked)
    assert pin and pin.contract_version == "2.0"
    with pytest.raises(SessionError, match="SKILL_REVOKED"):
        demo.select(
            actor, verified_action=False, continuation_source=work_release_pin, policy=blocked
        )


def test_release_contract_rejects_inconsistent_versions(
    admission: DriverAdmission, old_pin_json: dict[str, Any], work_release_pin: PinnedDriver
) -> None:
    raw = work_release_pin.model_dump(mode="json")
    for invalid in (
        {**old_pin_json, "skill_release": raw["skill_release"]},
        {**old_pin_json, "skill_release": None},
        {**old_pin_json, "contract_version": "2.1"},
        {**raw, "skill_release": None},
        {**raw, "contract_version": "3.0"},
    ):
        with pytest.raises(ValidationError):
            PinnedDriver.model_validate(invalid)
        with pytest.raises(SessionError, match=r"^DRIVER_PIN_MISMATCH$"):
            PinnedDriver.from_saved(invalid)
    # Neither a valid old Work pin nor a valid 1.4 pin can be used with the other contract.
    for driver, other in ((old_pin_json, raw), (raw, old_pin_json)):
        mixed = {**driver, "specialist_versions": other["specialist_versions"]}
        with pytest.raises(SessionError, match=r"^DRIVER_PIN_MISMATCH$"):
            admission.resolve_saved(PinnedDriver.from_saved(mixed))


@pytest.mark.parametrize(
    ("target", "key", "value"),
    [
        ("driver", "prompt_version", "orchestrator-tool-loop.v13"),
        ("agent", "version", "1.3.0"),
        ("agent", "version", "1.1.0"),
        ("agent", "fingerprint", "0" * 64),
        ("release", "release_id", "unknown"),
        ("release", "mode", "auto"),
        ("binding", "agent_id", "planning"),
        ("binding", "agent_version", "1.3.0"),
        ("binding", "operation", "planning.create_project_plan"),
        ("binding", "catalog_sha256", "0" * 64),
        ("skill", "ref", "construct_project_plan@1"),
        ("skill", "ref", "investigate_project_risk@2"),
        ("skill", "version", "1.0.0"),
        ("skill", "manifest_sha256", "0" * 64),
        ("skill", "bundle_sha256", "0" * 64),
    ],
)
def test_restore_rejects_changed_release(
    admission: DriverAdmission, work_release_pin: PinnedDriver, target: str, key: str, value: str
) -> None:
    raw = work_release_pin.model_dump(mode="json")
    release = raw["skill_release"]
    binding = release["bindings"][0]
    agent = next(p for p in raw["specialist_versions"] if p["reference"] == "work_intelligence")
    fields = {
        "driver": raw,
        "agent": agent,
        "release": release,
        "binding": binding,
        "skill": binding["pins"][0],
    }
    fields[target][key] = value
    with pytest.raises(SessionError, match=r"^DRIVER_PIN_MISMATCH$"):
        admission.resolve_saved(PinnedDriver.from_saved(raw))


def test_worker_retains_old_versions_and_keeps_work_skills_out_of_orchestrator(
    demo_settings: Settings, work_release_pin: PinnedDriver
) -> None:
    activation = RetrievalActivationPolicy(lambda: demo_settings).context()
    old, _ = build_worker_registry(activation)
    with pytest.raises(AgentRegistryError):
        old.resolve(AgentId.WORK_INTELLIGENCE, "1.4.0")
    worker, _ = build_worker_registry(activation, work_skill_candidate=True)
    for version in ("1.1.0", "1.2.0", "1.3.0", "1.3.1"):
        assert worker.resolve(AgentId.WORK_INTELLIGENCE, version) == old.resolve(
            AgentId.WORK_INTELLIGENCE, version
        )
    work = worker.resolve(AgentId.WORK_INTELLIGENCE, "1.4.0")
    assert work.fingerprint == next(
        p.fingerprint
        for p in work_release_pin.specialist_versions
        if p.reference == "work_intelligence"
    )
    with pytest.raises(SkillRegistryError):
        build_candidate_artifacts().skills.resolve("investigate_project_risk@1")


@pytest.mark.parametrize("missing", [True, False], ids=["missing", "same-version-replacement"])
def test_damaged_package_is_isolated_and_saved_release_fails_closed(
    missing: bool,
    monkeypatch: pytest.MonkeyPatch,
    demo_settings: Settings,
    admission: DriverAdmission,
    old_pin_json: dict[str, Any],
    work_release_pin: PinnedDriver,
) -> None:
    from work_management_ai.runtime import skill_registry
    from work_management_ai.runtime.manifests import AnySkillManifest

    original = skill_registry.load_skill_manifest_resource

    def damaged(package: str, resource: str) -> AnySkillManifest:
        if package != "work_management_ai.skills.investigate_project_risk":
            return original(package, resource)
        if missing:
            raise FileNotFoundError(resource)
        return original(package, resource).model_copy(update={"owner": "unapproved"})

    monkeypatch.setattr(skill_registry, "load_skill_manifest_resource", damaged)
    with pytest.raises(SessionError, match=r"^DRIVER_PIN_MISMATCH$"):
        resolve_release(WORK_AUTO_RELEASE)
    with pytest.raises(SessionError, match=r"^DRIVER_PIN_MISMATCH$"):
        admission.resolve_saved(work_release_pin)
    old = PinnedDriver.from_saved(old_pin_json)
    assert admission.resolve_saved(old) == old
    registry, _ = build_worker_registry(
        RetrievalActivationPolicy(lambda: demo_settings).context(), work_skill_candidate=True
    )
    assert registry.resolve(AgentId.WORK_INTELLIGENCE, "1.3.0")
    with pytest.raises(AgentRegistryError):
        registry.resolve(AgentId.WORK_INTELLIGENCE, "1.4.0")


def test_live_work_skill_requires_current_policy_and_preserves_legacy_pins(
    demo_settings: Settings, actor: AuthenticatedActor
) -> None:
    from app.modules.assistant.adapters.skill_release import WORK_LIVE_PIN, WORK_LIVE_RELEASE

    admission = DriverAdmission(demo_settings, build_candidate_artifacts())
    policy = _policy(actor, WORK_LIVE_RELEASE)
    live = admission.select(actor, verified_action=False, continuation_source=None, policy=policy)
    assert live and live.skill_release and WORK_LIVE_PIN in live.specialist_versions
    assert admission.resolve_saved(live) == live
    blocked = admission.select(
        actor,
        verified_action=False,
        continuation_source=None,
        policy=replace(policy, blocked_refs=policy.covered_refs),
    )
    assert (
        blocked and blocked.skill_release is None and WORK_LIVE_PIN in blocked.specialist_versions
    )


@pytest.mark.parametrize("value", ["", "  ", "''", "{}"])
def test_empty_context_windows(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("APP_AI_MODEL_CONTEXT_WINDOWS", value)
    assert Settings().ai_model_context_windows == {}


@pytest.mark.asyncio
async def test_counter_requires_verified_route_and_isolated_state(
    demo_settings: Settings,
    actor: AuthenticatedActor,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    from app.modules.assistant.adapters import tool_loop_runtime as runtime
    from work_management_ai.model_gateway import deepseek_counter
    from work_management_ai.model_gateway.deepseek_counter import ENDPOINT, MODEL

    route = f"openrouter:{MODEL}"
    settings = demo_settings.model_copy(
        update=dict(
            ai_provider="openrouter",
            ai_model=MODEL,
            openrouter_api_key=SecretStr("offline"),
            openrouter_endpoint=ENDPOINT,
            openrouter_reasoning_by_policy={"native_tool_calling": "low"},
            ai_model_context_windows={route: 1_048_576},
            ai_deepseek_assets=tmp_path,
        )
    )
    artifacts = build_candidate_artifacts()
    owner = DriverAdmission(settings, artifacts)
    pin = owner.select(actor, verified_action=False, continuation_source=None)
    assert pin is not None
    gateway = runtime.build_native_gateway(settings)
    assert await owner.request_budget(pin, gateway) is None
    (tmp_path / "chat_template.jinja").write_text("invalid")
    assert await owner.request_budget(pin, gateway) is None

    def fake_counter(directory: Path) -> object:
        assert directory == tmp_path
        return object()

    monkeypatch.setattr(deepseek_counter, "DeepSeekCounter", fake_counter)
    variants: tuple[dict[str, object], ...] = (
        {"ai_model_context_windows": {}},
        {"ai_model_context_windows": {MODEL: 1_048_576}},
        {"ai_model_context_windows": {route: 1_048_575}},
        {"ai_model": "other"},
        {"ai_provider": "mock"},
        {"openrouter_endpoint": ""},
        {"openrouter_reasoning_by_policy": {}},
    )
    for changes in variants:
        other = settings.model_copy(update=changes)
        admission = DriverAdmission(other, artifacts)
        assert await admission.request_budget(pin, runtime.build_native_gateway(other)) is None
    for update in ({"model_ref": route}, {"model_provider": "openai"}, {"prompt_version": "v1"}):
        assert await owner.request_budget(pin.model_copy(update=update), gateway) is None
    first = await owner.request_budget(pin, gateway)
    second = await owner.request_budget(pin, gateway)
    assert first and second
    first.observe(1000, None)
    assert first.disabled_reason == "USAGE_UNAVAILABLE"
    assert second.enabled_for(MODEL)
    assert (second.reserved_output, second.margin) == (8192, 512)


@pytest.mark.parametrize("concise", [False, True])
@pytest.mark.parametrize("goal", [False, True])
def test_adaptive_work_only_on_explicit_policy(
    demo_settings: Settings, actor: AuthenticatedActor, goal: bool, concise: bool
) -> None:
    from app.modules.assistant.adapters.skill_release import (
        WORK_ADAPTIVE_PIN,
        WORK_ADAPTIVE_RELEASE,
        WORK_GOAL_PIN,
        WORK_GOAL_RELEASE,
        WORK_LIVE_PIN,
    )

    demo_settings = demo_settings.model_copy(
        update={
            "orchestrator_grounded_organizations": (actor.organization_id,),
            "orchestrator_concise_organizations": (actor.organization_id,) if concise else (),
        }
    )
    admission = DriverAdmission(demo_settings, build_candidate_artifacts())
    policy = _policy(actor, WORK_GOAL_RELEASE if goal else WORK_ADAPTIVE_RELEASE)
    selected = admission.select(
        actor, verified_action=False, continuation_source=None, policy=policy
    )
    assert (
        selected
        and selected.skill_release
        and (WORK_GOAL_PIN if goal else WORK_ADAPTIVE_PIN) in selected.specialist_versions
    )
    candidate = "orchestrator-tool-loop.v18" if concise else "orchestrator-tool-loop.v17"
    assert selected.prompt_version == (candidate if goal else "orchestrator-tool-loop.v16")
    if not goal:
        with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
            admission.resolve_saved(selected.model_copy(update={"prompt_version": candidate}))
    previous = selected.model_copy(update={"prompt_version": "orchestrator-tool-loop.v16"})
    assert (
        admission.select(actor, verified_action=False, continuation_source=previous, policy=policy)
        == previous
    )
    for disabled in (
        None,
        replace(policy, admit_new=False),
        replace(policy, blocked_refs=policy.covered_refs),
    ):
        pin = admission.select(
            actor, verified_action=False, continuation_source=None, policy=disabled
        )
        assert pin and WORK_LIVE_PIN in pin.specialist_versions
        assert admission.resolve_saved(selected) == selected


def test_grounded_work_rollout_and_rollback_preserve_saved_pins(
    demo_settings: Settings, actor: AuthenticatedActor
) -> None:
    from app.modules.assistant.adapters.skill_release import WORK_GOAL_RELEASE

    artifacts = build_candidate_artifacts()
    policy = _policy(actor, WORK_GOAL_RELEASE)

    def select(settings: Settings, saved: PinnedDriver | None = None) -> PinnedDriver:
        selected = DriverAdmission(settings, artifacts).select(
            actor, verified_action=False, continuation_source=saved, policy=policy
        )
        assert selected is not None
        return selected

    pilot = demo_settings.model_copy(
        update={"orchestrator_grounded_organizations": (actor.organization_id,)}
    )
    other = demo_settings.model_copy(update={"orchestrator_grounded_organizations": (uuid4(),)})
    baseline = select(demo_settings)
    assert baseline.prompt_version == "orchestrator-tool-loop.v16"
    assert select(other) == baseline
    trial = select(pilot)
    assert trial == baseline.model_copy(update={"prompt_version": "orchestrator-tool-loop.v17"})
    concise = demo_settings.model_copy(
        update={"orchestrator_concise_organizations": (actor.organization_id,)}
    )
    brief = select(concise)
    assert brief == baseline.model_copy(update={"prompt_version": "orchestrator-tool-loop.v18"})
    review = concise.model_copy(
        update={"orchestrator_review_organizations": (actor.organization_id,)}
    )
    reviewed = select(review)
    assert reviewed == baseline.model_copy(update={"prompt_version": "orchestrator-tool-loop.v19"})
    assert select(review, brief) == brief
    assert select(demo_settings, reviewed) == reviewed
    focused = review.model_copy(
        update={"orchestrator_focused_organizations": (actor.organization_id,)}
    )
    selected = select(focused)
    assert selected == baseline.model_copy(update={"prompt_version": "orchestrator-tool-loop.v20"})
    scores = focused.model_copy(
        update={"orchestrator_score_organizations": (actor.organization_id,)}
    )
    latest = select(scores)
    assert latest == baseline.model_copy(update={"prompt_version": "orchestrator-tool-loop.v21"})
    assert select(scores, selected) == selected
    assert select(demo_settings, latest) == latest
    assert (
        select(scores.model_copy(update={"orchestrator_score_organizations": (uuid4(),)}))
        == selected
    )
    assert select(focused, reviewed) == reviewed
    assert select(demo_settings, selected) == selected
    assert (
        select(focused.model_copy(update={"orchestrator_focused_organizations": (uuid4(),)}))
        == reviewed
    )
    assert (
        select(review.model_copy(update={"orchestrator_review_organizations": (uuid4(),)})) == brief
    )
    assert select(concise, trial) == trial
    assert select(pilot, brief) == brief
    assert select(demo_settings, brief) == brief
    assert select(pilot, baseline) == baseline
    assert select(demo_settings, trial) == trial
    assert select(demo_settings) == baseline
    blocked = pilot.model_copy(update={"orchestrator_investigation_organizations": ()})
    assert select(blocked).prompt_version == "orchestrator-tool-loop.v13"


def test_pre_request_pin_resumes_without_accepting_new_scope(
    demo_settings: Settings, actor: AuthenticatedActor
) -> None:
    from app.modules.assistant.adapters.skill_release import WORK_GOAL_RELEASE
    from work_management_ai.runtime.delegation import filtered_delegate_v2_tool_schema

    settings = demo_settings.model_copy(
        update={"orchestrator_score_organizations": (actor.organization_id,)}
    )
    admission = DriverAdmission(settings, build_candidate_artifacts())
    latest = admission.select(
        actor,
        verified_action=False,
        continuation_source=None,
        policy=_policy(actor, WORK_GOAL_RELEASE),
    )
    assert latest and latest.prompt_version == "orchestrator-tool-loop.v21"
    old = build_candidate_artifacts(pre_work_request=True)
    saved = latest.model_copy(update={"tool_versions": old.agent.tool_pins})
    delegate = next(item for item in saved.tool_versions if item.reference == "delegate_agent@2")
    # Measured from the H10 catalog, before the optional Work request was added.
    assert (
        delegate.fingerprint == "10ac692c677caaefcc0be05ee931b8174d599d0b08fd23a956747caa1b0624ec"
    )
    assert admission.resolve_saved(saved) == saved
    (schema,) = admission.artifacts_for(saved).tools.candidate_schemas(("delegate_agent@2",))
    assert schema.input_contract
    filtered = filtered_delegate_v2_tool_schema(
        schema,
        allowed_specialists=((AgentId.WORK_INTELLIGENCE, "Read work"),),
        allow_work_request=True,
    )
    assert "work_request" not in str(filtered.parameters)
    args = {"agent_id": "work_intelligence", "objective": "Inspect", "expected_result": "Evidence"}
    assert "work_request" not in schema.input_contract.model_validate(args).model_dump()
    with pytest.raises(ValidationError):
        schema.input_contract.model_validate({**args, "work_request": None})


def test_historical_delegate_is_restricted_to_the_original_pin(
    admission: DriverAdmission, old_pin_json: dict[str, Any], work_release_pin: PinnedDriver
) -> None:
    old = PinnedDriver.model_validate(old_pin_json)
    legacy = admission.artifacts_for(old)
    (schema,) = legacy.tools.candidate_schemas(("delegate_agent@2",))
    assert schema.input_contract
    args = {"agent_id": "work_intelligence", "objective": "Inspect", "expected_result": "Evidence"}
    assert "evidence_set_ref" not in schema.input_contract.model_validate(args).model_dump()
    for extra in (None, uuid4()):
        with pytest.raises(ValidationError):
            schema.input_contract.model_validate({**args, "evidence_set_ref": extra})
    modified = tuple(
        item.model_copy(update={"fingerprint": "0" * 64})
        if item.reference == "delegate_agent@2"
        else item
        for item in old.tool_versions
    )
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        admission.resolve_saved(old.model_copy(update={"tool_versions": modified}))
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        admission.resolve_saved(
            work_release_pin.model_copy(update={"tool_versions": old.tool_versions})
        )


@pytest.mark.parametrize("automatic", [True, False])
def test_context_recovery_pin_is_scoped_and_resumes_after_rollback(
    demo_settings: Settings, actor: AuthenticatedActor, automatic: bool
) -> None:
    from pydantic import SecretStr

    from work_management_ai.model_gateway import deepseek_counter

    profile = deepseek_counter.AUTO_1214 if automatic else deepseek_counter.FIXED_1017
    settings = demo_settings.model_copy(
        update=dict(
            ai_provider="openrouter",
            ai_model=profile.model,
            openrouter_api_key=SecretStr("offline"),
            openrouter_endpoint=profile.endpoint or "",
            openrouter_reasoning_by_policy={profile.policy: profile.effort},
            ai_model_context_windows={f"openrouter:{profile.model}": profile.window},
            orchestrator_context_recovery_organizations=(actor.organization_id,),
        )
    )
    artifacts = build_candidate_artifacts()
    owner = DriverAdmission(settings, artifacts)
    pin = owner.select(actor, verified_action=False, continuation_source=None)
    assert pin and pin.context_recovery and pin.context_recovery.profile == profile.version
    assert pin.prompt_version == "orchestrator-tool-loop.v16"
    raw = pin.model_dump(mode="json")
    saved = PinnedDriver.from_saved(raw)
    rollback = DriverAdmission(
        settings.model_copy(update={"orchestrator_context_recovery_organizations": (uuid4(),)}),
        artifacts,
    )
    assert rollback.resolve_saved(saved) == pin
    old = rollback.select(actor, verified_action=False, continuation_source=None)
    assert old and "context_recovery" not in old.model_dump(mode="json")
    assert owner.resolve_saved(old) == old
    variants: tuple[dict[str, object], ...] = (
        {"openrouter_endpoint": "other"},
        {"openrouter_reasoning_by_policy": {}},
        {"ai_model_context_windows": {}},
    )
    for changes in variants:
        with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
            DriverAdmission(settings.model_copy(update=changes), artifacts).resolve_saved(saved)
    raw["context_recovery"]["policy"] = "unknown"
    with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
        PinnedDriver.from_saved(raw)


def test_local_grouped_sequential_requires_scope_and_policy(
    demo_settings: Settings, actor: AuthenticatedActor
) -> None:
    from app.modules.assistant.adapters.skill_release import WORK_GOAL_RELEASE, WORK_LIVE_RELEASE

    pilot = actor.organization_id
    artifacts = build_candidate_artifacts()
    policy = _policy(actor, WORK_GOAL_RELEASE)
    settings = demo_settings.model_copy(
        update={
            "environment": "local",
            "orchestrator_parallel_mixed_organizations": (pilot,),
            "orchestrator_grouped_sequential_organizations": (pilot,),
        }
    )
    admission = DriverAdmission(settings, artifacts)
    assert admission.grouped_sequential(pilot)
    assert admission.parallel_version(uuid4()) is None
    pin = admission.select(actor, verified_action=False, continuation_source=None, policy=policy)
    assert pin and pin.prompt_version == "orchestrator-tool-loop.v24"
    assert pin.skill_release and pin.skill_release.release_id == WORK_GOAL_RELEASE
    for invalid in (
        None,
        _policy(actor, WORK_LIVE_RELEASE),
        replace(policy, organization_id=uuid4()),
        replace(policy, membership_id=uuid4()),
        replace(policy, admit_new=False),
        replace(policy, blocked_refs=policy.covered_refs),
    ):
        fallback = admission.select(
            actor, verified_action=False, continuation_source=None, policy=invalid
        )
        assert fallback and fallback.prompt_version == "orchestrator-tool-loop.v16"
        assert fallback.skill_release is None
    for flag in (
        "orchestrator_grouped_sequential_organizations",
        "orchestrator_parallel_mixed_organizations",
    ):
        excluded = DriverAdmission(settings.model_copy(update={flag: (uuid4(),)}), artifacts)
        fallback = excluded.select(
            actor, verified_action=False, continuation_source=None, policy=policy
        )
        assert fallback and fallback.prompt_version == "orchestrator-tool-loop.v16"
        assert fallback.skill_release is None
        assert excluded.parallel_version(pilot) is None
        assert excluded.grouped_sequential(pilot)
        assert (
            excluded.select(actor, verified_action=False, continuation_source=pin, policy=policy)
            == pin
        )
        with pytest.raises(SessionError, match="SKILL_REVOKED"):
            excluded.select(
                actor,
                verified_action=False,
                continuation_source=pin,
                policy=replace(policy, blocked_refs=policy.covered_refs),
            )


def test_codex_turn_cannot_resume_on_another_model_or_paid_provider(
    actor: AuthenticatedActor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_CODEX_PROXY_API_KEY", "local-test")
    settings = Settings(
        ai_provider="codex_proxy",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(actor.organization_id,),
    )
    artifacts = build_candidate_artifacts()
    admission = DriverAdmission(settings, artifacts)
    pin = admission.select(actor, verified_action=False, continuation_source=None)
    assert pin is not None
    assert (pin.model_provider, pin.model_ref) == ("codex_proxy", "gpt-6-luna")
    assert admission.resolve_saved(PinnedDriver.model_validate_json(pin.model_dump_json())) == pin

    monkeypatch.setenv("OPENROUTER_API_KEY", "unused")
    for changed in (
        Settings(ai_provider="codex_proxy", ai_model="gpt-6.1-terra"),
        Settings(ai_provider="openrouter", ai_model=pin.model_ref),
    ):
        with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
            DriverAdmission(changed, artifacts).resolve_saved(pin)
