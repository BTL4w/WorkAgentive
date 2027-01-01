"""Metadata contract tests for the identity and organization schema."""

from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

from app.core.database import Base
from app.modules.assistant.adapters import continuation_models, session_models, session_usage_models
from app.modules.assistant.adapters import database_models as assistant_models
from app.modules.audit.adapters import database_models as audit_models
from app.modules.automations.adapters import database_models as automation_models
from app.modules.automations.adapters import delivery_models
from app.modules.feedback.adapters import database_models as feedback_models
from app.modules.feedback.adapters import evaluation_models, payload_models
from app.modules.identity.adapters import database_models as identity_models
from app.modules.organization.adapters import database_models as organization_models
from app.modules.people_capacity.adapters import database_models as people_capacity_models
from app.modules.progress.adapters import (
    assessment_models,
    blocker_models,
    completion_models,
    daily_update_models,
    evidence_models,
    extraction_models,
    progress_models,
)
from app.modules.reporting.adapters import database_models as reporting_models
from app.modules.reporting.adapters import usage_models as reporting_usage_models
from app.modules.risk.adapters import database_models as risk_models
from app.modules.work.adapters import database_models as work_models
from app.modules.work.planning.assignment.adapters import database_models as team_requirement_models
from app.modules.work.planning.assignment.adapters import recommendation_models

_MODEL_MODULES = (
    continuation_models,
    session_models,
    session_usage_models,
    reporting_models,
    reporting_usage_models,
    feedback_models,
    evaluation_models,
    payload_models,
    automation_models,
    delivery_models,
    assessment_models,
    blocker_models,
    completion_models,
    assistant_models,
    audit_models,
    identity_models,
    daily_update_models,
    evidence_models,
    extraction_models,
    progress_models,
    organization_models,
    people_capacity_models,
    risk_models,
    team_requirement_models,
    recommendation_models,
    work_models,
)


def test_active_phase_tables_are_registered() -> None:
    # Integration tests can load optional I3 models without activating I3.
    optional_retrieval_tables = {
        "retrieval_attempt_reservations",
        "retrieval_run_budgets",
        "retrieval_source_snapshots",
    }
    assert set(Base.metadata.tables) - optional_retrieval_tables == {
        "orchestration_runtime_states",
        "orchestration_usage",
        "orchestration_child_jobs",
        "orchestration_waits",
        "orchestration_session_events",
        "orchestration_session_payloads",
        "planning_drafts",
        "planning_draft_versions",
        "ai_retention_payloads",
        "reports",
        "feedback",
        "feedback_outcomes",
        "evaluation_candidates",
        "evaluation_cases",
        "evaluation_case_revisions",
        "evaluation_dataset_versions",
        "evaluation_dataset_cases",
        "evaluation_runs",
        "evaluation_results",
        "report_version_verifications",
        "report_metric_snapshots",
        "report_versions",
        "report_generation_jobs",
        "report_generation_usage",
        "report_publications",
        "report_review_decisions",
        "report_snapshot_sources",
        "report_snapshot_receipts",
        "daily_summary_triggers",
        "daily_summary_snapshots",
        "daily_summary_deliveries",
        "automation_schedules",
        "automation_schedule_versions",
        "automation_schedule_recipients",
        "automation_schedule_drafts",
        "reporting_windows",
        "reporting_window_reporters",
        "automation_task_scope_history",
        "task_completion_checks",
        "daily_update_drafts",
        "daily_update_draft_revisions",
        "daily_updates",
        "task_progress_observations",
        "task_actual_projections",
        "work_logs",
        "daily_update_evidence_links",
        "weekly_actual_snapshots",
        "blockers",
        "blocker_transitions",
        "blocker_evidence_links",
        "evidence_originals",
        "evidence_assessments",
        "warning_acknowledgments",
        "evidence_processing_jobs",
        "evidence_segments",
        "weekly_plan_baselines",
        "risk_assessments",
        "risk_refresh_jobs",
        "risk_review_events",
        "risk_notifications",
        "organizations",
        "organization_profiles",
        "organization_settings",
        "workspaces",
        "organization_working_calendars",
        "organization_calendar_exceptions",
        "holiday_calendar_versions",
        "holiday_calendar_dates",
        "users",
        "memberships",
        "auth_sessions",
        "audit_events",
        "projects",
        "idempotency_records",
        "tasks",
        "task_status_transitions",
        "goals",
        "milestones",
        "project_weeks",
        "task_dependencies",
        "acceptance_criteria",
        "workflow_runs",
        "workflow_checkpoints",
        "proposals",
        "proposal_versions",
        "approvals",
        "workflow_jobs",
        "workflow_events",
        "model_invocations",
        "context_references",
        "outbox_events",
        "assistant_conversations",
        "assistant_messages",
        "assistant_turns",
        "week_move_receipts",
        "reassignment_receipts",
        "workload_reviews",
        "orchestration_runs",
        "agent_runs",
        "agent_handoffs",
        "agent_checkpoints",
        "agent_context_references",
        "specialist_skill_policies",
        "specialist_skill_policy_audit",
        "skill_decisions",
        "skill_invocations",
        "tool_invocations",
        "agent_model_invocations",
        "assistant_events",
        "assistant_jobs",
        "skills",
        "skill_versions",
        "person_skills",
        "skill_evidence",
        "work_outcome_evidence",
        "capacity_entries",
        "leave_entries",
        "team_requirement_sets",
        "team_requirement_versions",
        "team_requirement_items",
        "team_requirement_task_sources",
        "recommendations",
        "recommendation_versions",
        "candidate_scores",
        "recommendation_selections",
        "recommendation_feedback",
        "recommendation_decisions",
        "project_team_memberships",
    }


