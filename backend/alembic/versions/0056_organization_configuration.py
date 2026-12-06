"""Add tenant-scoped organization configuration and bootstrap default workspaces.

Revision ID: 0056_organization_configuration
Revises: 0055_adaptive_planning_review
Create Date: 2026-12-06 11:07:17.393150
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0056_organization_configuration"
down_revision: str | Sequence[str] | None = "0055_adaptive_planning_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TENANT_TABLES = (
    "organization_profiles",
    "organization_settings",
    "workspaces",
    "organization_working_calendars",
    "organization_calendar_exceptions",
)
_CATALOG_TABLES = ("holiday_calendar_versions", "holiday_calendar_dates")
_TENANT_PREDICATE = (
    "organization_id = NULLIF(current_setting('app.organization_id', true), '')::uuid"
)
_RUNTIME_UPDATES = {
    "organization_profiles": "description, industry, size_range, logo_url, website, updated_at",
    "organization_settings": (
        "timezone, default_locale, default_language, date_format, time_format, currency, "
        "week_starts_on, revision, setup_completed_at, setup_completed_by_membership_id, updated_at"
    ),
    "workspaces": "name, updated_at",
    "organization_working_calendars": (
        "working_days, working_hours_start, working_hours_end, break_start, break_end, "
        "holiday_calendar_version_id, updated_at"
    ),
    "organization_calendar_exceptions": (
        "kind, label, working_hours_start, working_hours_end, break_start, break_end, updated_at"
    ),
}


_WORKING_INTERVAL = """
    working_hours_start IS NOT NULL AND working_hours_end IS NOT NULL
    AND working_hours_start < working_hours_end AND working_hours_end < TIME '24:00'
    AND extract(second FROM working_hours_start) = 0
    AND extract(second FROM working_hours_end) = 0
    AND (
        (break_start IS NULL AND break_end IS NULL)
        OR (
            break_start IS NOT NULL AND break_end IS NOT NULL
            AND working_hours_start <= break_start AND break_start < break_end
            AND break_end <= working_hours_end
            AND (working_hours_start < break_start OR break_end < working_hours_end)
            AND extract(second FROM break_start) = 0 AND extract(second FROM break_end) = 0
        )
    )
