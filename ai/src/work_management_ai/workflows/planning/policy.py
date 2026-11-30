"""Deterministic Phase 2 capability and role boundary."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class PlanningPolicyDecision:
    outcome: Literal["ALLOW", "FORBIDDEN", "UNSUPPORTED"]
    code: str | None = None


def evaluate_planning_policy(*, actor_role: str) -> PlanningPolicyDecision:
    """Authorize the typed planning workflow for Managers and Admins."""
    if actor_role not in {"ADMIN", "MANAGER"}:
        return PlanningPolicyDecision(outcome="FORBIDDEN", code="PLANNING_FORBIDDEN")
    return PlanningPolicyDecision(outcome="ALLOW")
