"""A manager's selection refers to the original live Assignment receipt."""

import sqlalchemy as sa
from alembic import op

revision = "0069_workload_reviews"
down_revision = "0068_task_parts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workload_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("actor_membership_id", sa.Uuid(), nullable=False),
        sa.Column("agent_run_id", sa.Uuid(), nullable=False),
        sa.Column("option", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_membership_id"],
            ["memberships.organization_id", "memberships.id"],
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "agent_run_id"],
            ["agent_runs.organization_id", "agent_runs.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("agent_run_id", "option"),
        sa.CheckConstraint("option BETWEEN 1 AND 10", name="option"),
        sa.CheckConstraint(
            "status IN ('PENDING','APPLIED','REJECTED','REVISE','STALE','EXPIRED')"
            " AND (status='PENDING') = (decided_at IS NULL)",
            name="status",
        ),
    )
    op.create_index(
        "uq_workload_reviews_active",
        "workload_reviews",
        ["agent_run_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING','APPLIED')"),
    )
    op.execute("ALTER TABLE workload_reviews OWNER TO migration_owner")
    op.execute("ALTER TABLE workload_reviews ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE workload_reviews FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY owner_only ON workload_reviews USING (
        organization_id = nullif(current_setting('app.organization_id',true),'')::uuid
        AND actor_membership_id = nullif(current_setting('app.membership_id',true),'')::uuid
    )""")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE(status, decided_at) ON workload_reviews TO app_runtime"
    )


def downgrade() -> None:
    op.drop_table("workload_reviews")