"""


def _create_tables() -> None:
    op.create_table(
        "holiday_calendar_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("calendar_key", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("coverage_start", sa.Date(), nullable=False),
        sa.Column("coverage_end", sa.Date(), nullable=False),
        sa.Column("source_reference", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "coverage_start <= coverage_end",
            name=op.f("ck_holiday_calendar_versions_coverage_order"),
        ),
        sa.CheckConstraint(
            "version > 0", name=op.f("ck_holiday_calendar_versions_positive_version")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_holiday_calendar_versions")),
        sa.UniqueConstraint(
            "calendar_key",
            "version",
            name=op.f("uq_holiday_calendar_versions_calendar_key_version"),
        ),
    )
    op.create_table(
        "holiday_calendar_dates",
        sa.Column("holiday_calendar_version_id", sa.Uuid(), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("label", sa.String(length=160), nullable=False),
        sa.ForeignKeyConstraint(
            ["holiday_calendar_version_id"],
            ["holiday_calendar_versions.id"],
            name=op.f(
                "fk_holiday_calendar_dates_holiday_calendar_version_id_holiday_calendar_versions"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "holiday_calendar_version_id", "local_date", name=op.f("pk_holiday_calendar_dates")
        ),
    )
    op.create_table(
        "organization_profiles",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("industry", sa.String(length=120), nullable=True),
        sa.Column("size_range", sa.String(length=10), nullable=True),
        sa.Column("logo_url", sa.String(length=2048), nullable=True),
        sa.Column("website", sa.String(length=2048), nullable=True),
        sa.Column("status", sa.String(length=8), server_default="ACTIVE", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "size_range IN ('1_10', '11_50', '51_200', '201_500', '501_1000', '1001_PLUS')",
            name=op.f("ck_organization_profiles_size_range"),
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE')", name=op.f("ck_organization_profiles_status")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_organization_profiles_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("organization_id", name=op.f("pk_organization_profiles")),
    )
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_workspaces_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspaces")),
        sa.UniqueConstraint("organization_id", name=op.f("uq_workspaces_organization_id")),
    )
    op.create_table(
        "organization_settings",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("timezone", sa.String(length=100), nullable=True),
        sa.Column("default_locale", sa.String(length=5), nullable=True),
        sa.Column("default_language", sa.String(length=2), nullable=True),
        sa.Column("date_format", sa.String(length=10), nullable=True),
        sa.Column("time_format", sa.String(length=3), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("week_starts_on", sa.SmallInteger(), nullable=True),
        sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("setup_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("setup_completed_by_membership_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(default_locale, default_language) IN (('vi-VN', 'vi'), ('en-US', 'en'))",
            name=op.f("ck_organization_settings_locale_language"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_organization_settings_currency")
        ),
        sa.CheckConstraint(
            "date_format IN ('DD/MM/YYYY', 'MM/DD/YYYY', 'YYYY-MM-DD')",
            name=op.f("ck_organization_settings_date_format"),
        ),
        sa.CheckConstraint(
            "time_format IN ('12h', '24h')", name=op.f("ck_organization_settings_time_format")
        ),
        sa.CheckConstraint(
            """
            num_nonnulls(timezone, default_locale, default_language, date_format, time_format,
                         currency, week_starts_on, setup_completed_by_membership_id)
                = CASE WHEN setup_completed_at IS NULL THEN 0 ELSE 8 END
            """,
            name=op.f("ck_organization_settings_setup_fields"),
        ),
        sa.CheckConstraint("revision > 0", name=op.f("ck_organization_settings_positive_revision")),
        sa.CheckConstraint(
            "week_starts_on BETWEEN 1 AND 7", name=op.f("ck_organization_settings_week_starts_on")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_organization_settings_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("organization_id", name=op.f("pk_organization_settings")),
    )
    op.create_table(
        "organization_working_calendars",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("working_days", postgresql.ARRAY(sa.SmallInteger()), nullable=False),
        sa.Column("working_hours_start", sa.Time(), nullable=False),
        sa.Column("working_hours_end", sa.Time(), nullable=False),
        sa.Column("break_start", sa.Time(), nullable=True),
        sa.Column("break_end", sa.Time(), nullable=True),
        sa.Column("holiday_calendar_version_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _WORKING_INTERVAL, name=op.f("ck_organization_working_calendars_working_interval")
        ),
        sa.CheckConstraint(
            "public.organization_weekdays_are_valid(working_days)",
            name=op.f("ck_organization_working_calendars_iso_working_days"),
        ),
        sa.ForeignKeyConstraint(
            ["holiday_calendar_version_id"],
            ["holiday_calendar_versions.id"],
            name=op.f(
                "fk_organization_working_calendars_holiday_calendar_version_id_holiday_calendar_versions"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization_settings.organization_id"],
            name=op.f("fk_organization_working_calendars_organization_id_organization_settings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("organization_id", name=op.f("pk_organization_working_calendars")),
    )
    op.create_table(
        "organization_calendar_exceptions",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=11), nullable=False),
        sa.Column("label", sa.String(length=160), nullable=True),
        sa.Column("working_hours_start", sa.Time(), nullable=True),
        sa.Column("working_hours_end", sa.Time(), nullable=True),
        sa.Column("break_start", sa.Time(), nullable=True),
        sa.Column("break_end", sa.Time(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"""
            (kind = 'WORKING' AND ({_WORKING_INTERVAL}))
            OR (
                kind = 'NON_WORKING'
                AND working_hours_start IS NULL AND working_hours_end IS NULL
                AND break_start IS NULL AND break_end IS NULL
            )
            """,
            name=op.f("ck_organization_calendar_exceptions_exception_interval"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization_working_calendars.organization_id"],
            name=op.f(
                "fk_organization_calendar_exceptions_organization_id_organization_working_calendars"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "organization_id", "local_date", name=op.f("pk_organization_calendar_exceptions")
        ),
    )


def _provision_organizations() -> None:
    # Serialize root inserts until both the backfill and the trigger are installed.
    op.execute("LOCK TABLE public.organizations IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        INSERT INTO public.organization_profiles (organization_id)
        SELECT id FROM public.organizations
    """)
    op.execute("""
        INSERT INTO public.organization_settings (organization_id)
        SELECT id FROM public.organizations
    """)
    op.execute("""
        INSERT INTO public.workspaces (organization_id, name)
        SELECT id, left(name, 120) FROM public.organizations
    """)
    op.execute("""
        CREATE FUNCTION public.bootstrap_organization_configuration() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        SET app.organization_id = ''
        AS $bootstrap$
        BEGIN
            -- The function-local setting restores the caller's tenant on return.
            PERFORM set_config('app.organization_id', NEW.id::text, true);
            INSERT INTO public.organization_profiles (organization_id) VALUES (NEW.id);
            INSERT INTO public.organization_settings (organization_id) VALUES (NEW.id);
            INSERT INTO public.workspaces (organization_id, name)
                VALUES (NEW.id, left(NEW.name, 120));
            RETURN NEW;
        END;
        $bootstrap$
    """)
    op.execute("""
        ALTER FUNCTION public.bootstrap_organization_configuration() OWNER TO migration_owner
    """)
    op.execute("REVOKE ALL ON FUNCTION public.bootstrap_organization_configuration() FROM PUBLIC")
    op.execute("""
        CREATE TRIGGER bootstrap_organization_configuration
        AFTER INSERT ON public.organizations
        FOR EACH ROW EXECUTE FUNCTION public.bootstrap_organization_configuration()
    """)


