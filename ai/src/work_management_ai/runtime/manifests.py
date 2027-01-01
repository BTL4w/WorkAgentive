"""Strict manifest schemas and safe package-resource loading."""

import hashlib
import importlib
import json
import re
from importlib.resources import files
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from work_management_ai.agents.retrieve.versions import (
    RETRIEVE_TOOL_LOOP_MANIFESTS,
    retrieve_timeout_ceiling,
)
from work_management_ai.runtime.activation import WEB_CAPABILITIES, WEB_TOOLS
from work_management_ai.runtime.contracts import MAX_AGENT_INPUT_TOKENS, AgentId, RiskLevel
from work_management_ai.runtime.tool_loop_contracts import ToolLoopLimits

_SEMANTIC_VERSION = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_VERSIONED_REFERENCE = re.compile(r"^[a-z][a-z0-9_.-]*@(0|[1-9]\d*)$")
_CONTRACT_PATH = re.compile(
    r"^work_management_ai(?:\.[A-Za-z_][A-Za-z0-9_]*)+\.[A-Za-z_][A-Za-z0-9_]*$"
)


class _ManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _semantic_version(value: str) -> str:
    if _SEMANTIC_VERSION.fullmatch(value) is None:
        raise ValueError("version must be an exact semantic version")
    return value


def _contract_path(value: str) -> str:
    if _CONTRACT_PATH.fullmatch(value) is None:
        raise ValueError("contract path must be inside work_management_ai")
    return value


def _versioned_reference(value: str) -> str:
    if _VERSIONED_REFERENCE.fullmatch(value) is None:
        raise ValueError("reference must use name@major")
    return value


class AgentMetadata(_ManifestModel):
    id: AgentId
    name: str = Field(min_length=1, max_length=100)
    version: str
    owner: str = Field(min_length=1, max_length=100)
    # Existing manifests retain this metadata so persisted version pins still match.
    activation_phase: int | None = None

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        return _semantic_version(value)


class AgentContractManifest(_ManifestModel):
    input: str
    output: str
    handoff: str

    @field_validator("input", "output", "handoff")
    @classmethod
    def validate_contract_paths(cls, value: str) -> str:
        return _contract_path(value)


class AgentPermissionManifest(_ManifestModel):
    roles: tuple[Literal["ADMIN", "MANAGER", "EMPLOYEE"], ...] = Field(min_length=1)
    tenant_scope: Literal["actor_membership"]
    risk_ceiling: RiskLevel


class WorkReadPolicy(_ManifestModel):
    initial: int = Field(ge=1, le=20)
    parallel: int = Field(ge=1, le=4)
    stall_limit: int = Field(ge=1, le=5)
    verify_together: bool


class AgentRuntimeManifest(_ManifestModel):
    work_reads: WorkReadPolicy | None = Field(default=None, exclude_if=lambda value: value is None)
    max_model_attempts: int = Field(default=3, ge=0, le=7)
    # Pooled runs charge both directions and use max_output_tokens per request.
    max_total_tokens: int | None = Field(
        default=None, ge=1, le=512_000, exclude_if=lambda value: value is None
    )
    max_input_tokens: int = Field(default=24000, ge=0, le=MAX_AGENT_INPUT_TOKENS)
    max_output_tokens: int = Field(default=4000, ge=0, le=8000)
    workflow: str = Field(min_length=1, max_length=100)
    max_iterations: int = Field(ge=1, le=16)
    max_tool_calls: int = Field(ge=0, le=32)
    max_handoffs: int = Field(default=0, ge=0, le=16)
    max_replans: int = Field(default=0, ge=0, le=4)
    timeout_seconds: int = Field(ge=1, le=180)
    checkpoint: Literal["durable", "ephemeral"]
    model_policy: str = Field(min_length=1, max_length=100)


class AgentApprovalManifest(_ManifestModel):
    produced_writes: Literal["NEVER", "ALWAYS", "POLICY"]
    can_self_approve: Literal[False]


class AgentFallbackManifest(_ManifestModel):
    strategy: str = Field(min_length=1, max_length=100)


