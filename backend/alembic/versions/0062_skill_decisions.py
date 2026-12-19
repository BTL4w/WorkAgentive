"""Fence Specialist decisions and allow Work recovery at its selection boundary."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0062_skill_decisions"
down_revision = "0061_specialist_skill_policy"
branch_labels = None
depends_on = None

# Preserve the tenant, job, deadline and fence checks from 0059/0060.
_WORK = """
    OLD.allocation_id IS NOT NULL AND EXISTS (
      SELECT 1 FROM skill_decisions d
      JOIN agent_runs child ON child.organization_id=d.organization_id
        AND child.orchestration_run_id=d.orchestration_run_id AND child.id=d.agent_run_id
        AND child.agent_id='work_intelligence' AND child.agent_version='1.4.0'
        AND child.capability='orchestration.goal' AND child.status='RUNNING'
      JOIN agent_handoffs h ON h.organization_id=child.organization_id
        AND h.orchestration_run_id=child.orchestration_run_id AND h.id=child.inbound_handoff_id
        AND h.target_agent_id=child.agent_id AND h.target_agent_version=child.agent_version
      JOIN orchestration_session_events e ON e.organization_id=h.organization_id
        AND e.orchestration_run_id=h.orchestration_run_id
        AND h.step_id='delegate:' || e.invocation_id::text
        AND e.kind='tool.started' AND e.tool_reference='delegate_agent@2'
      JOIN orchestration_usage a ON a.organization_id=d.organization_id
        AND a.orchestration_run_id=d.orchestration_run_id AND a.operation_id=d.allocation_id
        AND a.kind='ALLOCATION' AND NOT a.closed
      WHERE d.organization_id=OLD.organization_id
        AND d.orchestration_run_id=OLD.orchestration_run_id
        AND d.job_id=j.id AND d.allocation_id=OLD.allocation_id AND d.interval_id=OLD.operation_id
        AND d.fence=OLD.fence AND d.status IN ('CLAIMED','SETTLED')
        AND NOT EXISTS (
          SELECT 1 FROM orchestration_session_events done
          WHERE done.organization_id=e.organization_id
            AND done.orchestration_run_id=e.orchestration_run_id
            AND done.invocation_id=e.invocation_id AND done.settlement_status IS NOT NULL
        )
    )
"""


def _change_guard(up: bool) -> None:
    before = "AND j.attempt_count > 1 AND j.lease_until > clock_timestamp()\n                AND ("
    after = before + "(" + _WORK + ") OR "
    if not up:
        before, after = after, before
    op.execute(f"""
        DO $migration$
        DECLARE definition text;
        BEGIN
            definition := pg_get_functiondef(
                'guard_orchestration_interval_takeover()'::regprocedure);
            IF position($before${before}$before$ IN definition) = 0 THEN
                RAISE EXCEPTION 'Unexpected interval guard definition';
            END IF;
            EXECUTE replace(definition, $before${before}$before$, $after${after}$after$);
        END
        $migration$;
    """)


def upgrade() -> None:
    op.create_table(
        "skill_decisions",
        sa.Column("organization_id", sa.Uuid(), primary_key=True),
        sa.Column("agent_run_id", sa.Uuid(), primary_key=True),
        sa.Column("step", sa.String(100), primary_key=True),
        sa.Column("catalog_sha256", sa.String(64), primary_key=True),
        sa.Column("orchestration_run_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("allocation_id", sa.Uuid(), nullable=False),
        sa.Column("interval_id", sa.Uuid(), nullable=False),
        sa.Column("lease_id", sa.Uuid(), nullable=False),
        sa.Column("fence", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("release_id", sa.String(100), nullable=False),
        sa.Column("reservation_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decision", JSONB(none_as_null=True), nullable=True),
        sa.Column("safe_error_code", sa.String(64), nullable=True),
        sa.Column("requests", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id", "agent_run_id"],
            ["agent_runs.organization_id", "agent_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "job_id", "orchestration_run_id"],
            [
                "assistant_jobs.organization_id",
                "assistant_jobs.id",
                "assistant_jobs.orchestration_run_id",
            ],
            name="fk_skill_decision_job",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "organization_id",
            "orchestration_run_id",
            "reservation_id",
            name="uq_skill_decision_reservation",
        ),
        sa.CheckConstraint(
            "fence>0 AND revision>0 AND status IN ('CLAIMED','SETTLED','FAILED') "
            "AND (status='SETTLED')=(decision IS NOT NULL)",
            name="state",
        ),
    )
    op.execute("ALTER TABLE skill_decisions OWNER TO migration_owner")
    op.execute("ALTER TABLE skill_decisions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE skill_decisions FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON skill_decisions
        USING (organization_id=NULLIF(current_setting('app.organization_id',true),'')::uuid)
    """)
    op.execute("""GRANT SELECT, INSERT, UPDATE(lease_id,fence,revision,reservation_id,
               status,decision,safe_error_code,
               requests,settled_at) ON skill_decisions TO app_runtime""")
    _change_guard(True)


def downgrade() -> None:
    _change_guard(False)
    op.drop_table("skill_decisions")
