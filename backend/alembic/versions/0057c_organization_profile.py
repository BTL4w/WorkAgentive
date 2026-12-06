"""Add optional organization type, industries and business activities."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0057c_organization_profile"
down_revision: str | Sequence[str] | None = "0057b_organization_rename"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organization_profiles", sa.Column("organization_type", sa.String(24)))
    for column in ("industries", "business_activities"):
        op.add_column(
            "organization_profiles",
            sa.Column(
                column, ARRAY(sa.Text), server_default=sa.text("'{}'::text[]"), nullable=False
            ),
        )
    op.create_check_constraint(
        op.f("ck_organization_profiles_organization_type"),
        "organization_profiles",
        "organization_type IN ('company', 'university', 'research_institution', "
        "'nonprofit', 'government', 'independent_team', 'other')",
    )
    op.execute("""
        UPDATE public.organization_profiles SET industries = ARRAY[industry::text]
        WHERE industry IS NOT NULL
    """)
    op.execute("""
        CREATE FUNCTION public.sync_organization_profile_industry() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, pg_temp
        AS $function$
        BEGIN
            IF NEW.industries IS NOT DISTINCT FROM OLD.industries
                AND NEW.industry IS DISTINCT FROM OLD.industry THEN
                NEW.industries := OLD.industries[2:];
                IF NEW.industry IS NOT NULL THEN
                    NEW.industries := ARRAY[NEW.industry::text]
                        || array_remove(NEW.industries, NEW.industry::text);
                END IF;
            END IF;
            NEW.industry := NEW.industries[1];
            RETURN NEW;
        END;
        $function$
    """)
    op.execute("""
        ALTER FUNCTION public.sync_organization_profile_industry() OWNER TO migration_owner
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION public.sync_organization_profile_industry() FROM PUBLIC
    """)
    op.execute("""
        CREATE TRIGGER sync_organization_profile_industry
        BEFORE UPDATE OF industry, industries ON public.organization_profiles
        FOR EACH ROW EXECUTE FUNCTION public.sync_organization_profile_industry()
    """)
    op.execute("""
        GRANT UPDATE (organization_type, industries, business_activities)
        ON public.organization_profiles TO app_runtime
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER sync_organization_profile_industry ON public.organization_profiles")
    op.execute("DROP FUNCTION public.sync_organization_profile_industry()")
    op.drop_constraint(
        op.f("ck_organization_profiles_organization_type"),
        "organization_profiles",
        type_="check",
    )
    for column in ("business_activities", "industries", "organization_type"):
        op.drop_column("organization_profiles", column)