class _AgentManifestFields(_ManifestModel):
    agent: AgentMetadata
    capabilities: tuple[str, ...] = Field(min_length=1)
    contracts: AgentContractManifest
    permissions: AgentPermissionManifest
    runtime: AgentRuntimeManifest
    allowed_skills: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    approval: AgentApprovalManifest
    fallback: AgentFallbackManifest
    evaluators: tuple[str, ...] = Field(min_length=1)
    stop_conditions: tuple[str, ...] = ()

    @field_validator("allowed_skills", "allowed_tools", "evaluators")
    @classmethod
    def validate_versioned_references(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(_versioned_reference(value) for value in values)

    @model_validator(mode="after")
    def validate_unique_declarations(self) -> Self:
        declarations = (
            self.capabilities,
            self.allowed_skills,
            self.allowed_tools,
            self.evaluators,
            self.permissions.roles,
            self.stop_conditions,
        )
        if any(len(values) != len(set(values)) for values in declarations):
            raise ValueError("manifest declarations must be unique")
        adaptive = self.agent.id == AgentId.WORK_INTELLIGENCE and self.agent.version in (
            "1.6.0",
            "1.7.0",
        )
        goal_reads = adaptive and self.agent.version == "1.7.0"
        if not goal_reads and self.runtime.max_model_attempts > 5:
            raise ValueError("agent model attempt limit exceeded")
        policy = self.runtime.work_reads
        if adaptive != (policy is not None) or (
            policy is not None
            and (
                not policy.initial <= self.runtime.max_tool_calls <= (24 if goal_reads else 12)
                or self.permissions.risk_ceiling != RiskLevel.READ_ONLY
                or self.approval.produced_writes != "NEVER"
            )
        ):
            raise ValueError("invalid Work read policy")
        bounded_read_loops = {
            *(
                (AgentId.RETRIEVE, version, "retrieve.tool_loop.v2")
                for version in RETRIEVE_TOOL_LOOP_MANIFESTS
            ),
            (AgentId.RISK, "1.2.0", "risk.tool_loop.v1"),
            (AgentId.WORK_INTELLIGENCE, "1.2.0", "work_intelligence.tool_loop.v1"),
            (AgentId.WORK_INTELLIGENCE, "1.3.0", "work_intelligence.tool_loop.v1"),
            (AgentId.WORK_INTELLIGENCE, "1.3.1", "work_intelligence.tool_loop.v1"),
            (AgentId.WORK_INTELLIGENCE, "1.7.0", "work_intelligence.tool_loop.v1"),
            (AgentId.WORK_INTELLIGENCE, "1.6.0", "work_intelligence.tool_loop.v1"),
            (AgentId.WORK_INTELLIGENCE, "1.5.0", "work_intelligence.tool_loop.v1"),
            (AgentId.WORK_INTELLIGENCE, "1.4.0", "work_intelligence.tool_loop.v1"),
        }
        if self.runtime.max_total_tokens is not None and (
            self.agent.id != AgentId.WORK_INTELLIGENCE
            or self.agent.version not in ("1.5.0", "1.6.0", "1.7.0")
        ):
            raise ValueError("unsupported pooled agent budget")
        if self.runtime.max_model_attempts > 3:
            identity = (self.agent.id, self.agent.version, self.runtime.workflow)
            # The Planning allocation includes the bounded, read-only Retrieve child.
            bounded_research = (
                identity
                in {
                    (AgentId.PLANNING, "2.4.0", "planning-agent.adaptive.v2"),
                    (AgentId.PLANNING, "2.5.0", "planning-agent.adaptive.v2"),
                }
                and self.allowed_tools == ("retrieve_evidence@1",)
                and self.permissions.risk_ceiling is RiskLevel.PROPOSAL_ONLY
            )
            if identity == (AgentId.PLANNING, "2.6.0", "planning-agent.adaptive.v2"):
                bounded_research = (
                    self.allowed_tools == ("retrieve_evidence@1", "planning.simulate_week_moves@1")
                    and self.permissions.risk_ceiling is RiskLevel.PROPOSAL_ONLY
                )
            if identity in (
                (AgentId.PLANNING, "2.7.0", "planning-agent.adaptive.v2"),
                (AgentId.PLANNING, "2.8.0", "planning-agent.adaptive.v2"),
            ):
                bounded_research = (
                    self.allowed_tools
                    == (
                        "retrieve_evidence@1",
                        "planning.simulate_week_moves@1",
                        "planning.explore_week_moves@1",
                    )
                    and self.permissions.risk_ceiling is RiskLevel.PROPOSAL_ONLY
                )
            bounded_read = (
                identity in bounded_read_loops
                and self.permissions.risk_ceiling is RiskLevel.READ_ONLY
            )
            if not isinstance(self, GoalDirectedAgentManifest) or not (
                bounded_read or bounded_research
            ):
                raise ValueError("agent model attempt limit exceeded")
        return self


class AgentManifest(_AgentManifestFields):
    """Unchanged schema 1.0 API for the already activated Core agents."""

    schema_version: Literal["1.0"]

    @model_validator(mode="after")
    def core_manifest_cannot_activate_web(self) -> Self:
        if self.agent.id is AgentId.RETRIEVE or any(
            capability.startswith("retrieval.") for capability in self.capabilities
        ):
            raise ValueError("Retrieve requires capability-gated schema 2.0")
        if WEB_TOOLS.intersection(self.allowed_tools):
            raise ValueError("web tools require the Retrieve capability boundary")
        return self


class CapabilityActivationManifest(_ManifestModel):
    required_track: Literal["I3"]
    requires_core_exit: Literal[True]
    requires_provider: Literal[True]


class WebReadLimitsManifest(_ManifestModel):
    max_queries: int = Field(ge=0, le=3)
    results_per_query: int = Field(ge=0, le=5)
    max_page_reads: int = Field(ge=0, le=3)
    max_provider_requests: int = Field(ge=0, le=10)
    max_sources: int = Field(ge=0, le=8)
    max_evidence_tokens: int = Field(ge=0, le=4000)
    max_output_tokens_per_attempt: int = Field(ge=0, le=1600)
    retrieval_timeout_seconds: int = Field(ge=0, le=8)
    synthesis_timeout_seconds: int = Field(ge=0, le=20)


class CapabilityAgentManifest(_AgentManifestFields):
    schema_version: Literal["2.0"]
    activation: CapabilityActivationManifest
    retrieval_limits: WebReadLimitsManifest

    @model_validator(mode="after")
    def validate_web_boundary(self) -> Self:
        _validate_web_boundary(self)
        return self


def _validate_web_boundary(manifest: _AgentManifestFields) -> None:
    runtime = manifest.runtime
    limits = (
        manifest.retrieval_limits
        if isinstance(manifest, (CapabilityAgentManifest, GoalDirectedAgentManifest))
        else None
    )
    tool_loop = manifest.agent.version in RETRIEVE_TOOL_LOOP_MANIFESTS and isinstance(
        manifest, GoalDirectedAgentManifest
    )
    if (
        (tool_loop and runtime.workflow != "retrieve.tool_loop.v2")
        or (
            not tool_loop
            and limits is not None
            and (limits.max_queries > 2 or limits.max_provider_requests > 8)
        )
        or manifest.agent.id is not AgentId.RETRIEVE
        or frozenset(manifest.capabilities) != WEB_CAPABILITIES
        or manifest.permissions.risk_ceiling is not RiskLevel.READ_ONLY
        or manifest.approval.produced_writes != "NEVER"
        or frozenset(manifest.allowed_tools) != WEB_TOOLS
        or manifest.allowed_skills != ("web_search_and_summarize@1",)
        or runtime.max_model_attempts > (5 if tool_loop else 2)
        or runtime.max_input_tokens > (32000 if tool_loop else 12000)
        or runtime.max_output_tokens > (6400 if tool_loop else 3200)
        or runtime.max_tool_calls > (10 if tool_loop else 8)
        or runtime.max_iterations > (16 if tool_loop else 12)
        or runtime.timeout_seconds
        > (retrieve_timeout_ceiling(manifest.agent.version) if tool_loop else 25)
        or runtime.max_handoffs != 0
        or runtime.max_replans != 0
    ):
        raise ValueError("invalid read-only web capability boundary")


class GoalDirectedAgentManifest(_AgentManifestFields):
    """Versioned Specialist intake and catalog description for goal handoffs."""

    schema_version: Literal["4.0"]
    delegation_summary: str = Field(min_length=1, max_length=400)
    activation: CapabilityActivationManifest | None = None
    retrieval_limits: WebReadLimitsManifest | None = None

    @model_validator(mode="after")
    def validate_goal_directed_boundary(self) -> Self:
        if (
            self.agent.id is AgentId.ORCHESTRATOR
            or self.contracts.handoff != "work_management_ai.runtime.contracts.AgentHandoffV2"
            or not self.delegation_summary.strip()
            or "\n" in self.delegation_summary
        ):
            raise ValueError("invalid goal-directed Specialist boundary")
        if self.agent.id is AgentId.RETRIEVE:
            if self.activation is None or self.retrieval_limits is None:
                raise ValueError("Retrieve requires capability activation and limits")
            _validate_web_boundary(self)
        elif (
            self.activation is not None
            or self.retrieval_limits is not None
            or any(capability.startswith("retrieval.") for capability in self.capabilities)
            or WEB_TOOLS.intersection(self.allowed_tools)
        ):
            raise ValueError("web tools require the Retrieve capability boundary")
        return self


type AnyAgentManifest = Annotated[
    AgentManifest | CapabilityAgentManifest | GoalDirectedAgentManifest,
    Field(discriminator="schema_version"),
]


def load_agent_manifest_resource(package: str, resource: str) -> AnyAgentManifest:
    loaded = yaml.safe_load(files(package).joinpath(resource).read_text(encoding="utf-8"))
    adapter: TypeAdapter[AnyAgentManifest] = TypeAdapter(AnyAgentManifest)
    return adapter.validate_python(loaded)


class _SkillManifestFields(_ManifestModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$", max_length=100)
    version: str
    owner: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=500)
    runnable_by_agents: tuple[AgentId, ...] = Field(min_length=1)
    allowed_tools: tuple[str, ...] = ()
    risk_level: RiskLevel
    input_contract: str
    output_contract: str
    evaluators: tuple[str, ...] = Field(min_length=1)
    evaluation_cases: tuple[str, ...] = ()
    triggers: tuple[str, ...] = ()
    required_context: tuple[str, ...] = ()
    approval: Literal["NONE", "ALWAYS", "POLICY"] = "NONE"
    stop_conditions: tuple[str, ...] = ()

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        return _semantic_version(value)

    @field_validator("allowed_tools", "evaluators", "evaluation_cases")
    @classmethod
    def validate_versioned_references(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(_versioned_reference(value) for value in values)

    @field_validator("input_contract", "output_contract")
    @classmethod
    def validate_contract_paths(cls, value: str) -> str:
        return _contract_path(value)

    @model_validator(mode="after")
    def validate_unique_declarations(self) -> Self:
        declarations = (
            self.runnable_by_agents,
            self.allowed_tools,
            self.evaluators,
            self.evaluation_cases,
            self.triggers,
            self.required_context,
            self.stop_conditions,
        )
        if any(len(values) != len(set(values)) for values in declarations):
            raise ValueError("skill manifest declarations must be unique")
        return self


class SkillManifest(_SkillManifestFields):
    """Legacy skill schema and canonical fingerprint remain unchanged."""

    schema_version: Literal["1.0"]


class SkillResourceManifest(_ManifestModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    path: str = Field(min_length=1, max_length=200)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size_bytes: int = Field(ge=1, strict=True)
    media_type: Literal["text/plain", "text/markdown", "application/json"]

    @field_validator("path")
    @classmethod
    def approved_relative_path(cls, value: str) -> str:
        if (
            not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value)
            or any(part in {".", ".."} for part in value.split("/"))
            or not value.endswith((".md", ".txt", ".json"))
        ):
            raise ValueError("SKILL_RESOURCE_PATH_INVALID")
        return value


class SkillManifestV2(_SkillManifestFields):
    schema_version: Literal["2.0"]
    instructions: SkillResourceManifest
    resources: tuple[SkillResourceManifest, ...] = Field(default=(), max_length=16)

    @model_validator(mode="after")
    def approved_resource_index(self) -> Self:
        entries = (self.instructions, *self.resources)
        if (
            self.instructions.id != "instructions"
            or len({v.id for v in entries}) != len(entries)
            or len({v.path for v in entries}) != len(entries)
        ):
            raise ValueError("SKILL_RESOURCE_INDEX_INVALID")
        return self


type AnySkillManifest = Annotated[
    SkillManifest | SkillManifestV2, Field(discriminator="schema_version")
]


def load_skill_manifest_resource(package: str, resource: str) -> AnySkillManifest:
    loaded = yaml.safe_load(files(package).joinpath(resource).read_text(encoding="utf-8"))
    adapter: TypeAdapter[AnySkillManifest] = TypeAdapter(AnySkillManifest)
    return adapter.validate_python(loaded)


class ToolLoopRuntimeManifest(_ManifestModel):
    workflow: str = Field(min_length=1, max_length=100)
    checkpoint: Literal["durable"]
    model_policy: str = Field(min_length=1, max_length=100)
    limits: ToolLoopLimits = Field(default_factory=ToolLoopLimits)


class ToolLoopAgentManifest(_ManifestModel):
    """Candidate-only schema; separate from legacy runtime attempts/budgets."""

    schema_version: Literal["3.0"]
    agent: AgentMetadata
    capabilities: tuple[str, ...] = Field(min_length=1)
    contracts: AgentContractManifest
    permissions: AgentPermissionManifest
    runtime: ToolLoopRuntimeManifest
    allowed_skills: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    approval: AgentApprovalManifest
    fallback: AgentFallbackManifest
    evaluators: tuple[str, ...] = Field(min_length=1)
    stop_conditions: tuple[str, ...] = ()

    @model_validator(mode="after")
    def bounded_orchestrator_only(self) -> Self:
        root_tools = {
            "get_agent_capabilities@1",
            "load_skill@1",
            "delegate_agent@1",
            "delegate_agent@2",
            "explore_projects@1",
            "read_project_context@1",
            "read_actor_context@1",
            "automation.preview@1",
        }
        if (
            self.agent.id is not AgentId.ORCHESTRATOR
            or not self.agent.version.startswith("2.")
            or self.permissions.risk_ceiling is RiskLevel.EXPLICIT_WRITE
            or self.approval.produced_writes != "NEVER"
            or not set(self.allowed_tools).issubset(root_tools)
            or not set(self.capabilities).issubset(
                {
                    "orchestration.plan",
                    "orchestration.delegate",
                    "orchestration.synthesize",
                    "orchestration.explore",
                }
            )
        ):
            raise ValueError("TOOL_LOOP_AGENT_BOUNDARY_INVALID")
        for values in (
            self.capabilities,
            self.allowed_skills,
            self.allowed_tools,
            self.evaluators,
            self.permissions.roles,
            self.stop_conditions,
        ):
            if len(values) != len(set(values)):
                raise ValueError("manifest declarations must be unique")
        for reference in (*self.allowed_skills, *self.allowed_tools, *self.evaluators):
            _versioned_reference(reference)
        return self


class _ToolManifestFields[SchemaVersion: str](_ManifestModel):
    schema_version: SchemaVersion
    name: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$", max_length=100)
    version: str
    owner: str = Field(min_length=1, max_length=100)
    tenant_scope: Literal["actor_membership"]
    roles: tuple[Literal["ADMIN", "MANAGER", "EMPLOYEE"], ...] = ()
    risk_level: RiskLevel
    input_contract: str
    output_contract: str
    timeout_seconds: int = Field(ge=1, le=180)
    max_attempts: int = Field(ge=1, le=3)
    retry_policy: Literal["NONE", "IDEMPOTENT"] = "NONE"
    idempotency: Literal["NOT_APPLICABLE", "OPTIONAL", "REQUIRED"]
    audit: Literal["NONE", "SAFE_METADATA", "REQUIRED"]
    evidence_output: bool = False
    freshness_output: bool = False
    trace_metadata: tuple[
        Literal["tool_id", "duration_ms", "result_status", "evidence_count"], ...
    ] = ()

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        return _semantic_version(value)

    @field_validator("input_contract", "output_contract")
    @classmethod
    def validate_contract_paths(cls, value: str) -> str:
        return _contract_path(value)


class ToolManifest(_ToolManifestFields[Literal["1.0"]]):
    description: str | None = Field(default=None, min_length=1, max_length=4000)


class ToolManifestV2(_ToolManifestFields[Literal["2.0"]]):
    description: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def validate_description(self) -> Self:
        words = re.sub(r"[^\w]+|_", "", self.description.casefold())
        name = re.sub(r"[^\w]+|_", "", self.name)
        if not words or words in {name, name + self.version.split(".", 1)[0]}:
            raise ValueError("TOOL_DESCRIPTION_INVALID")
        return self


type AnyToolManifest = Annotated[
    ToolManifest | ToolManifestV2, Field(discriminator="schema_version")
]


def load_tool_manifest_resource(package: str, resource: str) -> AnyToolManifest:
    loaded = yaml.safe_load(files(package).joinpath(resource).read_text(encoding="utf-8"))
    adapter: TypeAdapter[AnyToolManifest] = TypeAdapter(AnyToolManifest)
    return adapter.validate_python(loaded)


def load_yaml_resource[ManifestT: BaseModel](
    package: str, resource: str, model_type: type[ManifestT]
) -> ManifestT:
    """Load a package YAML resource without evaluating custom YAML tags."""

    loaded = yaml.safe_load(files(package).joinpath(resource).read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("manifest root must be a mapping")
    return model_type.model_validate(loaded)


def canonical_manifest_fingerprint(manifest: BaseModel) -> str:
    # Legacy tool descriptions are documentation. Native descriptions are part of the wire contract.
    exclude = {"description"} if isinstance(manifest, ToolManifest) else None
    payload = json.dumps(
        manifest.model_dump(mode="json", exclude=exclude),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def resolve_contract(path: str) -> Any:
    """Resolve a validated project-owned contract path."""

    _contract_path(path)
    module_name, _, attribute = path.rpartition(".")
    module = importlib.import_module(module_name)
    return getattr(module, attribute)
