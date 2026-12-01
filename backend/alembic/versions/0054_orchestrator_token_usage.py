"""Record provider token usage for Orchestrator v2 without a token allowance.

Revision ID: 20261201_orch_token_usage
Revises: 20261124_orch_interval
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261201_orch_token_usage"
down_revision: str | Sequence[str] | None = "20261124_orch_interval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
      CREATE OR REPLACE FUNCTION guard_orchestration_usage() RETURNS trigger
      LANGUAGE plpgsql AS $$
      DECLARE state orchestration_runtime_states%ROWTYPE;
              item record;
              allocation uuid;
              job_write boolean;
              bound boolean;
      BEGIN
        IF current_user <> 'app_runtime' THEN RETURN NEW; END IF;
        SELECT * INTO state FROM orchestration_runtime_states
          WHERE organization_id=NEW.organization_id AND
            orchestration_run_id=NEW.orchestration_run_id
          FOR UPDATE;
        IF NOT FOUND THEN RAISE EXCEPTION 'BUDGET_NOT_INITIALIZED'; END IF;
        allocation := CASE WHEN NEW.kind='ALLOCATION' THEN NEW.operation_id
                           ELSE NEW.allocation_id END;
        SELECT EXISTS(SELECT 1 FROM orchestration_child_jobs b
          WHERE b.organization_id=NEW.organization_id
            AND b.orchestration_run_id=NEW.orchestration_run_id
            AND b.allocation_id=allocation) INTO bound;
        job_write := NEW.job_owned OR (TG_OP='UPDATE' AND NEW.kind='ALLOCATION' AND bound);
        IF job_write AND NOT orchestration_child_claim_current(
          NEW.organization_id, NEW.orchestration_run_id, allocation,
          CASE WHEN NEW.job_owned THEN NEW.fence ELSE NULL END
        ) THEN RAISE EXCEPTION 'WORKFLOW_LEASE_LOST'; END IF;
        IF TG_OP='INSERT' THEN
          IF NEW.kind='POOL' THEN
            IF NEW.fence<>0 OR state.lease_id IS NOT NULL THEN RAISE EXCEPTION
              'BUDGET_POOL_INVALID'; END IF;
          ELSIF NOT job_write AND (NEW.fence<>state.fence OR
            state.lease_until<=clock_timestamp() OR state.lease_id IS NULL) THEN
            RAISE EXCEPTION 'LEASE_LOST';
          END IF;
          IF bound AND NOT job_write THEN RAISE EXCEPTION 'ALLOCATION_OWNED_BY_JOB'; END IF;
          IF NEW.allocation_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM orchestration_usage
             WHERE organization_id=NEW.organization_id AND
               orchestration_run_id=NEW.orchestration_run_id
               AND operation_id=NEW.allocation_id AND kind='ALLOCATION' AND NOT closed) THEN
            RAISE EXCEPTION 'ALLOCATION_INVALID';
          END IF;
          IF NEW.interval_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM orchestration_usage
             WHERE organization_id=NEW.organization_id AND
               orchestration_run_id=NEW.orchestration_run_id
               AND operation_id=NEW.interval_id AND kind='INTERVAL' AND NOT closed
               AND allocation_id IS NOT DISTINCT FROM NEW.allocation_id AND fence=NEW.fence
               AND job_owned=NEW.job_owned
               AND started_at + (amount->>'active_milliseconds')::bigint *
                 interval '1 millisecond'>clock_timestamp()) THEN
            RAISE EXCEPTION 'ACTIVE_INTERVAL_INVALID';
          END IF;
        ELSE
          IF OLD.closed OR NEW.kind='POOL' OR NOT NEW.closed OR
            (NOT job_write AND
              (state.lease_id IS NULL OR state.lease_until<=clock_timestamp())) THEN
            RAISE EXCEPTION 'BUDGET_SETTLEMENT_IMMUTABLE';
          END IF;
          IF (to_jsonb(NEW)-ARRAY['settled','settlement_fingerprint','closed']) IS DISTINCT FROM
             (to_jsonb(OLD)-ARRAY['settled','settlement_fingerprint','closed']) THEN
            RAISE EXCEPTION 'BUDGET_IDENTITY_IMMUTABLE';
          END IF;
          IF NEW.kind<>'ALLOCATION' AND (NEW.settled IS NULL OR
            NEW.settlement_fingerprint IS NULL) THEN
            RAISE EXCEPTION 'BUDGET_SETTLEMENT_INVALID';
          END IF;
        END IF;
        FOR item IN SELECT * FROM jsonb_each(NEW.amount) LOOP
          IF jsonb_typeof(item.value)<>'number' OR item.value::text !~ '^[0-9]+$' THEN
            RAISE EXCEPTION 'BUDGET_VECTOR_INVALID';
          END IF;
        END LOOP;
        IF NEW.settled IS NOT NULL THEN
          IF (SELECT array_agg(key ORDER BY key) FROM jsonb_each(NEW.settled)) IS DISTINCT FROM
             (SELECT array_agg(key ORDER BY key) FROM jsonb_each(NEW.amount))
               THEN RAISE EXCEPTION 'BUDGET_VECTOR_INVALID'; END IF;
          FOR item IN SELECT * FROM jsonb_each(NEW.settled) LOOP
            IF jsonb_typeof(item.value)<>'number' OR item.value::text !~ '^[0-9]+$'
               OR ((item.value::text)::numeric>(NEW.amount->>item.key)::numeric
                   AND NOT (NEW.kind='MODEL' AND item.key IN ('input_tokens','output_tokens')))
               OR (item.key NOT IN
                 ('input_tokens','output_tokens','active_milliseconds') AND
                 item.value<>NEW.amount->item.key) THEN
              RAISE EXCEPTION 'BUDGET_SETTLEMENT_INVALID';
            END IF;
          END LOOP;
        END IF;
        RETURN NEW;
      END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Forward-only token usage migration; retain existing usage records.")