def test_tenant_tables_require_organization_id() -> None:
    for table_name in (
        "memberships",
        "auth_sessions",
        "audit_events",
        "organization_profiles",
        "organization_settings",
        "workspaces",
        "organization_working_calendars",
        "organization_calendar_exceptions",
    ):
        column = Base.metadata.tables[table_name].c.organization_id
        assert column.nullable is False


def test_membership_has_tenant_scoped_uniqueness() -> None:
    memberships = Base.metadata.tables["memberships"]
    unique_columns = {
        tuple(constraint.columns.keys())
        for constraint in memberships.constraints
        if isinstance(constraint, UniqueConstraint)
    }

    assert ("organization_id", "id") in unique_columns
    assert ("organization_id", "user_id") in unique_columns


def test_specialist_policy_history_is_scoped_to_tenant_ref_and_actor() -> None:
    policy = Base.metadata.tables["specialist_skill_policies"]
    audit = Base.metadata.tables["specialist_skill_policy_audit"]
    assert tuple(policy.primary_key.columns.keys()) == ("organization_id", "ref")
    assert tuple(audit.primary_key.columns.keys()) == ("organization_id", "ref", "new_revision")
    assert {
        tuple(fk.column_keys): tuple(element.target_fullname for element in fk.elements)
        for fk in audit.foreign_key_constraints
    } == {
        ("organization_id", "ref"): (
            "specialist_skill_policies.organization_id",
            "specialist_skill_policies.ref",
        ),
        ("organization_id", "actor_membership_id"): (
            "memberships.organization_id",
            "memberships.id",
        ),
    }


def test_auth_session_uses_composite_tenant_foreign_key() -> None:
    auth_sessions = Base.metadata.tables["auth_sessions"]
    foreign_keys = [
        constraint
        for constraint in auth_sessions.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    ]

    assert len(foreign_keys) == 1
    assert tuple(foreign_keys[0].column_keys) == ("organization_id", "membership_id")
    assert tuple(element.target_fullname for element in foreign_keys[0].elements) == (
        "memberships.organization_id",
        "memberships.id",
    )


def test_audit_event_actor_uses_composite_tenant_foreign_key() -> None:
    audit_events = Base.metadata.tables["audit_events"]
    foreign_keys = [
        constraint
        for constraint in audit_events.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    ]

    assert len(foreign_keys) == 1
    assert tuple(foreign_keys[0].column_keys) == (
        "organization_id",
        "actor_membership_id",
    )
    assert tuple(element.target_fullname for element in foreign_keys[0].elements) == (
        "memberships.organization_id",
        "memberships.id",
    )
