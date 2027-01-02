"""MCP grants

Revision ID: 0070_mcp_grants
Revises: 0069_workload_reviews
Create Date: 2027-01-02 05:07:53.449450
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0070_mcp_grants"
down_revision: str | Sequence[str] | None = "0069_workload_reviews"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply the schema change."""
    op.create_unique_constraint(
        "uq_membership_owner", "memberships", ["organization_id", "id", "user_id"]
    )
    op.create_table(
        "mcp_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("issuer", sa.String(length=512), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("client_id", sa.String(length=255), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id", "membership_id", "user_id"],
            ["memberships.organization_id", "memberships.id", "memberships.user_id"],
            name=op.f("fk_mcp_grants_organization_id_membership_id_user_id_memberships"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_grants")),
    )
    op.create_index(
        "uq_active_mcp_identity",
        "mcp_grants",
        ["issuer", "subject", "client_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.execute("ALTER TABLE mcp_grants OWNER TO migration_owner")
    op.execute("ALTER TABLE mcp_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE mcp_grants FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY owner_only ON mcp_grants USING (
        organization_id = nullif(current_setting('app.organization_id',true),'')::uuid
        AND membership_id = nullif(current_setting('app.membership_id',true),'')::uuid
    )""")
    # OAuth lookup precedes tenant resolution. Only the verified triple is visible.
    op.execute("""CREATE POLICY oauth_lookup ON mcp_grants FOR SELECT USING (
        issuer = current_setting('app.mcp_issuer', true)
        AND subject = current_setting('app.mcp_subject', true)
        AND client_id = current_setting('app.mcp_client', true)
    )""")
    op.execute("""CREATE POLICY retire_expired ON mcp_grants FOR UPDATE USING (
        issuer = current_setting('app.mcp_issuer', true)
        AND subject = current_setting('app.mcp_subject', true)
        AND client_id = current_setting('app.mcp_client', true)
        AND expires_at <= now()
    ) WITH CHECK (revoked_at IS NOT NULL)""")
    op.execute("GRANT SELECT, INSERT, UPDATE(revoked_at) ON mcp_grants TO app_runtime")


def downgrade() -> None:
    """Reverse the schema change when the revision supports it."""
    op.drop_index(
        "uq_active_mcp_identity",
        table_name="mcp_grants",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.drop_table("mcp_grants")
    op.drop_constraint("uq_membership_owner", "memberships", type_="unique")
