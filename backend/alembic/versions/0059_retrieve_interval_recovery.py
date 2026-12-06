"""Fence takeover of a running Retrieve 1.2 child interval to the reclaimed job."""

from alembic import op

revision = "0059_retrieve_interval_recovery"
down_revision = "0058_retrieve_tool_loop_budget"
branch_labels = None
depends_on = None

_ROOT_INTERVAL = """
    OLD.allocation_id IS NULL AND OLD.operation_id=substring(
      encode(sha256(convert_to('assistant-root-interval:' || j.id::text, 'UTF8')), 'hex'),
      1, 32
    )::uuid
"""

_RETRIEVE_INTERVAL = """
    OLD.allocation_id IS NOT NULL AND EXISTS (
      SELECT 1 FROM orchestration_session_events e
      JOIN orchestration_usage allocation ON allocation.organization_id=e.organization_id
        AND allocation.orchestration_run_id=e.orchestration_run_id
        AND allocation.operation_id=OLD.allocation_id AND allocation.kind='ALLOCATION'
        AND NOT allocation.closed
      JOIN agent_handoffs h ON h.organization_id=e.organization_id
        AND h.orchestration_run_id=e.orchestration_run_id
        AND h.step_id='delegate:' || e.invocation_id::text
        AND h.target_agent_id='retrieve' AND h.target_agent_version='1.2.0'
        AND h.capability='orchestration.goal'
      JOIN agent_runs child ON child.organization_id=h.organization_id
        AND child.orchestration_run_id=h.orchestration_run_id
        AND child.inbound_handoff_id=h.id AND child.agent_id=h.target_agent_id
        AND child.agent_version=h.target_agent_version AND child.status='RUNNING'
        AND child.capability=h.capability
      JOIN retrieval_run_budgets budget ON budget.organization_id=child.organization_id
        AND budget.agent_run_id=child.id AND budget.orchestration_run_id=j.orchestration_run_id
        AND budget.owner_membership_id=j.requester_membership_id AND budget.job_id=j.id
        AND budget.job_attempt<j.attempt_count AND budget.deadline>clock_timestamp()
      WHERE e.organization_id=OLD.organization_id
        AND e.orchestration_run_id=OLD.orchestration_run_id
        AND e.kind='tool.started' AND e.tool_reference='delegate_agent@2'
        AND OLD.allocation_id=substring(encode(sha256(convert_to(
          'retrieve-child-budget:' || e.invocation_id::text, 'UTF8'
        )), 'hex'), 1, 32)::uuid
        AND NOT EXISTS (
          SELECT 1 FROM orchestration_session_events done
          WHERE done.organization_id=e.organization_id
            AND done.orchestration_run_id=e.orchestration_run_id
            AND done.invocation_id=e.invocation_id AND done.settlement_status IS NOT NULL
        )
    )
"""


def _replace_guard(allowed_interval: str) -> None:
    op.execute(f"""
      CREATE OR REPLACE FUNCTION guard_orchestration_interval_takeover() RETURNS trigger
      LANGUAGE plpgsql AS $$
      DECLARE state orchestration_runtime_states%ROWTYPE;
      BEGIN
        IF current_user <> 'app_runtime' THEN RETURN NEW; END IF;
        SELECT * INTO state FROM orchestration_runtime_states
          WHERE organization_id=OLD.organization_id
            AND orchestration_run_id=OLD.orchestration_run_id
          FOR UPDATE;
        IF NOT FOUND OR OLD.kind <> 'INTERVAL' OR OLD.closed OR OLD.job_owned
          OR state.lease_id IS NULL OR state.lease_until <= clock_timestamp()
          OR NEW.fence <> state.fence OR NEW.fence <= OLD.fence
          OR OLD.started_at + (OLD.amount->>'active_milliseconds')::bigint *
               interval '1 millisecond' <= clock_timestamp()
          OR (to_jsonb(NEW)-'fence') IS DISTINCT FROM (to_jsonb(OLD)-'fence')
          OR NOT EXISTS (
              SELECT 1 FROM assistant_jobs j
              WHERE j.organization_id=state.organization_id
                AND j.orchestration_run_id=state.orchestration_run_id
                AND j.id=state.lease_job_id AND j.requester_membership_id=state.membership_id
                AND j.job_type IN ('assistant.turn.execute','assistant.turn.resume')
                AND j.status='RUNNING' AND j.locked_by=state.lease_owner
                AND j.attempt_count=state.lease_job_attempt
                AND j.attempt_count > 1 AND j.lease_until > clock_timestamp()
                AND ({allowed_interval})
          ) THEN
            RAISE EXCEPTION 'ACTIVE_INTERVAL_TAKEOVER_DENIED';
        END IF;
        RETURN NEW;
      END $$;
    """)


def upgrade() -> None:
    _replace_guard(f"({_ROOT_INTERVAL}) OR ({_RETRIEVE_INTERVAL})")


def downgrade() -> None:
    _replace_guard(_ROOT_INTERVAL)
