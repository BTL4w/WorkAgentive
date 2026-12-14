"""Validated exact-version Agent registry."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from pydantic import BaseModel

from work_management_ai.runtime.activation import ActivationContext, capability_enabled
from work_management_ai.runtime.contracts import AgentId, RiskLevel
from work_management_ai.runtime.manifests import (
    AnyAgentManifest,
    GoalDirectedAgentManifest,
    SkillManifestV2,
    ToolLoopAgentManifest,
    canonical_manifest_fingerprint,
    load_agent_manifest_resource,
    load_yaml_resource,
    resolve_contract,
)
from work_management_ai.runtime.skill_registry import (
    RegisteredSkill,
    SkillRegistry,
    SkillRegistryError,
)
from work_management_ai.runtime.tool_loop_contracts import VersionPin
from work_management_ai.runtime.tool_registry import (
    RegisteredTool,
    ToolRegistry,
    ToolRegistryError,
)


class AgentRegistryError(ValueError):
    pass


type CandidateEvaluator = Callable[[], Awaitable[object]]


DEFAULT_AGENT_EVALUATOR_IDS = frozenset(
    {
        "orchestrator_plan@1",
        "reporting_numeric@1",
        "reporting_grounding@1",
        "risk_grounding@1",
        "daily_update_grounding@1",
        "work_grounding@1",
        "retrieve_grounding@1",
        "planning_schema@1",
        "planning_invariants@1",
        "planning_grounding@1",
        "assignment_explanation@1",
        "assignment_policy@1",
    }
)

_RISK_ORDER = {
    RiskLevel.READ_ONLY: 0,
    RiskLevel.PROPOSAL_ONLY: 1,
    RiskLevel.EXPLICIT_WRITE: 2,
}


@dataclass(frozen=True, slots=True)
class RegisteredAgent:
    manifest: AnyAgentManifest
    fingerprint: str


class AgentRegistry:
    def __init__(
        self,
        *,
        skill_registry: SkillRegistry,
        tool_registry: ToolRegistry,
        evaluator_ids: frozenset[str],
        evaluator_bindings: Mapping[str, CandidateEvaluator] | None = None,
    ) -> None:
        self._skill_registry = skill_registry
        self._tool_registry = tool_registry
        self._evaluator_ids = evaluator_ids
        self._evaluator_bindings = dict(evaluator_bindings or {})
        self._entries: dict[tuple[AgentId, str], RegisteredAgent] = {}
        self._tool_loop_entries: dict[str, RegisteredToolLoopAgent] = {}

    def register_resource(self, package: str, resource: str) -> RegisteredAgent:
        manifest = load_agent_manifest_resource(package, resource)
        for contract_path in (
            manifest.contracts.input,
            manifest.contracts.output,
            manifest.contracts.handoff,
        ):
            try:
                resolve_contract(contract_path)
            except (AttributeError, ImportError, ValueError) as exc:
                raise AgentRegistryError("AGENT_CONTRACT_INVALID") from exc
        skills: list[RegisteredSkill] = []
        for reference in manifest.allowed_skills:
            try:
                skill = self._skill_registry.resolve(reference)
            except SkillRegistryError as exc:
                raise AgentRegistryError("AGENT_SKILL_NOT_REGISTERED") from exc
            skills.append(skill)
        tools: list[RegisteredTool] = []
        for reference in manifest.allowed_tools:
            try:
                tool = self._tool_registry.resolve(reference)
            except ToolRegistryError as exc:
                raise AgentRegistryError("AGENT_TOOL_NOT_REGISTERED") from exc
            tools.append(tool)
        if any(reference not in self._evaluator_ids for reference in manifest.evaluators):
            raise AgentRegistryError("AGENT_EVALUATOR_NOT_REGISTERED")
        if (
            manifest.permissions.risk_ceiling is RiskLevel.READ_ONLY
            and manifest.approval.produced_writes != "NEVER"
        ):
            raise AgentRegistryError("AGENT_WRITE_POLICY_INCOMPATIBLE")

        for skill in skills:
            if manifest.agent.id not in skill.manifest.runnable_by_agents:
                raise AgentRegistryError("AGENT_SKILL_PERMISSION_INCOMPATIBLE")
            if (
                _RISK_ORDER[skill.manifest.risk_level]
                > _RISK_ORDER[manifest.permissions.risk_ceiling]
            ):
                raise AgentRegistryError("AGENT_SKILL_RISK_INCOMPATIBLE")
            if not set(skill.manifest.allowed_tools).issubset(manifest.allowed_tools):
                raise AgentRegistryError("AGENT_SKILL_TOOL_INCOMPATIBLE")
            if any(evaluator not in self._evaluator_ids for evaluator in skill.manifest.evaluators):
                raise AgentRegistryError("AGENT_SKILL_EVALUATOR_NOT_REGISTERED")
        for tool in tools:
            if (
                _RISK_ORDER[tool.manifest.risk_level]
                > _RISK_ORDER[manifest.permissions.risk_ceiling]
            ):
                raise AgentRegistryError("AGENT_TOOL_RISK_INCOMPATIBLE")
            if tool.manifest.roles and not set(manifest.permissions.roles).issubset(
                tool.manifest.roles
            ):
                raise AgentRegistryError("AGENT_TOOL_ROLE_INCOMPATIBLE")

        key = (manifest.agent.id, manifest.agent.version)
        registered = RegisteredAgent(
            manifest=manifest,
            fingerprint=canonical_manifest_fingerprint(manifest),
        )
        existing = self._entries.get(key)
        if existing is not None and existing != registered:
            raise AgentRegistryError("AGENT_VERSION_ALREADY_REGISTERED")
        self._entries[key] = registered
        return registered

    def resolve(
        self,
        agent_id: AgentId,
        version: str,
        *,
        activation: ActivationContext | None = None,
    ) -> RegisteredAgent:
        registered = self._entries.get((agent_id, version))
        if registered is None:
            raise AgentRegistryError("AGENT_VERSION_NOT_REGISTERED")
        if agent_id is AgentId.RETRIEVE and not all(
            capability_enabled(capability, activation)
            for capability in registered.manifest.capabilities
        ):
            raise AgentRegistryError("AGENT_CAPABILITY_INACTIVE")
        return registered

    def register_tool_loop_resource(self, package: str, resource: str) -> "RegisteredToolLoopAgent":
        return self.register_tool_loop(load_yaml_resource(package, resource, ToolLoopAgentManifest))

    def resolve_candidate_evaluator(self, reference: str) -> CandidateEvaluator:
        evaluator = self._evaluator_bindings.get(reference)
        if evaluator is None or not callable(evaluator):
            raise AgentRegistryError("AGENT_EVALUATOR_NOT_REGISTERED")
        return evaluator

    def register_tool_loop(self, manifest: ToolLoopAgentManifest) -> "RegisteredToolLoopAgent":
        manifest = ToolLoopAgentManifest.model_validate(manifest.model_dump())
        for path in (
            manifest.contracts.input,
            manifest.contracts.output,
            manifest.contracts.handoff,
        ):
            try:
                contract = resolve_contract(path)
                if not isinstance(contract, type) or not issubclass(contract, BaseModel):
                    raise ValueError("AGENT_CONTRACT_INVALID")
            except (AttributeError, ImportError, ValueError):
                raise AgentRegistryError("AGENT_CONTRACT_INVALID") from None
        for ref in manifest.allowed_tools:
            try:
                tool = self._tool_registry.resolve(ref)
            except ToolRegistryError:
                raise AgentRegistryError("AGENT_TOOL_NOT_REGISTERED") from None
            if (
                _RISK_ORDER[tool.manifest.risk_level]
                > _RISK_ORDER[manifest.permissions.risk_ceiling]
            ):
                raise AgentRegistryError("AGENT_TOOL_RISK_INCOMPATIBLE")
            if tool.manifest.roles and not set(manifest.permissions.roles).intersection(
                tool.manifest.roles
            ):
                raise AgentRegistryError("AGENT_TOOL_ROLE_INCOMPATIBLE")
        try:
            tool_pins = tuple(
                definition.pin
                for definition in self._tool_registry.candidate_definitions(manifest.allowed_tools)
            )
        except ToolRegistryError:
            raise AgentRegistryError("AGENT_TOOL_DECLARATION_INVALID") from None
        skill_pins: list[VersionPin] = []
        for ref in manifest.allowed_skills:
            try:
                skill = self._skill_registry.resolve(ref)
            except SkillRegistryError:
                raise AgentRegistryError("AGENT_SKILL_NOT_REGISTERED") from None
            skill_pins.append(
                VersionPin(
                    reference=ref, version=skill.manifest.version, fingerprint=skill.fingerprint
                )
            )
            if not isinstance(skill.manifest, SkillManifestV2):
                raise AgentRegistryError("AGENT_SKILL_SCHEMA_INCOMPATIBLE")
            if manifest.agent.id not in skill.manifest.runnable_by_agents:
                raise AgentRegistryError("AGENT_SKILL_PERMISSION_INCOMPATIBLE")
            if (
                _RISK_ORDER[skill.manifest.risk_level]
                > _RISK_ORDER[manifest.permissions.risk_ceiling]
            ):
                raise AgentRegistryError("AGENT_SKILL_RISK_INCOMPATIBLE")
            if not set(skill.manifest.allowed_tools).issubset(manifest.allowed_tools):
                raise AgentRegistryError("AGENT_SKILL_TOOL_INCOMPATIBLE")
            for evaluator in skill.manifest.evaluators:
                try:
                    self.resolve_candidate_evaluator(evaluator)
                except AgentRegistryError:
                    raise AgentRegistryError("AGENT_SKILL_EVALUATOR_NOT_REGISTERED") from None
        for evaluator in manifest.evaluators:
            self.resolve_candidate_evaluator(evaluator)
        result = RegisteredToolLoopAgent(
            manifest, canonical_manifest_fingerprint(manifest), tuple(skill_pins), tool_pins
        )
        prior = self._tool_loop_entries.get(manifest.agent.version)
        if prior is not None and prior != result:
            raise AgentRegistryError("AGENT_VERSION_ALREADY_REGISTERED")
        self._tool_loop_entries[manifest.agent.version] = result
        return result

    def resolve_tool_loop(
        self, version: str, *, enabled: bool = False
    ) -> "RegisteredToolLoopAgent":
        result = self._tool_loop_entries.get(version)
        if result is None:
            raise AgentRegistryError("AGENT_VERSION_NOT_REGISTERED")
        if enabled is not True:
            raise AgentRegistryError("AGENT_TOOL_LOOP_INACTIVE")
        return result

    def specialist_pins(
        self,
        *,
        goal_directed: bool = False,
        versions: Mapping[AgentId, str] | None = None,
    ) -> tuple[VersionPin, ...]:
        """Snapshot the configured versions before opening a candidate run."""
        selected = versions or {}
        pins: dict[AgentId, VersionPin] = {}
        for (agent_id, version), entry in self._entries.items():
            if agent_id is AgentId.ORCHESTRATOR or (
                isinstance(entry.manifest, GoalDirectedAgentManifest) != goal_directed
            ):
                continue
            if agent_id in selected and selected[agent_id] != version:
                continue
            if agent_id in pins:
                raise AgentRegistryError("SPECIALIST_VERSION_SELECTION_REQUIRED")
            pins[agent_id] = VersionPin(
                reference=agent_id.value, version=version, fingerprint=entry.fingerprint
            )
        if selected.keys() - pins.keys():
            raise AgentRegistryError("AGENT_VERSION_NOT_REGISTERED")
        return tuple(pins[agent_id] for agent_id in sorted(pins))

    def planning_catalog(
        self,
        *,
        role: str,
        activation: ActivationContext | None = None,
    ) -> tuple[dict[str, object], ...]:
        """Return model context only; registry resolution remains authoritative."""
        catalog: list[dict[str, object]] = []
        for registered in self._entries.values():
            manifest = registered.manifest
            if (
                isinstance(manifest, GoalDirectedAgentManifest)
                or manifest.agent.id is AgentId.ORCHESTRATOR
                or role not in manifest.permissions.roles
            ):
                continue
            if manifest.agent.id is AgentId.RETRIEVE and not all(
                capability_enabled(capability, activation) for capability in manifest.capabilities
            ):
                continue
            catalog.append(
                {
                    "agent_id": manifest.agent.id.value,
                    "agent_version": manifest.agent.version,
                    "capabilities": list(manifest.capabilities),
                    "risk_ceiling": manifest.permissions.risk_ceiling.value,
                }
            )
        return tuple(sorted(catalog, key=lambda item: str(item["agent_id"])))


@dataclass(frozen=True, slots=True)
class RegisteredToolLoopAgent:
    manifest: ToolLoopAgentManifest
    fingerprint: str
    skill_pins: tuple[VersionPin, ...] = ()
    tool_pins: tuple[VersionPin, ...] = ()
