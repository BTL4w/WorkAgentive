"""Scope Specialist Skill admission, revocation and policy history by tenant."""

from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0061_specialist_skill_policy"
down_revision = "0060_retrieve_live_deadline"
branch_labels = None
depends_on = None

_POLICY = "specialist_skill_policies"
_AUDIT = "specialist_skill_policy_audit"
_TENANT = "organization_id = NULLIF(current_setting('app.organization_id', true), '')::uuid"


def _policy_columns() -> tuple[sa.Column[Any], ...]:
    return (
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("ref", sa.Text, nullable=False),
        sa.Column("release_id", sa.Text),
        sa.Column("admit_new", sa.Boolean, nullable=False),
        sa.Column("blocked", sa.Boolean, nullable=False),
        sa.Column("blocked_digests", ARRAY(sa.Text), nullable=False),
        sa.Column("reason_code", sa.String(100), nullable=False),
    )


def upgrade() -> None:
    op.create_table(
        _POLICY,
        *_policy_columns(),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "ref"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("ref ~ '^[a-z][a-z0-9_.-]*@(0|[1-9][0-9]*)$'", name="ref"),
        sa.CheckConstraint("reason_code ~ '^[A-Z][A-Z0-9_]{0,99}$'", name="reason_code"),
    )
    op.create_table(
        _AUDIT,
        *_policy_columns(),
        sa.Column("actor_membership_id", sa.Uuid(), nullable=False),
        sa.Column("old_revision", sa.Integer, nullable=False),
        sa.Column("new_revision", sa.Integer, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("organization_id", "ref", "new_revision"),
        sa.ForeignKeyConstraint(
            ["organization_id", "ref"],
            ["specialist_skill_policies.organization_id", "specialist_skill_policies.ref"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_membership_id"],
            ["memberships.organization_id", "memberships.id"],
            ondelete="RESTRICT",
        ),
    )
    for table in (_POLICY, _AUDIT):
        op.execute(f"ALTER TABLE public.{table} OWNER TO migration_owner")
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT ON public.{table} TO app_runtime")
    op.execute(f"""
        CREATE POLICY tenant_isolation ON public.{_POLICY}
        USING ({_TENANT}) WITH CHECK ({_TENANT})
    """)
    op.execute(f"GRANT INSERT, UPDATE ON public.{_POLICY} TO app_runtime")
    # Only the policy trigger can append. No UPDATE or DELETE policy for either role.
    op.execute(f"CREATE POLICY tenant_isolation ON public.{_AUDIT} FOR SELECT USING ({_TENANT})")
    op.execute(f"""
        CREATE POLICY append_history ON public.{_AUDIT}
        FOR INSERT TO migration_owner WITH CHECK ({_TENANT})
    """)

    # An AFTER trigger skips ON CONFLICT DO NOTHING and rolls back invalid writes atomically.
    op.execute("""
        CREATE FUNCTION public.audit_specialist_skill_policy() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $function$
        DECLARE
            actor uuid := NULLIF(current_setting('app.membership_id', true), '')::uuid;
            active boolean := public.lock_active_membership(NEW.organization_id, actor);
            previous integer := COALESCE(OLD.revision, 0);
        BEGIN
            IF active IS NOT TRUE OR NOT EXISTS (
                SELECT 1 FROM public.memberships m JOIN public.users u ON u.id = m.user_id
                WHERE m.organization_id = NEW.organization_id AND m.id = actor
                  AND m.role = 'ADMIN' AND u.is_active
            ) THEN
                RAISE EXCEPTION 'Active administrator required' USING ERRCODE = '42501';
            END IF;
            IF NEW.revision <> previous + 1 OR (TG_OP = 'UPDATE' AND
                (NEW.organization_id, NEW.ref) <> (OLD.organization_id, OLD.ref)) THEN
                RAISE EXCEPTION 'Invalid policy revision or key' USING ERRCODE = '23514';
            END IF;
            IF array_ndims(NEW.blocked_digests) > 1 OR EXISTS (
                SELECT 1 FROM unnest(NEW.blocked_digests) AS digest
                WHERE digest IS NULL OR digest !~ '^[a-f0-9]{64}$'
            ) THEN
                RAISE EXCEPTION 'Invalid blocked digest' USING ERRCODE = '23514';
            END IF;
            INSERT INTO public.specialist_skill_policy_audit (
                organization_id, ref, actor_membership_id, old_revision, new_revision,
                release_id, admit_new, blocked, blocked_digests, reason_code
            ) VALUES (
                NEW.organization_id, NEW.ref, actor, previous, NEW.revision,
                NEW.release_id, NEW.admit_new, NEW.blocked, NEW.blocked_digests, NEW.reason_code
            );
            RETURN NEW;
        END
        $function$
    """)
    op.execute("ALTER FUNCTION public.audit_specialist_skill_policy() OWNER TO migration_owner")
    op.execute("REVOKE ALL ON FUNCTION public.audit_specialist_skill_policy() FROM PUBLIC")
    op.execute("""
        CREATE TRIGGER audit_specialist_skill_policy
        AFTER INSERT OR UPDATE ON public.specialist_skill_policies
        FOR EACH ROW EXECUTE FUNCTION public.audit_specialist_skill_policy()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_specialist_skill_policy ON public.specialist_skill_policies")
    op.execute("DROP FUNCTION public.audit_specialist_skill_policy()")
    op.drop_table(_AUDIT)
    op.drop_table(_POLICY)
