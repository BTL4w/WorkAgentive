"""Model-facing contracts for inspecting one Specialist's capabilities."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentCapabilitiesInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="Copy the exact Specialist ID from the current capabilities list.",
    )


class CapabilityDetails(BaseModel):
    # Only these fields are projected from each packaged capability description.
    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=1500)
    when_to_use: tuple[str, ...] = Field(min_length=1, max_length=10)
    when_not_to_use: tuple[str, ...] = Field(min_length=1, max_length=10)
    side_effect: Literal["read_only", "draft_write", "explicit_write", "delegated"]


class AgentCapabilitiesOutput(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    agent_id: str = Field(min_length=1, max_length=64)
    capabilities: tuple[CapabilityDetails, ...] = Field(max_length=16)
