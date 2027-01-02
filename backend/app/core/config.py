"""Typed environment configuration."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet
from pydantic import AliasChoices, Field, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from work_management_ai.model_gateway import codex_proxy
from work_management_ai.model_gateway.contracts import ReasoningEffort

_POSTGRESQL_ASYNC_URL_PREFIX = "postgresql+psycopg://"


class CustomEnvSettingsSource(EnvSettingsSource):
    """Env settings source that handles empty string values for complex fields."""

    def decode_complex_value(self, field_name: str, field: Any, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip().strip("'\"")):
            return {} if field_name == "ai_model_context_windows" else []
        if isinstance(value, str):
            clean_value = value.strip()
            if (clean_value.startswith("'") and clean_value.endswith("'")) or (
                clean_value.startswith('"') and clean_value.endswith('"')
            ):
                clean_value = clean_value[1:-1].strip()
            if not clean_value:
                return {} if field_name == "ai_model_context_windows" else []
            value = clean_value
        return super().decode_complex_value(field_name, field, value)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or a local .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="APP_",
        extra="ignore",
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        resolved_env = CustomEnvSettingsSource(settings_cls)
        # Empty APP placeholders in copied examples must not shadow SDK aliases.
        for source in (resolved_env, dotenv_settings):
            if isinstance(source, EnvSettingsSource):
                source.env_vars = {
                    name: value
                    for name, value in source.env_vars.items()
                    if not (
                        name.casefold().startswith("app_langsmith_")
                        and (value is None or not value.strip())
                    )
                }
        return (
            init_settings,
            resolved_env,
            dotenv_settings,
            file_secret_settings,
        )

    evidence_storage_root: Path = Path("~/.local/share/work-management/evidence").expanduser()
    mcp_server_enabled: bool = False
    mcp_issuer: str = ""
    mcp_resource: str = ""
    mcp_origins: list[str] = []
    mcp_client_ids: list[str] = []
    mcp_link_client: str = "workagentive-web"

    @model_validator(mode="after")
    def validate_mcp(self) -> "Settings":
        if not self.mcp_server_enabled:
            return self
        if (
            not self.mcp_origins
            or not self.mcp_client_ids
            or self.mcp_link_client in self.mcp_client_ids
        ):
            raise ValueError("MCP requires origins and distinct web and MCP clients")
        for client in [*self.mcp_client_ids, self.mcp_link_client]:
            if not client.strip() or len(client) > 255:
                raise ValueError("Invalid MCP client")
        for value, path in [(self.mcp_resource, "/mcp"), (self.mcp_issuer, "")] + [
            (o, "") for o in self.mcp_origins
        ]:
            parts = urlsplit(value)
            if (
                not parts.hostname
                or parts.username is not None
                or parts.password is not None
                or parts.port == 0
                or value != f"{parts.scheme}://{parts.netloc}{path}"
                or any(c in value for c in "*\\%")
                or not value.isascii()
                or any(c.isspace() for c in value)
                or not (
                    parts.scheme == "https"
                    or (
                        parts.scheme == "http"
                        and parts.hostname in {"localhost", "127.0.0.1", "::1"}
                    )
                )
            ):
                raise ValueError("Invalid MCP endpoint or origin")
        return self

    reporting_timezone: str = "UTC"

    @field_validator("reporting_timezone")
    @classmethod
    def validate_reporting_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("reporting_timezone must be an IANA timezone") from exc
        return value

    name: str = "WorkAgentive API"
    version: str = "0.1.0"
    environment: Literal["local", "test", "production"] = "local"
    debug: bool = False
    database_url: str = (
        "postgresql+psycopg://work_management:work_management@localhost:5432/work_management"
    )
    redis_url: SecretStr | None = None
    redis_namespace: str = Field(default="workcrew", pattern=r"^[a-z0-9_-]{1,32}$")
    session_cache_key: SecretStr | None = None
    read_cache_enabled: bool = False
    ai_admission_enabled: bool = False
    ai_admission_actor_limit: int = Field(default=20, ge=1, le=1_000_000)
    ai_admission_org_limit: int = Field(default=200, ge=1, le=1_000_000)
    retrieval_admission_enabled: bool = False
    retrieval_admission_actor_limit: int = Field(default=30, ge=1, le=1_000_000)
    retrieval_admission_org_limit: int = Field(default=300, ge=1, le=1_000_000)
    login_throttle_enabled: bool = False
    redis_wakeup_enabled: bool = False
    assistant_answer_preview_enabled: bool = False
    rate_limit_hash_key: SecretStr | None = None
    read_cache_families: list[Literal["workload.weekly"]] = Field(
        default_factory=lambda: list[Literal["workload.weekly"]]()
    )
    local_auth_organization_slug: str = "demo"
    local_auth_organization_name: str = "Demo Organization"
    demo_seed_enabled: bool = False
    demo_seed_password: SecretStr = SecretStr("WorkDemo123!")
    session_cookie_name: str = "work_management_session"
    session_ttl_seconds: int = Field(default=28_800, ge=300, le=604_800)
    session_secure_cookie: bool = False
    frontend_origin: str = "http://localhost:3000"
    ai_provider: Literal["disabled", "mock", "openai", "openrouter", "codex_proxy"] = "disabled"
    orchestrator_driver: Literal["legacy", "tool_loop"] = "legacy"
    generative_ui_work_organizations: tuple[UUID, ...] = ()
    orchestrator_tool_loop_organizations: tuple[UUID, ...] = ()
    orchestrator_investigation_organizations: tuple[UUID, ...] = ()
    orchestrator_context_recovery_organizations: tuple[UUID, ...] = ()
    orchestrator_review_organizations: tuple[UUID, ...] = ()
    orchestrator_focused_organizations: tuple[UUID, ...] = ()
    orchestrator_grouped_sequential_organizations: tuple[UUID, ...] = ()
    orchestrator_parallel_work_organizations: tuple[UUID, ...] = ()
    orchestrator_parallel_risk_organizations: tuple[UUID, ...] = ()
    orchestrator_parallel_mixed_organizations: tuple[UUID, ...] = ()
    orchestrator_score_organizations: tuple[UUID, ...] = ()
    orchestrator_concise_organizations: tuple[UUID, ...] = ()
    orchestrator_grounded_organizations: tuple[UUID, ...] = ()
    orchestrator_skill_demo_release: Literal["work-forced-v1", "work-auto-v1"] | None = None
    retrieval_enabled: bool = False
    retrieval_provider: Literal["disabled", "mock", "exa"] = "disabled"
    retrieval_core_exit_verified: bool = False
    exa_api_key: SecretStr | None = None
    progressive_planning_enabled: bool = False
    adaptive_planning_enabled: bool = False
    adaptive_planning_skills_enabled: bool = False
    planning_risk_review_signals_enabled: bool = False
    report_evaluation_hosted_enabled: bool = False
    report_evaluation_budget_tokens: int = Field(default=100000, ge=1, le=1000000)
    ai_model: str = ""
    ai_model_context_windows: dict[str, PositiveInt] = Field(default_factory=dict)
    ai_deepseek_assets: Path | None = None
    ai_smaller_llm_model: str = Field(
        default="",
        validation_alias=AliasChoices("APP_AI_SMALLER_LLM_MODEL", "APP_AI_TITLE_MODEL"),
    )
    ai_title_timeout_seconds: float = Field(default=3, gt=0, le=10)
    openai_api_key: SecretStr | None = None
    codex_proxy_api_key: SecretStr | None = None
    codex_proxy_url: str = codex_proxy.DEFAULT_URL
    openrouter_endpoint: str = ""
    openrouter_reasoning_by_policy: dict[str, ReasoningEffort] | None = None
    openrouter_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("OPENROUTER_API_KEY", "OPEN_ROUTER_API")
    )
    langsmith_tracing: bool = Field(
        default=False, validation_alias=AliasChoices("APP_LANGSMITH_TRACING", "LANGSMITH_TRACING")
    )
    langsmith_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("APP_LANGSMITH_API_KEY", "LANGSMITH_API_KEY")
    )
    langsmith_hide_inputs: bool = Field(
        default=True,
        validation_alias=AliasChoices("APP_LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_INPUTS"),
    )
    langsmith_hide_outputs: bool = Field(
        default=True,
        validation_alias=AliasChoices("APP_LANGSMITH_HIDE_OUTPUTS", "LANGSMITH_HIDE_OUTPUTS"),
    )
    langsmith_agent_id: str = Field(
        default="",
        pattern=r"^(?:[a-z][a-z0-9_-]{0,63})?$",
        validation_alias=AliasChoices("APP_LANGSMITH_AGENT_ID", "LANGSMITH_AGENT_ID"),
    )
    langsmith_agent_environment: Literal["local", "development", "staging", "production"] = Field(
        default="local",
        validation_alias=AliasChoices(
            "APP_LANGSMITH_AGENT_ENVIRONMENT", "LANGSMITH_AGENT_ENVIRONMENT"
        ),
    )
    langsmith_endpoint: str | None = Field(
        default=None, validation_alias=AliasChoices("APP_LANGSMITH_ENDPOINT", "LANGSMITH_ENDPOINT")
    )

    @field_validator("langsmith_endpoint")
    @classmethod
    def validate_langsmith_endpoint(cls, value: str | None) -> str | None:
        if not value:
            return None
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("LangSmith endpoint must be an HTTPS URL without credentials or query")
        return value.rstrip("/")

    @model_validator(mode="after")
    def require_langsmith_destination(self) -> "Settings":
        if self.langsmith_tracing and (
            not self.langsmith_agent_id
            or self.langsmith_api_key is None
            or not self.langsmith_api_key.get_secret_value().strip()
        ):
            raise ValueError("Enabled LangSmith tracing requires API key and agent ID")
        return self

    ai_raw_context_retention_days: int = Field(default=30, ge=0, le=30)
    ai_redacted_trace_retention_days: int = Field(default=90, ge=0, le=90)
    worker_poll_interval_seconds: float = Field(default=0.5, ge=0.1, le=10)
    worker_lease_seconds: int = Field(default=60, ge=10, le=600)
    worker_organization_ids: list[UUID] = Field(default_factory=list)  # type: ignore
    worker_id: str = ""

    @field_validator("worker_organization_ids", mode="before")
    @classmethod
    def parse_worker_organization_ids(cls, value: object) -> object:
        """Parse string values or handle empty string from environment."""
        if isinstance(value, str) and not value.strip():
            return []
        return value

    @field_validator("session_cache_key")
    @classmethod
    def validate_session_cache_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value():
            return None
        try:
            Fernet(value.get_secret_value())
        except ValueError:
            raise ValueError("INVALID_SESSION_CACHE_KEY") from None
        return value

    @field_validator("database_url")
    @classmethod
    def require_async_postgresql_driver(cls, value: str) -> str:
        """Reject database URLs that bypass the selected PostgreSQL async driver."""

        if not value.startswith(_POSTGRESQL_ASYNC_URL_PREFIX):
            msg = f"database_url must start with {_POSTGRESQL_ASYNC_URL_PREFIX}"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def validate_redis_configuration(self) -> "Settings":
        value = self.redis_url.get_secret_value().strip() if self.redis_url is not None else ""
        if (
            self.session_cache_key is not None
            or self.read_cache_enabled
            or self.ai_admission_enabled
            or self.retrieval_admission_enabled
            or self.login_throttle_enabled
            or self.redis_wakeup_enabled
            or self.assistant_answer_preview_enabled
        ) and not value:
            raise ValueError("REDIS_URL_REQUIRED")
        if self.login_throttle_enabled and (
            self.rate_limit_hash_key is None
            or len(self.rate_limit_hash_key.get_secret_value().strip().encode()) < 32
        ):
            raise ValueError("RATE_LIMIT_HASH_KEY_REQUIRED")
        if value:
            try:
                parsed = urlsplit(value)
                valid = (
                    parsed.scheme in {"redis", "rediss"}
                    and parsed.hostname is not None
                    and not parsed.query
                    and not parsed.fragment
                    and (parsed.port is None or 0 < parsed.port < 65536)
                    and parsed.path in {"", "/", "/0"}
                )
            except ValueError:
                raise ValueError("INVALID_REDIS_URL") from None
            if not valid:
                raise ValueError("INVALID_REDIS_URL")
            if self.environment == "production" and parsed.scheme != "rediss":
                raise ValueError("REDIS_TLS_REQUIRED")
        return self

    @model_validator(mode="after")
    def restrict_skill_demo(self) -> "Settings":
        if self.environment != "test" and self.orchestrator_skill_demo_release is not None:
            raise ValueError("SKILL_DEMO_REQUIRES_TEST")
        return self

    @model_validator(mode="after")
    def require_secure_production_cookie(self) -> "Settings":
        """Refuse a production configuration that sends the session cookie over HTTP."""

        if self.environment == "production" and not self.session_secure_cookie:
            msg = "session_secure_cookie must be true in production"
            raise ValueError(msg)
        return self

    @property
    def main_model_api_key(self) -> SecretStr | None:
        if self.ai_provider == "openrouter":
            key = self.openrouter_api_key
        elif self.ai_provider == "codex_proxy":
            key = self.codex_proxy_api_key
        elif self.ai_provider == "openai":
            key = self.openai_api_key
        else:
            return None
        return key if key is not None and key.get_secret_value().strip() else None

    @model_validator(mode="after")
    def require_complete_hosted_model_configuration(self) -> "Settings":
        """Require hosted-model identity and credentials only when activated."""

        if self.ai_provider == "codex_proxy":
            if self.environment == "production":
                raise ValueError("Codex Proxy is for development only")
            codex_proxy.validate_proxy_url(self.codex_proxy_url)
            if self.main_model_api_key is None:
                raise ValueError("Codex Proxy requires a dedicated proxy key")
            self.ai_model = self.ai_model.strip() or codex_proxy.LUNA
            self.ai_smaller_llm_model = self.ai_smaller_llm_model.strip() or codex_proxy.LUNA
            if any(
                model not in (codex_proxy.LUNA, codex_proxy.TERRA)
                for model in (self.ai_model, self.ai_smaller_llm_model)
            ):
                raise ValueError("Codex Proxy requires a supported Luna or Terra model")
        if self.ai_provider == "openrouter" and (
            not self.ai_model.strip() or self.main_model_api_key is None
        ):
            raise ValueError("OpenRouter configuration requires a model and API key")
        if (
            self.environment == "production"
            and self.ai_provider == "openai"
            and (not self.ai_model.strip() or self.main_model_api_key is None)
        ):
            raise ValueError("OpenAI production configuration requires a model and API key")
        return self

    @model_validator(mode="after")
    def generate_default_worker_id(self) -> "Settings":
        """Generate a stable worker ID from hostname and PID if not configured."""

        if not self.worker_id.strip():
            import os
            import socket

            object.__setattr__(self, "worker_id", f"worker-{socket.gethostname()}-{os.getpid()}")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return one immutable-by-convention settings object per process."""

    return Settings()
