"""Allow active administrators to rename their current organization."""

from collections.abc import Sequence

from alembic import op

revision: str = "0057b_organization_rename"
down_revision: str | Sequence[str] | None = "0057_active_org_authority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.rename_current_organization(p_name text, p_at timestamptz)
        RETURNS boolean
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $function$
        DECLARE
            tenant_id uuid := NULLIF(current_setting('app.organization_id', true), '')::uuid;
            actor_id uuid := NULLIF(current_setting('app.membership_id', true), '')::uuid;
        BEGIN
            IF tenant_id IS NULL OR actor_id IS NULL OR p_at IS NULL OR p_name IS NULL
                OR char_length(p_name) NOT BETWEEN 1 AND 255
                OR p_name ~ '^[[:space:]]|[[:space:]]$' THEN
                RETURN false;
            END IF;

            IF NOT public.lock_active_membership(tenant_id, actor_id) THEN
                RETURN false;
            END IF;

            UPDATE public.organizations AS organization
            SET name = p_name, updated_at = p_at
            WHERE organization.id = tenant_id
              AND EXISTS (
                SELECT 1
                FROM public.memberships AS membership
                JOIN public.users AS account ON account.id = membership.user_id
                WHERE membership.organization_id = tenant_id
                  AND membership.id = actor_id
                  AND membership.role = 'ADMIN'
                  AND account.is_active
              );

            RETURN FOUND;
        END;
        $function$
    """)
    op.execute("""
        ALTER FUNCTION public.rename_current_organization(text, timestamptz)
        OWNER TO migration_owner
    """)
    op.execute(
        "REVOKE ALL ON FUNCTION public.rename_current_organization(text, timestamptz) FROM PUBLIC"
    )
    op.execute("""
        GRANT EXECUTE ON FUNCTION public.rename_current_organization(text, timestamptz)
        TO app_runtime
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.rename_current_organization(text, timestamptz)")
