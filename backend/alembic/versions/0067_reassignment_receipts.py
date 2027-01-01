"""Append-only decisions on assistant reassignments."""

import sqlalchemy as sa
from alembic import op

revision = "0067_reassignment_receipts"
down_revision = "0066_week_move_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reassignment_receipts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("actor_membership_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("agent_run_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("applied_version", sa.Integer()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_membership_id"],
            ["memberships.organization_id", "memberships.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('APPLIED','REJECTED','REVISE','STALE','EXPIRED')", name="status"
        ),
        sa.CheckConstraint("(status='APPLIED') = (applied_version IS NOT NULL)", name="receipt"),
    )
    op.execute("ALTER TABLE reassignment_receipts OWNER TO migration_owner")
    op.execute("ALTER TABLE reassignment_receipts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE reassignment_receipts FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY owner_only ON reassignment_receipts USING (
        organization_id = nullif(current_setting('app.organization_id',true),'')::uuid
        AND actor_membership_id = nullif(current_setting('app.membership_id',true),'')::uuid
    )""")
    op.execute("GRANT SELECT, INSERT ON reassignment_receipts TO app_runtime")


def downgrade() -> None:
    op.drop_table("reassignment_receipts")