def _apply_permissions() -> None:
    for table in (*_TENANT_TABLES, *_CATALOG_TABLES):
        op.execute(f"ALTER TABLE public.{table} OWNER TO migration_owner")
        op.execute(f"GRANT SELECT ON public.{table} TO app_runtime")
    for table in _TENANT_TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON public.{table}
            USING ({_TENANT_PREDICATE}) WITH CHECK ({_TENANT_PREDICATE})
        """)
        op.execute(f"GRANT UPDATE ({_RUNTIME_UPDATES[table]}) ON public.{table} TO app_runtime")

    op.execute("GRANT INSERT ON public.organization_working_calendars TO app_runtime")
    op.execute("GRANT INSERT, DELETE ON public.organization_calendar_exceptions TO app_runtime")


def upgrade() -> None:
    """Create organization configuration, tenant policies and bootstrap."""
    op.execute("""
        CREATE FUNCTION public.organization_weekdays_are_valid(days smallint[]) RETURNS boolean
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
        SET search_path = pg_catalog
        AS $weekdays$
            SELECT cardinality(days) BETWEEN 1 AND 7
                AND days = ARRAY(
                    SELECT DISTINCT weekday
                    FROM unnest(days) AS weekdays(weekday)
                    WHERE weekday BETWEEN 1 AND 7
                    ORDER BY weekday
                )
        $weekdays$
    """)
    op.execute("""
        ALTER FUNCTION public.organization_weekdays_are_valid(smallint[]) OWNER TO migration_owner
    """)
    op.execute(
        "REVOKE ALL ON FUNCTION public.organization_weekdays_are_valid(smallint[]) FROM PUBLIC"
    )
    op.execute("""
        GRANT EXECUTE ON FUNCTION public.organization_weekdays_are_valid(smallint[]) TO app_runtime
    """)
    _create_tables()
    _provision_organizations()
    # Install after the backfill so no deferred checks block the remaining table DDL.
    # Defer attribution checks so tenant teardown can delete memberships first.
    op.create_foreign_key(
        op.f(
            "fk_organization_settings_organization_id_setup_completed_by_membership_id_memberships"
        ),
        "organization_settings",
        "memberships",
        ["organization_id", "setup_completed_by_membership_id"],
        ["organization_id", "id"],
        deferrable=True,
        initially="DEFERRED",
    )
    _apply_permissions()


def downgrade() -> None:
    """Remove the bootstrap and the seven configuration tables."""
    op.execute("DROP TRIGGER bootstrap_organization_configuration ON public.organizations")
    op.execute("DROP FUNCTION public.bootstrap_organization_configuration()")
    op.drop_table("organization_calendar_exceptions")
    op.drop_table("organization_working_calendars")
    op.execute("DROP FUNCTION public.organization_weekdays_are_valid(smallint[])")
    op.drop_table("organization_settings")
    op.drop_table("workspaces")
    op.drop_table("organization_profiles")
    op.drop_table("holiday_calendar_dates")
    op.drop_table("holiday_calendar_versions")
