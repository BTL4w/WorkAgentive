"""Compatibility import for callers using the original assessment adapter."""

from work_management_ai.agents.risk.assessment import RiskAssessmentAgent as GatewayRiskAssessment

__all__ = ["GatewayRiskAssessment"]
