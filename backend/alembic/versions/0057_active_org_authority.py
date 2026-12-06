"""Include live organization status in the shared membership authority lock."""

from collections.abc import Sequence

from alembic import op

revision: str = "0057_active_org_authority"
down_revision: str | Sequence[str] | None = "0056_organization_configuration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # CREATE OR REPLACE preserves the existing definer owner and EXECUTE grants.
    op.execute("""
        CREATE OR REPLACE FUNCTION public.lock_active_membership(
            p_organization_id uuid,
            p_membership_id uuid
        ) RETURNS boolean
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $function$
        DECLARE
            member_active boolean;
        BEGIN
            SELECT membership.is_active INTO member_active
            FROM public.memberships AS membership
            WHERE membership.organization_id = p_organization_id
              AND membership.id = p_membership_id
              AND membership.organization_id = NULLIF(
                  current_setting('app.organization_id', true), ''
              )::uuid
            FOR NO KEY UPDATE;
            IF member_active IS DISTINCT FROM true THEN
                RETURN false;
            END IF;

            -- Read status after any wait on the membership lock.
            RETURN EXISTS (
                SELECT 1 FROM public.organization_profiles
                WHERE organization_id = p_organization_id AND status = 'ACTIVE'
            );
        END;
        $function$
    """)


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION public.lock_active_membership(
            p_organization_id uuid,
            p_membership_id uuid
        ) RETURNS boolean
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $function$
            SELECT COALESCE(
                (
                    SELECT membership.is_active
                    FROM public.memberships AS membership
                    WHERE membership.organization_id = p_organization_id
                      AND membership.id = p_membership_id
                      AND membership.organization_id = NULLIF(
                          current_setting('app.organization_id', true), ''
                      )::uuid
                    FOR NO KEY UPDATE
                ),
                false
            )
        $function$
    """)
