"""Versioned candidate artifacts and trusted Assistant driver admission."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from functools import partial
from secrets import token_bytes
from typing import Annotated, Literal, Never, Protocol, TypedDict, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, BeforeValidator, Field, create_model
from pydantic.json_schema import SkipJsonSchema
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.modules.assistant.adapters.adaptive_planning_goals import PlanningReferences
from app.modules.assistant.adapters.candidate_access import BatchReferenceCheck, CandidateAccess
from app.modules.assistant.adapters.context_tools import ContextToolBackend
from app.modules.assistant.adapters.database_models import AssistantJobModel
from app.modules.assistant.adapters.execution_recorder import PostgreSQLExecutionRecorder
from app.modules.assistant.adapters.planning_card_actions import PlanningCardActionHandler
from app.modules.assistant.adapters.report_chat_usage import report_chat_job_scope
from app.modules.assistant.adapters.retrieval_runtime import RetrievalRuntime, retrieval_job_scope
from app.modules.assistant.adapters.session_continuations import PostgreSQLContinuations
from app.modules.assistant.adapters.session_repository import (
    PostgreSQLSessionRepository,
    PostgreSQLSessionTransactionFactory,
)
from app.modules.assistant.adapters.session_usage import PostgreSQLRunBudget
from app.modules.assistant.adapters.skill_policy import read_snapshot
from app.modules.assistant.adapters.skill_release import (
    WORK_ADAPTIVE_RELEASE,
    WORK_AGENT_RESOURCE,
    WORK_GOAL_RELEASE,
    WORK_LIVE_RELEASE,
    approved_release,
    release_pin,
    resolve_release,
)
from app.modules.assistant.adapters.tool_loop_recorder import (
    PostgreSQLToolLoopRecorder,
    session_lease,
    session_scope,
)
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.answer_preview import (
    AnswerPreviewPort,
    BufferedAnswerPreview,
)
from app.modules.assistant.application.context_service import ContextReadService
from app.modules.assistant.application.driver_admission import (
    ContextRecoveryPin,
    PinnedDriver,
    SkillRelease,
)
from app.modules.assistant.application.execution_service import AssistantExecutionPort
from app.modules.assistant.application.session_ports import SessionCache
from app.modules.assistant.application.session_service import SessionService
from app.modules.assistant.application.skill_policy import SkillPolicyPort, SkillPolicySnapshot
from app.modules.assistant.domain.continuation import WaitDraft, WakeReceipt
from app.modules.assistant.domain.models import AssistantJob, AssistantTurn
from app.modules.assistant.domain.session import SessionError
from app.modules.assistant.domain.session_usage import assistant_job_interval
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.draft_repository import lock_planning_workflow
from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
from app.modules.work.adapters.project_repository import SqlAlchemyProjectTransactionFactory
from app.modules.work.application.project_service import ProjectService
from work_management_ai.agents.orchestrator.contracts import (
    ActiveConversationContext,
    OrchestratorInput,
    OrchestratorStatus,
)
from work_management_ai.agents.orchestrator.evaluators.tool_loop import (
    ORCHESTRATOR_TOOL_LOOP_EVALUATORS,
)
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    CONCISE_PROMPT_VERSION,
    FOCUSED_PROMPT_VERSION,
    GROUNDED_PROMPT_VERSION,
    GROUNDED_PROMPT_VERSIONS,
    INVESTIGATION_PROMPT_VERSION,
    MIXED_PAIR_VERSION,
    PAIR_VERSIONS,
    PROMPT_VERSION,
    REVIEW_PROMPT_VERSION,
    RISK_PAIR_VERSION,
    SCORE_PROMPT_VERSION,
    SUPPORTED_PROMPT_VERSIONS,
    WORK_PAIR_VERSION,
    WORK_PROJECTION_VERSIONS,
)
from work_management_ai.agents.orchestrator.runner import OrchestratorRunner
from work_management_ai.agents.orchestrator.tool_loop_contracts import (
    ModelFinalResponse,
    OrchestratorOutputV2,
    PublishedResponse,
)
from work_management_ai.agents.orchestrator.workflows.tool_loop_graph import WORKFLOW_ID
from work_management_ai.agents.planning.contracts import (
    ADAPTIVE_PLANNING_AGENT_VERSION,
    ADAPTIVE_PLANNING_MANIFESTS,
    LOCAL_SIMULATION_VERSION,
)
from work_management_ai.agents.retrieve.contracts import RetrieveOutput
from work_management_ai.agents.retrieve.versions import (
    RETRIEVE_LIVE_VERSION,
    RETRIEVE_TOOL_LOOP_MANIFESTS,
)
from work_management_ai.agents.risk.tool_loop import RISK_TOOL_LOOP_MANIFEST
from work_management_ai.agents.work_intelligence.investigation_skill import (
    ADAPTIVE_WORK_MANIFEST,
    GOAL_WORK_MANIFEST,
    GOAL_WORK_VERSION,
)
from work_management_ai.agents.work_intelligence.tool_loop import (
    INVESTIGATION_WORK_MANIFEST,
    INVESTIGATION_WORK_VERSION,
    LIVE_WORK_MANIFEST,
    LIVE_WORK_VERSION,
    RECALL_WORK_MANIFEST,
    RECALL_WORK_VERSION,
    WORK_TOOL_LOOP_MANIFEST,
)
from work_management_ai.evaluation.context_exploration import CONTEXT_EXPLORATION_EVALUATORS
from work_management_ai.model_gateway import deepseek_counter
from work_management_ai.model_gateway.answer_preview import AnswerPreviewSink
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import (
    NativeToolGateway,
    ToolModelRequest,
    ToolModelResponse,
)
from work_management_ai.runtime.activation import ActivationContext, capability_enabled
from work_management_ai.runtime.agent_registry import (
    AgentRegistry,
    AgentRegistryError,
    RegisteredToolLoopAgent,
)
from work_management_ai.runtime.context_exploration import ExplorationProjector
from work_management_ai.runtime.continuation import ResolvedContextBinding
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentId,
    AgentRunStatus,
    ContextReference,
    GoalDirectedAgentResult,
    JsonValue,
    ProposalResponseBlock,
    RetrievalAnswerResponseBlock,
    TextResponseBlock,
)
from work_management_ai.runtime.delegation_budget import pinned_pairs as filter_pinned_pairs
from work_management_ai.runtime.manifests import (
    canonical_manifest_fingerprint,
    load_agent_manifest_resource,
)
from work_management_ai.runtime.request_budget import RequestBudget
from work_management_ai.runtime.run_budget import BudgetedToolLoopGateway, BudgetReceipt
from work_management_ai.runtime.session_history import (
    ContextPayload,
    MessagePayload,
    SessionHistory,
)
from work_management_ai.runtime.session_log import EventDraft, SettledInvocation
from work_management_ai.runtime.skill_loading import (
    ApprovedPackageResources,
    SkillLoader,
    SkillLoaderBackend,
)
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.specialist_retrieval import PLANNING_LIVE_VERSION
from work_management_ai.runtime.tool_catalog import CatalogAccess, ToolCatalog
from work_management_ai.runtime.tool_loop_contracts import (
    RunLease,
    RunScope,
    ToolLoopCheckpoint,
    ToolLoopLimits,
    VersionPin,
    WaitReference,
)
from work_management_ai.runtime.tool_pipeline import RecoverableToolBackend, ToolPipeline
from work_management_ai.runtime.tool_registry import RegisteredTool, ToolRegistry
from work_management_ai.tools.agent_capabilities.backend import (
    CAPABILITIES_TOOL,
    CAPABILITIES_TOOL_RESOURCE,
    AgentCapabilitiesBackend,
)
from work_management_ai.tools.context.contracts import ContextReadObservation
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
    DelegateAgentOutputV2,
)

_TOOL_RESOURCES = (
    CAPABILITIES_TOOL_RESOURCE,
    ("work_management_ai.tools.skills", "load.yaml"),
    ("work_management_ai.tools.context", "projects.v103.yaml"),
    ("work_management_ai.tools.context", "project.yaml"),
    ("work_management_ai.tools.context", "actor.yaml"),
    ("work_management_ai.tools.delegation", "delegate.v2.yaml"),
    ("work_management_ai.tools.automation", "tool.v102.yaml"),
)
_SKILL_PACKAGE = "work_management_ai.skills.explore_work_context"
_RETRIEVE_PACKAGE = "work_management_ai.agents.retrieve"
_RETRIEVE_V1_1_RESOURCE = "agent.v1_1.yaml"
_NATIVE_SPECIALIST_MANIFESTS = {
    AgentId.RETRIEVE: RETRIEVE_TOOL_LOOP_MANIFESTS[RETRIEVE_LIVE_VERSION],
    AgentId.RISK: RISK_TOOL_LOOP_MANIFEST,
    AgentId.WORK_INTELLIGENCE: WORK_TOOL_LOOP_MANIFEST,
}
_INVESTIGATION_MANIFESTS = {
    INVESTIGATION_WORK_VERSION: INVESTIGATION_WORK_MANIFEST,
    LIVE_WORK_VERSION: LIVE_WORK_MANIFEST,
    RECALL_WORK_VERSION: RECALL_WORK_MANIFEST,
}
_PREVIOUS_SPECIALIST_MANIFESTS = {
    (AgentId.RETRIEVE, "1.1.0"): _RETRIEVE_V1_1_RESOURCE,
    (AgentId.RETRIEVE, "1.2.0"): RETRIEVE_TOOL_LOOP_MANIFESTS["1.2.0"],
    (AgentId.RISK, "1.1.0"): "agent.v2.yaml",
    (AgentId.WORK_INTELLIGENCE, "1.1.0"): "agent.v2.yaml",
}
_DRIVER_VERSION = "tool_loop.v2"
_SPECIALIST_IDS = (
    AgentId.ASSIGNMENT,
    AgentId.DAILY_UPDATE,
    AgentId.PLANNING,
    AgentId.REPORTING,
    AgentId.RETRIEVE,
    AgentId.RISK,
    AgentId.WORK_INTELLIGENCE,
)


@dataclass(frozen=True, slots=True)
class CandidateArtifacts:
    agent: RegisteredToolLoopAgent
    tools: ToolRegistry
    skills: SkillRegistry
    registry: AgentRegistry
    skill_bundles: tuple[VersionPin, ...]
    specialist_pins: tuple[VersionPin, ...]


def _reject_unsupported_field(_: object) -> Never:
    raise ValueError("FIELD_NOT_SUPPORTED")


_PRE_WORK_REQUEST_DELEGATE = create_model(
    "DelegateAgentInputV2",
    __base__=DelegateAgentInputV2,
    work_request=(
        Annotated[SkipJsonSchema[None], BeforeValidator(_reject_unsupported_field)],
        Field(default=None, exclude=True),
    ),
)
_HISTORICAL_DELEGATE = create_model(
    "DelegateAgentInputV2",
    __base__=_PRE_WORK_REQUEST_DELEGATE,
    evidence_set_ref=(
        Annotated[SkipJsonSchema[None], BeforeValidator(_reject_unsupported_field)],
        Field(default=None, exclude=True),
    ),
)


class _PreWorkRequestTools(ToolRegistry):
    """Reconstruct the historical wire declaration and validate with the same restriction."""

    delegate_input = _PRE_WORK_REQUEST_DELEGATE

    def _candidate_input(self, tool: RegisteredTool) -> object:
        current = super()._candidate_input(tool)
        if tool.reference == "delegate_agent@2" and current is DelegateAgentInputV2:
            return self.delegate_input
        return current


class _PreEvidenceSetTools(_PreWorkRequestTools):
    delegate_input = _HISTORICAL_DELEGATE


def build_candidate_artifacts(
    *, pre_evidence_sets: bool = False, pre_work_request: bool = False
) -> CandidateArtifacts:
    registry_type = _PreWorkRequestTools if pre_work_request else ToolRegistry
    if pre_evidence_sets:
        registry_type = _PreEvidenceSetTools
    tools = registry_type.from_resources(_TOOL_RESOURCES)
    skills = SkillRegistry.from_resources(((_SKILL_PACKAGE, "skill.yaml"),))
    evaluators = {**CONTEXT_EXPLORATION_EVALUATORS, **ORCHESTRATOR_TOOL_LOOP_EVALUATORS}
    registry = AgentRegistry(
        skill_registry=skills,
        tool_registry=tools,
        evaluator_ids=frozenset(evaluators),
        evaluator_bindings=evaluators,
    )
    agent = registry.register_tool_loop_resource(
        "work_management_ai.agents.orchestrator", "agent.v2.yaml"
    )
    if agent.manifest.runtime.workflow != WORKFLOW_ID:
        raise SessionError("DRIVER_WORKFLOW_PIN_MISMATCH")
    bundles: list[VersionPin] = []
    for pin in agent.skill_pins:
        entry = skills.resolve(pin.reference)
        if entry.bundle is None:
            raise SessionError("DRIVER_SKILL_DESCRIPTOR_MISSING")
        bundles.append(
            VersionPin(
                reference=entry.bundle.name,
                version=pin.version,
                fingerprint=canonical_manifest_fingerprint(entry.bundle),
            )
        )
    specialist_pins: list[VersionPin] = []
    for identifier in _SPECIALIST_IDS:
        manifest = load_agent_manifest_resource(
            f"work_management_ai.agents.{identifier.value}",
            _NATIVE_SPECIALIST_MANIFESTS.get(identifier, "agent.v2.yaml"),
        )
        specialist_pins.append(
            VersionPin(
                reference=identifier.value,
                version=manifest.agent.version,
                fingerprint=canonical_manifest_fingerprint(manifest),
            )
        )
    return CandidateArtifacts(
        agent, tools, skills, registry, tuple(bundles), tuple(specialist_pins)
    )


def register_candidate_specialists(
    registry: AgentRegistry, *, retrieval_enabled: bool, work_skill_candidate: bool = False
) -> None:
    for identifier in _SPECIALIST_IDS:
        if identifier == AgentId.RETRIEVE and not retrieval_enabled:
            continue
        registry.register_resource(f"work_management_ai.agents.{identifier.value}", "agent.v2.yaml")
    for identifier, resource in _NATIVE_SPECIALIST_MANIFESTS.items():
        if identifier is AgentId.RETRIEVE and not retrieval_enabled:
            continue
        registry.register_resource(f"work_management_ai.agents.{identifier.value}", resource)
    if retrieval_enabled:
        registry.register_resource(_RETRIEVE_PACKAGE, _RETRIEVE_V1_1_RESOURCE)
    for work_resource in _INVESTIGATION_MANIFESTS.values():
        if work_resource == LIVE_WORK_MANIFEST:
            try:
                resolve_release(WORK_LIVE_RELEASE)
            except SessionError:
                continue
        registry.register_resource("work_management_ai.agents.work_intelligence", work_resource)
    for release_id, resource_name in (
        (WORK_ADAPTIVE_RELEASE, ADAPTIVE_WORK_MANIFEST),
        (WORK_GOAL_RELEASE, GOAL_WORK_MANIFEST),
    ):
        try:
            resolve_release(release_id)
        except SessionError:
            continue
        registry.register_resource("work_management_ai.agents.work_intelligence", resource_name)
    if work_skill_candidate:
        registry.register_resource(*WORK_AGENT_RESOURCE)
    for resource in ADAPTIVE_PLANNING_MANIFESTS.values():
        registry.register_resource("work_management_ai.agents.planning", resource)


def build_native_gateway(settings: Settings) -> NativeToolGateway:
    provider = settings.ai_provider
    api_key = settings.main_model_api_key
    if provider in ("openai", "openrouter", "codex_proxy") and api_key is not None:
        return ChatCompletionsToolGateway(
            model_name=settings.ai_model,
            api_key=api_key,
            provider=provider,
            codex_proxy_url=settings.codex_proxy_url,
            openrouter_endpoint=settings.openrouter_endpoint,
            openrouter_reasoning_by_policy=settings.openrouter_reasoning_by_policy,
            tokenizer_assets=settings.ai_deepseek_assets,
        )
    return MockModelGateway(fixtures={}, model_ref=settings.ai_model or "mock")


class _OptionalPins(TypedDict, total=False):
    skill_release: SkillRelease
    context_recovery: ContextRecoveryPin


class DriverAdmission:
    def __init__(
        self,
        settings: Settings,
        artifacts: CandidateArtifacts,
        *,
        demo_release_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._artifacts = artifacts
        self._demo_release_id = demo_release_id

    def grouped_sequential(self, organization_id: UUID) -> bool:
        # Local recovery must stay serial even after the pilot list is cleared.
        return (
            self._settings.environment == "local"
            or organization_id in self._settings.orchestrator_grouped_sequential_organizations
        )

    def parallel_version(self, organization_id: UUID) -> str | None:
        settings = self._settings
        if (
            settings.environment == "local"
            and organization_id not in settings.orchestrator_grouped_sequential_organizations
        ):
            return None
        if organization_id in settings.orchestrator_parallel_mixed_organizations:
            return MIXED_PAIR_VERSION
        if organization_id in settings.orchestrator_parallel_risk_organizations:
            return RISK_PAIR_VERSION
        if organization_id in settings.orchestrator_parallel_work_organizations:
            return WORK_PAIR_VERSION
        return None

    async def request_budget(
        self, pin: PinnedDriver, gateway: NativeToolGateway
    ) -> RequestBudget[ModelFinalResponse] | None:
        """Limit measurement to admitted investigation runs on the configured model."""
        settings = self._settings
        if (
            pin.prompt_version not in WORK_PROJECTION_VERSIONS
            or settings.ai_provider != pin.model_provider
            or settings.ai_model != pin.model_ref
            or not isinstance(gateway, ChatCompletionsToolGateway)
        ):
            return None
        route = f"{pin.model_provider}:{pin.model_ref}"
        return await gateway.request_budget(
            ModelFinalResponse, model_ref=route, window=settings.ai_model_context_windows.get(route)
        )

    def _recovery_pin(self) -> ContextRecoveryPin | None:
        settings = self._settings
        for profile in (deepseek_counter.FIXED_1017, deepseek_counter.AUTO_1214):
            if (
                settings.ai_provider == profile.provider
                and settings.ai_model == profile.model
                and settings.openrouter_endpoint.strip() == (profile.endpoint or "")
                and (settings.openrouter_reasoning_by_policy or {}).get(profile.policy)
                == profile.effort
                and settings.ai_model_context_windows.get(f"{profile.provider}:{profile.model}")
                == profile.window
            ):
                return ContextRecoveryPin(policy="smaller-prompt-v1", profile=profile.version)
        return None

    def _pin(
        self,
        *,
        context_recovery: ContextRecoveryPin | None = None,
        planning_version: str | None = None,
        previous_specialists: frozenset[tuple[AgentId, str]] = frozenset(),
        investigation_work: str | None = None,
        prompt_version: str = PROMPT_VERSION,
        release_id: str | None = None,
    ) -> PinnedDriver:
        provider = self._settings.ai_provider
        if provider == "disabled":
            raise SessionError("DRIVER_MODEL_UNAVAILABLE")
        if provider in ("openai", "openrouter", "codex_proxy") and (
            self._settings.main_model_api_key is None or not self._settings.ai_model
        ):
            raise SessionError("DRIVER_MODEL_UNAVAILABLE")
        agent = self._artifacts.agent
        overrides: dict[str, VersionPin] = {}
        if planning_version is not None:
            manifest = load_agent_manifest_resource(
                "work_management_ai.agents.planning", ADAPTIVE_PLANNING_MANIFESTS[planning_version]
            )
            overrides[AgentId.PLANNING.value] = VersionPin(
                reference=AgentId.PLANNING.value,
                version=manifest.agent.version,
                fingerprint=canonical_manifest_fingerprint(manifest),
            )
        release = None
        if prompt_version in GROUNDED_PROMPT_VERSIONS and release_id != WORK_GOAL_RELEASE:
            raise SessionError("DRIVER_PIN_MISMATCH")
        if release_id is not None:
            if (
                (
                    release_id not in (WORK_LIVE_RELEASE, WORK_ADAPTIVE_RELEASE, WORK_GOAL_RELEASE)
                    and self._settings.environment != "test"
                )
                or prompt_version not in WORK_PROJECTION_VERSIONS
                or investigation_work
                or any(
                    agent_id == AgentId.WORK_INTELLIGENCE for agent_id, _ in previous_specialists
                )
            ):
                raise SessionError("DRIVER_PIN_MISMATCH")
            release = resolve_release(release_id)
            overrides[AgentId.WORK_INTELLIGENCE.value] = release_pin(release_id)
        elif investigation_work:
            manifest = load_agent_manifest_resource(
                "work_management_ai.agents.work_intelligence",
                _INVESTIGATION_MANIFESTS[investigation_work],
            )
            overrides[AgentId.WORK_INTELLIGENCE.value] = VersionPin(
                reference=manifest.agent.id.value,
                version=manifest.agent.version,
                fingerprint=canonical_manifest_fingerprint(manifest),
            )
        for identifier, version in previous_specialists:
            resource = _PREVIOUS_SPECIALIST_MANIFESTS[identifier, version]
            manifest = load_agent_manifest_resource(
                f"work_management_ai.agents.{identifier.value}", resource
            )
            overrides[identifier.value] = VersionPin(
                reference=identifier.value,
                version=manifest.agent.version,
                fingerprint=canonical_manifest_fingerprint(manifest),
            )
        optional: _OptionalPins = {}
        if release:
            optional["skill_release"] = release
        if context_recovery:
            optional["context_recovery"] = context_recovery
        return PinnedDriver(
            driver="tool_loop",
            driver_version=_DRIVER_VERSION,
            agent_version=agent.manifest.agent.version,
            manifest_fingerprint=agent.fingerprint,
            prompt_version=prompt_version,
            workflow_id=agent.manifest.runtime.workflow,
            model_provider=provider,
            model_ref=self._settings.ai_model or "mock",
            tool_versions=agent.tool_pins,
            skill_versions=agent.skill_pins,
            skill_bundle_fingerprints=self._artifacts.skill_bundles,
            specialist_versions=tuple(
                overrides.get(pin.reference, pin) for pin in self._artifacts.specialist_pins
            ),
            contract_version="2.1" if release else "2.0",
            **optional,
        )

    def artifacts_for(self, pin: PinnedDriver) -> CandidateArtifacts:
        if pin.tool_versions == self._artifacts.agent.tool_pins:
            return self._artifacts
        previous = build_candidate_artifacts(pre_work_request=True)
        if pin.tool_versions == previous.agent.tool_pins:
            return previous
        # Only the historical v16 / Work 1.3 comparison arm used this exact bundle.
        if (
            pin.prompt_version == INVESTIGATION_PROMPT_VERSION
            and pin.skill_release is None
            and any(
                item.reference == AgentId.WORK_INTELLIGENCE.value
                and item.version == INVESTIGATION_WORK_VERSION
                for item in pin.specialist_versions
            )
        ):
            legacy = build_candidate_artifacts(pre_evidence_sets=True)
            if pin.tool_versions == legacy.agent.tool_pins:
                return legacy
        raise SessionError("DRIVER_PIN_MISMATCH")

    def resolve_saved(self, pin: PinnedDriver) -> PinnedDriver:
        saved_versions = {item.reference: item.version for item in pin.specialist_versions}
        previous_specialists = frozenset(
            (identifier, version)
            for identifier, version in _PREVIOUS_SPECIALIST_MANIFESTS
            if saved_versions.get(identifier.value) == version
        )
        work = saved_versions.get(AgentId.WORK_INTELLIGENCE.value)
        planning = saved_versions.get(AgentId.PLANNING.value)
        if pin.prompt_version not in SUPPORTED_PROMPT_VERSIONS:
            raise SessionError("DRIVER_PIN_MISMATCH")
        if pin.context_recovery and pin.prompt_version not in WORK_PROJECTION_VERSIONS:
            raise SessionError("DRIVER_PIN_MISMATCH")
        expected = self._pin(
            context_recovery=self._recovery_pin() if pin.context_recovery else None,
            planning_version=planning if planning in ADAPTIVE_PLANNING_MANIFESTS else None,
            previous_specialists=previous_specialists,
            investigation_work=work
            if not pin.skill_release and work and work in _INVESTIGATION_MANIFESTS
            else None,
            prompt_version=pin.prompt_version,
            release_id=pin.skill_release.release_id if pin.skill_release else None,
        )
        tools = self.artifacts_for(pin).agent.tool_pins
        if pin != expected.model_copy(update={"tool_versions": tools}):
            raise SessionError("DRIVER_PIN_MISMATCH")
        return pin

    def select(
        self,
        actor: AuthenticatedActor,
        *,
        verified_action: bool,
        continuation_source: PinnedDriver | Literal["legacy"] | None,
        policy: SkillPolicySnapshot | None = None,
    ) -> PinnedDriver | None:
        if verified_action or continuation_source == "legacy":
            return None
        if isinstance(continuation_source, PinnedDriver):
            if continuation_source.skill_release is not None:
                approved_release(continuation_source.skill_release.release_id).check_policy(
                    actor, policy
                )
            return self.resolve_saved(continuation_source)
        settings = self._settings
        if (
            settings.orchestrator_driver != "tool_loop"
            or actor.organization_id not in settings.orchestrator_tool_loop_organizations
            or actor.role.value not in self._artifacts.agent.manifest.permissions.roles
            or settings.ai_provider == "disabled"
        ):
            return None
        planning_version = None
        if settings.adaptive_planning_enabled:
            planning_version = (
                LOCAL_SIMULATION_VERSION
                if settings.adaptive_planning_skills_enabled
                else ADAPTIVE_PLANNING_AGENT_VERSION
            )
            if settings.adaptive_planning_skills_enabled and capability_enabled(
                "retrieval.search_web", RetrievalActivationPolicy(lambda: settings).context()
            ):
                planning_version = PLANNING_LIVE_VERSION
        investigation = actor.organization_id in settings.orchestrator_investigation_organizations
        recovery = (
            self._recovery_pin()
            if investigation
            and actor.organization_id in settings.orchestrator_context_recovery_organizations
            else None
        )
        release_id = self._demo_release_id if investigation else None
        live_version = LIVE_WORK_VERSION
        # Only the scoped Work 1.7 pilot may activate stored policy on local new turns.
        if settings.environment == "local" and (
            self.parallel_version(actor.organization_id) is None
            or policy is None
            or policy.release_id != WORK_GOAL_RELEASE
        ):
            policy = None
        if investigation and release_id is None:
            try:
                resolve_release(WORK_LIVE_RELEASE)
            except SessionError:
                live_version = RECALL_WORK_VERSION
            else:
                if (
                    policy is not None
                    and policy.release_id
                    in (WORK_LIVE_RELEASE, WORK_ADAPTIVE_RELEASE, WORK_GOAL_RELEASE)
                    and policy.admit_new
                ):
                    release_id = policy.release_id
        if (
            release_id not in (None, WORK_LIVE_RELEASE, WORK_ADAPTIVE_RELEASE, WORK_GOAL_RELEASE)
            and settings.environment != "test"
        ):
            raise SessionError("DRIVER_PIN_MISMATCH")
        if (
            release_id is not None
            and policy is not None
            and policy.admit_new
            and policy.release_id == release_id
        ):
            try:
                approved_release(release_id).check_policy(actor, policy)
                prompt = INVESTIGATION_PROMPT_VERSION
                if release_id == WORK_GOAL_RELEASE and not self._demo_release_id:
                    if version := self.parallel_version(actor.organization_id):
                        prompt = version
                    elif actor.organization_id in settings.orchestrator_score_organizations:
                        prompt = SCORE_PROMPT_VERSION
                    elif actor.organization_id in settings.orchestrator_focused_organizations:
                        prompt = FOCUSED_PROMPT_VERSION
                    elif actor.organization_id in settings.orchestrator_review_organizations:
                        prompt = REVIEW_PROMPT_VERSION
                    elif actor.organization_id in settings.orchestrator_concise_organizations:
                        prompt = CONCISE_PROMPT_VERSION
                    elif actor.organization_id in settings.orchestrator_grounded_organizations:
                        prompt = GROUNDED_PROMPT_VERSION
                return self._pin(
                    context_recovery=recovery,
                    planning_version=planning_version,
                    prompt_version=prompt,
                    release_id=release_id,
                )
            except SessionError:
                # Unavailable package or incomplete policy only excludes the new trial.
                pass
        return self._pin(
            context_recovery=recovery,
            planning_version=planning_version,
            # Keep the Skill experiment's original comparison arm reproducible.
            investigation_work=(
                INVESTIGATION_WORK_VERSION if self._demo_release_id else live_version
            )
            if investigation
            else None,
            prompt_version=INVESTIGATION_PROMPT_VERSION if investigation else PROMPT_VERSION,
        )


class _CanonicalExploration:
    def __init__(self, scope: RunScope):
        self.scope = scope
        self.observations: dict[UUID, ContextReadObservation] = {}

    def completed(self, *, scope: RunScope, invocation_id: UUID) -> ContextReadObservation | None:
        if scope != self.scope:
            return None
        return self.observations.get(invocation_id)


class _AuthorizedGateway:
    def __init__(self, gateway: NativeToolGateway, access: CandidateAccess, scope: RunScope):
        self.gateway, self.access, self.scope = gateway, access, scope

    async def generate_step[OutputT: BaseModel](
        self, request: ToolModelRequest[OutputT]
    ) -> ToolModelResponse[OutputT]:
        await self.access.ensure_authorized(self.scope)
        return await self.gateway.generate_step(request)


class _CandidateGateway(BudgetedToolLoopGateway):
    """Check before dispatch, then settle actual usage before discarding a revoked reply."""

    def __init__(self, native: _AuthorizedGateway) -> None:
        super().__init__(MockModelGateway(fixtures={}), native=native)
        self._access, self._scope = native.access, native.scope

    async def generate_step[OutputT: BaseModel](
        self, request: ToolModelRequest[OutputT]
    ) -> ToolModelResponse[OutputT]:
        response = await super().generate_step(request)
        if self._access.skill_release is not None:
            await self._access.ensure_authorized(self._scope)
        return response


@dataclass(frozen=True, slots=True)
class CandidateBackends:
    backends: Mapping[str, RecoverableToolBackend]
    specialists: Callable[[RunScope], tuple[tuple[AgentId, str], ...]] | None = None
    observe: Callable[[tuple[ContextReference, ...]], None] | None = None
    prior_reads: Callable[[RunScope, tuple[ContextReference, ...]], None] | None = None
    allow_task_layout: bool = False


type BackendFactory = Callable[
    [
        AuthenticatedActor,
        RunScope,
        AssistantJob,
        PostgreSQLExecutionRecorder,
        UUID,
        CandidateAccess,
        ExplorationProjector,
        Literal["vi", "en"],
    ],
    Awaitable[CandidateBackends],
]


class ResponseBlockProjector(Protocol):
    async def prepare_for_storage(
        self, actor: AuthenticatedActor, blocks: tuple[dict[str, object], ...], /
    ) -> tuple[dict[str, object], ...]: ...

    async def recover_retrieval_answer(
        self, actor: AuthenticatedActor, value: dict[str, JsonValue], /
    ) -> dict[str, JsonValue]: ...


@dataclass(frozen=True, slots=True)
class _CandidateRetrievalProjection:
    actor: AuthenticatedActor
    recorder: PostgreSQLExecutionRecorder
    projector: ResponseBlockProjector

    async def load_result(
        self, result: DelegateAgentOutputV2, invocation_id: UUID, /
    ) -> RetrieveOutput | None:
        # The parent observation has a bounded view. The scoped, revalidated child
        # receipt supplies canonical sources without exposing them to the parent model.
        recorded = await self.recorder.lookup_agent_run(f"goal-delegate:{invocation_id}")
        if recorded is None or recorded.id != result.child_agent_run_id:
            return None
        child = recorded.replayed_result
        if (
            not isinstance(child, GoalDirectedAgentResult)
            or child.agent_id is not AgentId.RETRIEVE
            or child.agent_version != result.agent_version
            or child.status is not AgentRunStatus.COMPLETED
            or child.resolved_action != result.resolved_action
            or child.evidence != result.evidence
        ):
            return None
        return RetrieveOutput.model_validate(child.typed_output)

    async def prepare_for_storage(
        self, block: RetrievalAnswerResponseBlock, /
    ) -> dict[str, JsonValue]:
        (stored,) = await self.projector.prepare_for_storage(
            self.actor, (block.model_dump(mode="json"),)
        )
        return cast(dict[str, JsonValue], stored)


class ToolLoopTurnExecutor:
    """Consume an already admitted run without selecting a new driver or model."""

    def __init__(
        self,
        *,
        sessions: async_sessionmaker[AsyncSession],
        transactions: PostgreSQLAssistantTransactionFactory,
        actors: CurrentActorService,
        admission: DriverAdmission,
        artifacts: CandidateArtifacts,
        gateway: NativeToolGateway,
        skill_policy: SkillPolicyPort | None = None,
        legacy: AssistantExecutionPort | None = None,
        specialist_registry: AgentRegistry | None = None,
        backend_factory: BackendFactory | None = None,
        activation: ActivationContext | None = None,
        lease_seconds: int = 60,
        reference_check: Callable[[AuthenticatedActor, ContextReference], Awaitable[bool]]
        | None = None,
        task_reference_check: BatchReferenceCheck | None = None,
        risk_reference_check: BatchReferenceCheck | None = None,
        block_projector: ResponseBlockProjector | None = None,
        session_cache: SessionCache | None = None,
        answer_preview: AnswerPreviewPort | None = None,
        planning_cards: PlanningCardActionHandler | None = None,
        planning_references: PlanningReferences | None = None,
        retrieval_runtime: RetrievalRuntime | None = None,
    ) -> None:
        self._sessions, self._transactions, self._actors = sessions, transactions, actors
        self._admission, self._artifacts, self._gateway = admission, artifacts, gateway
        self._skill_policy = skill_policy
        self._legacy, self._specialists, self._backend_factory = (
            legacy,
            specialist_registry,
            backend_factory,
        )
        self._activation = activation
        self._lease_seconds = lease_seconds
        self._task_reference_check = task_reference_check
        self._risk_reference_check = risk_reference_check
        self._reference_check, self._block_projector = reference_check, block_projector
        self._retrieval_runtime = retrieval_runtime
        self._session_cache = session_cache
        self._answer_preview = answer_preview
        self._planning_cards = planning_cards
        self._planning_references = planning_references
        self._contexts = ContextReadService(
            actors=actors,
            projects=ProjectService(SqlAlchemyProjectTransactionFactory(sessions)),
            cursor_key=token_bytes(32),
        )

    async def execute_job(self, *, job: AssistantJob, actor: AuthenticatedActor) -> None:
        if (actor.organization_id, actor.membership_id) != (
            job.organization_id,
            job.requester_membership_id,
        ):
            raise SessionError("SESSION_NOT_FOUND")
        async with self._transactions(actor) as transaction:
            await transaction.repository.assert_job_claim(job=job)
            execution = await transaction.repository.get_job_run_and_turn(actor=actor, job=job)
        if execution is None:
            raise SessionError("SESSION_NOT_FOUND")
        run, turn = execution
        raw = run.execution_plan.get("driver_pin")
        if raw is None:
            if (
                self._legacy is None
                or job.job_type != "assistant.turn.execute"
                or run.orchestrator_version.startswith("2.")
            ):
                raise SessionError("DRIVER_PIN_REQUIRED")
            if self._planning_cards and await self._planning_cards.execute_job(
                actor=actor, turn=turn, job=job
            ):
                return
            await self._legacy.execute_job(job=job, actor=actor)
            return
        if run.status.is_terminal:
            return
        saved = PinnedDriver.from_saved(raw)
        if saved.skill_release is not None:
            await approved_release(saved.skill_release.release_id).require_current(
                actor, self._skill_policy
            )
        pin = self._admission.resolve_saved(saved)
        if pin.skill_release is not None:
            if self._specialists is None:
                raise SessionError("DRIVER_PIN_MISMATCH")
            try:
                expected = release_pin(pin.skill_release.release_id)
                work = self._specialists.resolve(AgentId.WORK_INTELLIGENCE, expected.version)
            except AgentRegistryError:
                raise SessionError("DRIVER_PIN_MISMATCH") from None
            if work.fingerprint != expected.fingerprint:
                raise SessionError("DRIVER_PIN_MISMATCH")
        if (run.orchestrator_version, run.orchestrator_fingerprint) != (
            pin.agent_version,
            pin.manifest_fingerprint,
        ):
            raise SessionError("DRIVER_PIN_MISMATCH")
        if self._planning_cards and await self._planning_cards.execute_job(
            actor=actor, turn=turn, job=job
        ):
            return
        await self._execute_candidate(job, actor, turn, pin)

    async def _execute_candidate(
        self,
        job: AssistantJob,
        actor: AuthenticatedActor,
        turn: AssistantTurn,
        pin: PinnedDriver,
    ) -> None:
        if job.locked_by is None:
            raise SessionError("LEASE_LOST")
        scope = RunScope(
            organization_id=job.organization_id,
            membership_id=actor.membership_id,
            conversation_id=job.conversation_id,
            turn_id=job.turn_id,
            orchestration_run_id=job.orchestration_run_id,
        )
        async with self._transactions(actor) as transaction:
            await transaction.repository.assert_job_claim(job=job)
            inbound = await PostgreSQLContinuations(transaction.session).load_user_choice(
                actor, job
            )
            wake = (
                await PostgreSQLContinuations(transaction.session).load_wake(actor, job)
                if job.job_type == "assistant.turn.resume"
                else None
            )
            await transaction.repository.begin_orchestration(job=job)
            await transaction.commit()
        artifacts = self._admission.artifacts_for(pin)
        recorder = PostgreSQLExecutionRecorder(
            transaction_factory=self._transactions,
            registry=self._specialists or artifacts.registry,
            job=job,
            actor=actor,
            activation=self._activation,
            candidate=artifacts.agent,
            block_projector=self._block_projector,
            retrieval_replay_validator=self._retrieval_runtime,
            skill_release=pin.skill_release,
        )
        root_id = await recorder.ensure_orchestrator_run()
        observed = _CanonicalExploration(scope)
        objective = uuid5(NAMESPACE_URL, f"candidate-objective:{scope.turn_id}")
        projector = ExplorationProjector(
            scope=scope,
            objective_ref=objective,
            sources=observed,
            tool_pins=pin.tool_versions,
        )
        log = PostgreSQLToolLoopRecorder(
            service=SessionService(
                PostgreSQLSessionTransactionFactory(self._sessions), self._session_cache
            ),
            actor=actor,
        )
        capabilities = frozenset(p.reference for p in pin.tool_versions)

        async def verify_reference(actor: AuthenticatedActor, ref: ContextReference) -> bool:
            if ref.resource_type == "WEB_SOURCE_SNAPSHOT":
                return (
                    self._retrieval_runtime is not None
                    and await self._retrieval_runtime.verify_reference(actor, ref, job)
                )
            if ref.resource_type in PlanningReferences.RESOURCE_TYPES:
                return (
                    self._planning_references is not None
                    and await self._planning_references.verify(actor, turn.id, ref)
                )
            return self._reference_check is not None and await self._reference_check(actor, ref)

        access = CandidateAccess(
            facts=CatalogAccess(
                scope=scope,
                role=actor.role.value,
                enabled=True,
                permission_revision=f"candidate-v2:{actor.role.value}",
                activation_revision=pin.manifest_fingerprint,
                allowed_tools=capabilities,
                active_tools=capabilities,
                allowed_skills=frozenset(p.reference for p in pin.skill_versions),
            ),
            actor=actor,
            job=job,
            transactions=self._transactions,
            contexts=self._contexts,
            model_ref=pin.model_ref,
            reference_check=verify_reference,
            task_reference_check=self._task_reference_check,
            risk_reference_check=self._risk_reference_check,
            journal=log,
            specialist_pins=pin.specialist_versions,
            skill_release=pin.skill_release,
            skill_policy=self._skill_policy,
        )
        catalog = ToolCatalog(
            agent=artifacts.agent,
            tools=artifacts.tools,
            access=access,
            readiness=access,
        )
        loader = SkillLoader(
            skills=artifacts.skills,
            resources=ApprovedPackageResources(
                {"explore_work_context@1": _SKILL_PACKAGE},
            ),
            catalog=catalog,
            model_ref=pin.model_ref,
        )
        contexts = ContextToolBackend(
            actor=actor,
            scope=scope,
            objective_ref=objective,
            service=self._contexts,
            tool_registry=artifacts.tools,
        )
        specialized = (
            await self._backend_factory(
                actor, scope, job, recorder, root_id, access, projector, turn.locale
            )
            if self._backend_factory
            else CandidateBackends({})
        )
        backends: dict[str, RecoverableToolBackend] = {
            "explore_projects@1": contexts,
            "read_project_context@1": contexts,
            "read_actor_context@1": contexts,
            "load_skill@1": SkillLoaderBackend(loader),
            **specialized.backends,
        }
        if specialized.specialists is not None:
            backends[CAPABILITIES_TOOL] = AgentCapabilitiesBackend(specialized.specialists)
        catalog.readiness = _AvailableBackends(access, frozenset(backends))
        lease, checkpoint = await self._prepare_history(
            scope, log, catalog, job, pin, turn.objective
        )
        if (
            wake is None
            and checkpoint.pending_wait is not None
            and checkpoint.pending_wait.kind == "WORKFLOW_RESULT"
        ):
            async with self._transactions(actor) as transaction:
                await transaction.repository.assert_job_claim(job=job)
                if pin.skill_release is not None:
                    policy = await read_snapshot(transaction.session, actor, lock=True)
                    pin.skill_release.check_policy(actor, policy)
                await PostgreSQLContinuations(transaction.session).open_wait(
                    actor, WaitDraft(reference=checkpoint.pending_wait, lease=lease)
                )
                await transaction.commit()
            return
        if inbound is not None:
            imported = await self._import_choice(scope, log, lease, inbound, access, pin)
            if specialized.observe is not None:
                specialized.observe((imported,))
        else:
            seeded: tuple[ContextReference, ...] = ()
            if self._planning_references is not None and any(
                verify.reference == AgentId.PLANNING.value
                and verify.version in ADAPTIVE_PLANNING_MANIFESTS
                for verify in pin.specialist_versions
            ):
                seeded = await self._planning_references.from_conversation(actor, turn)
            # Older interrupted runs may have recorded assignment references here.
            if seeded or job.attempt_count > 1 or wake is not None:
                imported_refs = await self._persist_active_refs(scope, log, lease, access, seeded)
                if specialized.observe is not None:
                    specialized.observe(imported_refs)
        if wake is not None and wake.wait.reference.scope != scope:
            await self._import_wake(scope, log, lease, wake)
        preview_port = self._answer_preview if job.job_type == "assistant.turn.execute" else None
        preview_factory: Callable[[], AnswerPreviewSink] | None = None
        # Trial answers must pass the publication check before any text leaves the worker.
        if preview_port is not None and pin.skill_release is None:
            preview_factory = partial(BufferedAnswerPreview, preview_port, lease)

        budget = PostgreSQLRunBudget(self._sessions, actor)
        deferred_interval: BudgetReceipt | None = None

        def defer_interval(receipt: BudgetReceipt) -> None:
            nonlocal deferred_interval
            deferred_interval = receipt

        pinned_pairs = filter_pinned_pairs(
            PAIR_VERSIONS.get(pin.prompt_version, frozenset()),
            {(item.reference, item.version) for item in pin.specialist_versions},
        )
        live_version = self._admission.parallel_version(actor.organization_id)
        live_pairs = PAIR_VERSIONS.get(live_version or "", frozenset())
        orchestrator = OrchestratorRunner(
            request_budget=await self._admission.request_budget(pin, self._gateway),
            overflow_prompt_size=(
                self._gateway.prompt_bytes
                if pin.context_recovery and isinstance(self._gateway, ChatCompletionsToolGateway)
                else None
            ),
            gateway=_CandidateGateway(_AuthorizedGateway(self._gateway, access, scope)),
            catalog=catalog,
            pipeline=ToolPipeline(
                parallel_pairs=pinned_pairs & live_pairs,
                grouped_sequential=self._admission.grouped_sequential(actor.organization_id),
                recovery_pairs=pinned_pairs,
                store=log,
                policy=access,
                backends=backends,
                limits=checkpoint.limits,
            ),
            store=log,
            history=SessionHistory(log),
            history_sink=recorder.observe_history,
            access=access,
            budget=budget,
            model_ref=pin.model_ref,
            skill_loader=loader,
            projector=projector,
            observation_sink=observed.observations,
            driver_version=pin.driver_version,
            prompt_version=pin.prompt_version,
            allow_task_layout=specialized.allow_task_layout,
            delegate_specialists=specialized.specialists,
            evidence_sink=specialized.observe,
            prior_read_sink=specialized.prior_reads,
            allow_evidence_sets=any(
                item.reference == AgentId.WORK_INTELLIGENCE.value
                and item.version == GOAL_WORK_VERSION
                for item in pin.specialist_versions
            ),
            preview_factory=preview_factory,
            retrieval_projection=(
                _CandidateRetrievalProjection(actor, recorder, self._block_projector)
                if self._retrieval_runtime is not None and self._block_projector is not None
                else None
            ),
        )
        recovered = (
            await self._recover_publication(actor, scope, log, lease, checkpoint, access)
            if job.attempt_count > 1
            else None
        )
        proposal = (
            wake.proposal if wake is not None and wake.wait.reference.scope == scope else None
        )
        planning_block = (
            wake.planning_block if wake is not None and wake.wait.reference.scope == scope else None
        )
        if planning_block is not None:
            assert wake is not None
            await access.ensure_authorized(scope)
            input_wait = None
            if planning_block.kind == "question":
                source = wake.wait.reference
                version = planning_block.response_context.get("workflow_run_version")
                if source.resource_id is None or type(version) is not int or version < 1:
                    raise SessionError("CONTINUATION_OUTCOME_STALE")
                input_wait = WaitReference(
                    wait_id=uuid5(source.source_invocation_id, f"planning-input:{version}"),
                    scope=scope,
                    kind="USER_INPUT",
                    source_invocation_id=source.source_invocation_id,
                    resource_id=source.resource_id,
                    resource_version=version,
                )
                await self._replace_workflow_wait(scope, log, lease, checkpoint, source, input_wait)
            result = PublishedResponse(
                output=OrchestratorOutputV2(
                    status=(
                        OrchestratorStatus.AWAITING_INPUT
                        if planning_block.kind == "question"
                        else OrchestratorStatus.COMPLETED
                    ),
                    blocks=(planning_block,),
                    stop_reason=(
                        "PLANNING_GOAL_NEEDS_INPUT"
                        if planning_block.kind == "question"
                        else "DRAFT_AVAILABLE"
                    ),
                ),
                wait_ref=input_wait,
            )
        elif recovered is not None:
            result = recovered
        elif wake is not None and proposal is not None:
            await access.ensure_authorized(scope)
            result = await self._publish_proposal_wait(
                scope, log, lease, checkpoint, wake, turn.locale
            )
        elif wake is not None and wake.outcome == "REJECTED":
            text = "Đề xuất đã bị từ chối." if turn.locale == "vi" else "The proposal was rejected."
            result = PublishedResponse(
                output=OrchestratorOutputV2(
                    status=OrchestratorStatus.COMPLETED,
                    blocks=(TextResponseBlock(text=text),),
                    stop_reason="PROPOSAL_REJECTED",
                )
            )
        else:
            async with self._transactions(actor) as transaction:
                prior_turns = await PostgreSQLSessionRepository(transaction.session).prior_turns(
                    scope,
                    before_message_id=turn.user_message_id,
                )
            with retrieval_job_scope(job), report_chat_job_scope(job):
                async with asyncio.TaskGroup() as tasks:
                    heartbeat = tasks.create_task(self._renew(job, actor, lease))
                    try:
                        result = await orchestrator.run_segment(
                            OrchestratorInput(
                                orchestration_run_id=scope.orchestration_run_id,
                                conversation_id=scope.conversation_id,
                                turn_id=scope.turn_id,
                                message=turn.objective,
                                locale=turn.locale,
                                actor=ActorReference(
                                    organization_id=scope.organization_id,
                                    membership_id=scope.membership_id,
                                ),
                                active_context=ActiveConversationContext(recent_messages=()),
                            ),
                            scope=scope,
                            prior_turns=prior_turns,
                            checkpoint=checkpoint,
                            lease=lease,
                            resume_wait=(
                                wake.wait.reference
                                if wake is not None
                                and wake.wait.reference.scope == scope
                                and wake.wait.reference.kind != "USER_INPUT"
                                else None
                            ),
                            interval_id=assistant_job_interval(job.id),
                            settle_failure_on_publication=defer_interval,
                        )
                    finally:
                        heartbeat.cancel()
        workflow_result = proposal is not None or planning_block is not None
        if isinstance(result, PublishedResponse):
            message_kind = "result"
            blocks = await self._public_blocks(actor, result)
        else:
            message_kind = "progress"
            blocks = (result.progress_note.model_dump(mode="json"),) if result.progress_note else ()
        if pin.skill_release is not None:
            await access.ensure_authorized(scope)
        async with self._transactions(actor) as transaction:
            if wake is not None and workflow_result:
                workflow_id = proposal.workflow_id if proposal else wake.wait.reference.resource_id
                if workflow_id is None:
                    raise SessionError("CONTINUATION_OUTCOME_STALE")
                await lock_planning_workflow(
                    transaction.session, actor.organization_id, workflow_id
                )
            await transaction.repository.assert_job_claim(job=job)
            if pin.skill_release is not None:
                policy = await read_snapshot(transaction.session, actor, lock=True)
                pin.skill_release.check_policy(actor, policy)
            if workflow_result and isinstance(result, PublishedResponse):
                current = await PostgreSQLContinuations(transaction.session).load_wake(actor, job)
                if current != wake:
                    raise SessionError("CONTINUATION_OUTCOME_STALE")
            if deferred_interval is not None:
                await budget.settle_failed_projection(transaction.session, scope, deferred_interval)
            # The root receipt, including a failed projection, commits with the message.
            if isinstance(result, PublishedResponse):
                await recorder.record_orchestrator_output(
                    transaction.repository,
                    root_id,
                    result.output,
                    {**result.output.model_dump(mode="json"), "blocks": list(blocks)},
                )
            if blocks:
                await transaction.repository.append_assistant_blocks(
                    job=job,
                    blocks=blocks,
                    dedupe_key=f"candidate:{job.id}:{message_kind}",
                )
            if result.wait_ref is not None:
                await PostgreSQLContinuations(transaction.session).open_wait(
                    actor,
                    WaitDraft(reference=result.wait_ref, lease=lease),
                )
            else:
                await transaction.repository.close_job_wait(job=job)
                await transaction.repository.finish_orchestration(
                    job=job,
                    status=result.output.status.value,
                    stop_reason=result.output.stop_reason,
                    safe_error_code=(
                        "ORCHESTRATOR_MANUAL_FALLBACK"
                        if result.output.status.value == "FAILED"
                        else None
                    ),
                )
            await transaction.commit()

    async def _publish_proposal_wait(
        self,
        scope: RunScope,
        log: PostgreSQLToolLoopRecorder,
        lease: RunLease,
        checkpoint: ToolLoopCheckpoint,
        wake: WakeReceipt,
        locale: Literal["vi", "en"],
    ) -> PublishedResponse:
        proposal = wake.proposal
        assert proposal is not None
        source = wake.wait.reference
        wait = WaitReference(
            wait_id=uuid5(
                source.source_invocation_id,
                f"decision:{proposal.proposal_id}:{proposal.proposal_version}",
            ),
            scope=scope,
            kind="HUMAN_DECISION",
            source_invocation_id=source.source_invocation_id,
            resource_id=proposal.proposal_id,
            resource_version=proposal.proposal_version,
        )
        await self._replace_workflow_wait(scope, log, lease, checkpoint, source, wait)
        message = (
            "Đề xuất đã sẵn sàng và đang chờ phê duyệt của Manager."
            if locale == "vi"
            else "A proposal is ready and awaiting Manager approval."
        )
        return PublishedResponse(
            output=OrchestratorOutputV2(
                status=OrchestratorStatus.AWAITING_HUMAN,
                blocks=(
                    TextResponseBlock(text=message),
                    ProposalResponseBlock(
                        workflow_run_id=proposal.workflow_id,
                        proposal_id=proposal.proposal_id,
                        proposal_version=proposal.proposal_version,
                        approval_id=proposal.approval_id,
                    ),
                ),
                stop_reason="AWAITING_HUMAN_DECISION",
            ),
            wait_ref=wait,
        )

    @staticmethod
    async def _replace_workflow_wait(
        scope: RunScope,
        log: PostgreSQLToolLoopRecorder,
        lease: RunLease,
        checkpoint: ToolLoopCheckpoint,
        source: WaitReference,
        wait: WaitReference,
    ) -> None:
        receipt = await log.get_invocation(scope, source.source_invocation_id)
        if (
            receipt is None
            or receipt.settlement is None
            or receipt.settlement.wait_ref not in (source, wait)
        ):
            raise SessionError("CONTINUATION_WAIT_MISMATCH")
        if receipt.settlement.wait_ref == source:
            await log.settle_invocation(
                scope, receipt, SettledInvocation(status="DEFERRED", wait_ref=wait), lease=lease
            )
        records = await log.read(scope, after_sequence=checkpoint.sequence)
        if records:
            checkpoint = checkpoint.model_copy(
                update={"sequence": records[-1].sequence, "pending_wait": wait}
            )
            await log.checkpoint(scope, checkpoint, lease=lease)
        elif checkpoint.pending_wait != wait:
            raise SessionError("CONTINUATION_WAIT_MISMATCH")

    async def _recover_publication(
        self,
        actor: AuthenticatedActor,
        scope: RunScope,
        log: PostgreSQLToolLoopRecorder,
        lease: RunLease,
        checkpoint: ToolLoopCheckpoint,
        access: CandidateAccess,
    ) -> PublishedResponse | None:
        records = await log.read(scope, after_sequence=max(0, checkpoint.sequence - 1))
        if not records:
            return None
        record = records[-1]
        payload_ref = record.payload_ref
        if (
            record.kind != "turn.completed"
            or record.correlation_id != lease.job_id
            or payload_ref is None
        ):
            return None
        message = MessagePayload.model_validate(await log.get_payload(scope, payload_ref))
        if message.role != "assistant" or message.verified_publication is None:
            raise SessionError("PUBLICATION_RECEIPT_INVALID")
        await access.assert_refs(scope, (*message.references, *message.inherited_references))
        publication = message.verified_publication
        output = publication.get("output")
        blocks = output.get("blocks") if isinstance(output, dict) else None
        if (
            self._block_projector is not None
            and isinstance(output, dict)
            and isinstance(blocks, list)
        ):
            output["blocks"] = [
                await self._block_projector.recover_retrieval_answer(actor, block)
                if isinstance(block, dict)
                and block.get("kind") == "retrieval_answer"
                and "source_refs" in block
                else block
                for block in blocks
            ]
        result = PublishedResponse.model_validate(publication)
        if result.wait_ref is not None and result.wait_ref.scope != scope:
            raise SessionError("PUBLICATION_RECEIPT_INVALID")
        if record.sequence > checkpoint.sequence:
            await log.checkpoint(
                scope,
                checkpoint.model_copy(
                    update={
                        "sequence": record.sequence,
                        "pending_wait": result.wait_ref,
                        "payload_refs": (*checkpoint.payload_refs, payload_ref),
                    }
                ),
                lease=lease,
            )
        return result

    async def _renew(self, job: AssistantJob, actor: AuthenticatedActor, lease: RunLease) -> None:
        scope = session_scope(lease.scope)
        while True:
            await asyncio.sleep(max(1, self._lease_seconds / 3))
            async with self._transactions(actor) as transaction:
                journal = PostgreSQLSessionRepository(transaction.session)
                state = await SessionService.locked(journal, scope, session_lease(lease))
                await transaction.repository.assert_job_claim(job=job)
                expires = await journal.now() + timedelta(seconds=self._lease_seconds)
                await transaction.session.execute(
                    update(AssistantJobModel)
                    .where(
                        AssistantJobModel.organization_id == job.organization_id,
                        AssistantJobModel.id == job.id,
                    )
                    .values(lease_until=expires)
                )
                await journal.save_state(
                    replace(state, lease=replace(session_lease(lease), expires_at=expires))
                )
                await transaction.commit()

    async def _import_choice(
        self,
        scope: RunScope,
        log: PostgreSQLToolLoopRecorder,
        lease: RunLease,
        value: ResolvedContextBinding,
        access: CandidateAccess,
        pin: PinnedDriver,
    ) -> ContextReference:
        if (
            value.source_tool_pin not in pin.tool_versions
            or value.actor_revision != access.current(scope).permission_revision
            or value.policy_revision != access.current(scope).permission_revision
        ):
            raise SessionError("CONTINUATION_CONTEXT_REFRESH_REQUIRED")
        # Compare only stable authority fields. Observed time is tied to the
        # accepted original invocation, not to the model's new turn.
        records = await log.read(scope, after_sequence=0)
        ref = ContextReference(
            reference_id=value.selected_ref_id,
            organization_id=scope.organization_id,
            resource_type="project",
            resource_id=value.resource_id,
            version=value.resource_version,
            fingerprint=value.resource_fingerprint,
            observed_at=records[0].occurred_at,
        )
        await access.assert_refs(scope, (ref,))
        event_id = uuid5(value.source_invocation_id, f"context-choice:{scope.turn_id}")
        if not any(event.event_id == event_id for event in records):
            payload = await log.put_payload(
                scope,
                ContextPayload(
                    content={
                        "verified_project_reference": str(ref.reference_id),
                        "resource_version": ref.version,
                    },
                    references=(ref,),
                ).model_dump(mode="json"),
                classification="RAW_CONTEXT",
                kind="CONTEXT",
                lease=lease,
            )
            await log.append(
                scope,
                EventDraft(
                    event_id=event_id,
                    kind="context.selected",
                    payload_ref=payload,
                ),
                expected_sequence=records[-1].sequence,
                lease=lease,
            )
        return ref

    async def _persist_active_refs(
        self,
        scope: RunScope,
        log: PostgreSQLToolLoopRecorder,
        lease: RunLease,
        access: CandidateAccess,
        refs: tuple[ContextReference, ...],
    ) -> tuple[ContextReference, ...]:
        records = await log.read(scope, after_sequence=0)
        event_id = uuid5(scope.orchestration_run_id, "verified-active-context")
        previous = next((event for event in records if event.event_id == event_id), None)
        if previous is None and not refs:
            return ()
        if previous is not None:
            if previous.payload_ref is None:
                raise SessionError("HISTORY_INVALID")
            payload = ContextPayload.model_validate(
                await log.get_payload(scope, previous.payload_ref)
            )
            values = payload.references
        else:
            values = tuple(
                ref.model_copy(update={"observed_at": records[0].occurred_at}) for ref in refs
            )
        await access.assert_refs(scope, values)
        if previous is None:
            payload_ref = await log.put_payload(
                scope,
                ContextPayload(
                    content={
                        "verified_context_reference_ids": [str(ref.reference_id) for ref in values]
                    },
                    references=values,
                ).model_dump(mode="json"),
                classification="RAW_CONTEXT",
                kind="CONTEXT",
                lease=lease,
            )
            await log.append(
                scope,
                EventDraft(event_id=event_id, kind="context.selected", payload_ref=payload_ref),
                expected_sequence=records[-1].sequence,
                lease=lease,
            )
        return values

    async def _import_wake(
        self,
        scope: RunScope,
        log: PostgreSQLToolLoopRecorder,
        lease: RunLease,
        wake: WakeReceipt,
    ) -> None:
        event_id = uuid5(wake.wait.reference.wait_id, f"import:{scope.orchestration_run_id}")
        records = await log.read(scope, after_sequence=0)
        if any(record.event_id == event_id for record in records):
            return
        payload = await log.put_payload(
            scope,
            MessagePayload(
                role="user",
                text=f"Verified backend continuation outcome: {wake.outcome}.",
            ).model_dump(mode="json"),
            classification="RAW_CONTEXT",
            kind="CONTEXT",
            lease=lease,
        )
        await log.append(
            scope,
            EventDraft(
                event_id=event_id,
                kind="continuation.received",
                payload_ref=payload,
                correlation_id=wake.wait.reference.wait_id,
            ),
            expected_sequence=records[-1].sequence,
            lease=lease,
        )

    async def _public_blocks(
        self,
        actor: AuthenticatedActor,
        result: PublishedResponse,
    ) -> tuple[dict[str, object], ...]:
        blocks: tuple[dict[str, object], ...] = tuple(
            block.model_dump(mode="json") for block in result.output.blocks
        )
        if self._block_projector is not None:
            return tuple(await self._block_projector.prepare_for_storage(actor, blocks))
        return blocks

    def _run_limits(self, pin: PinnedDriver) -> ToolLoopLimits:
        limits = self._artifacts.agent.manifest.runtime.limits
        if pin.skill_release and pin.skill_release.release_id == WORK_GOAL_RELEASE:
            return limits.model_copy(update={"total_tool_calls": 24})
        return limits

    async def _prepare_history(
        self,
        scope: RunScope,
        log: PostgreSQLToolLoopRecorder,
        catalog: ToolCatalog,
        job: AssistantJob,
        pin: PinnedDriver,
        message: str,
    ) -> tuple[RunLease, ToolLoopCheckpoint]:
        state = await log.load_checkpoint(scope)
        if state is None:
            admitted = catalog.prepare(scope, model_ref=pin.model_ref)
            state = ToolLoopCheckpoint(
                scope=scope,
                driver_version=pin.driver_version,
                prompt_version=pin.prompt_version,
                catalog_fingerprint=admitted.fingerprint,
                agent_version=pin.agent_version,
                manifest_fingerprint=pin.manifest_fingerprint,
                model_ref=pin.model_ref,
                tool_versions=pin.tool_versions,
                limits=self._run_limits(pin),
            )
            admitted.close()
            await log.initialize(scope, state)
        if job.locked_by is None:
            raise SessionError("LEASE_LOST")
        lease = await log.claim(
            scope,
            job_id=job.id,
            worker_id=job.locked_by,
            lease_seconds=self._lease_seconds,
            job_attempt=job.attempt_count,
        )
        if state.objective_ref is None:
            records = await log.read(scope, after_sequence=0)
            if records:
                if (
                    len(records) != 1
                    or records[0].kind != "turn.started"
                    or records[0].payload_ref is None
                ):
                    raise SessionError("HISTORY_INVALID")
                event = records[0]
                payload = event.payload_ref
            else:
                payload = await log.put_payload(
                    scope,
                    MessagePayload(role="user", text=message).model_dump(mode="json"),
                    classification="RAW_CONTEXT",
                    kind="OBJECTIVE",
                    lease=lease,
                )
                event = await log.append(
                    scope,
                    EventDraft(
                        event_id=uuid5(scope.orchestration_run_id, f"turn.started:{scope.turn_id}"),
                        kind="turn.started",
                        payload_ref=payload,
                    ),
                    expected_sequence=0,
                    lease=lease,
                )
            state = state.model_copy(
                update={
                    "sequence": event.sequence,
                    "objective_ref": payload,
                    "payload_refs": (payload,),
                }
            )
            await log.checkpoint(scope, state, lease=lease)
        return lease, state


@dataclass(frozen=True, slots=True)
class _AvailableBackends:
    access: CandidateAccess
    references: frozenset[str]

    def available(self, scope: RunScope, reference: str, model_ref: str) -> bool:
        return reference in self.references and self.access.available(scope, reference, model_ref)
