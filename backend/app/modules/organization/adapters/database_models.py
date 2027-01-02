"""SQLAlchemy models for organizations and tenant memberships."""

from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.organization.domain.roles import MembershipRole


class OrganizationModel(Base):
    """Tenant root resolved by trusted server-side configuration."""

    __tablename__ = "organizations"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MembershipModel(Base):
    """A user's role inside exactly one organization."""

    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id"),
        UniqueConstraint("organization_id", "id", "user_id", name="uq_membership_owner"),
        UniqueConstraint("organization_id", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    role: Mapped[MembershipRole] = mapped_column(
        SQLAlchemyEnum(MembershipRole, name="membership_role", validate_strings=True)
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrganizationProfileModel(Base):
    """Organization identity fields read within the tenant boundary."""

    __tablename__ = "organization_profiles"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'INACTIVE')", name="status"),
        CheckConstraint(
            "size_range IN ('1_10', '11_50', '51_200', '201_500', '501_1000', '1001_PLUS')",
            name="size_range",
        ),
        CheckConstraint(
            "organization_type IN ('company', 'university', 'research_institution', "
            "'nonprofit', 'government', 'independent_team', 'other')",
            name="organization_type",
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    description: Mapped[str | None] = mapped_column(String(2000))
    industry: Mapped[str | None] = mapped_column(String(120))
    organization_type: Mapped[str | None] = mapped_column(String(24))
    industries: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    business_activities: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    size_range: Mapped[str | None] = mapped_column(String(10))
    logo_url: Mapped[str | None] = mapped_column(String(2048))
    website: Mapped[str | None] = mapped_column(String(2048))
    status: Mapped[str] = mapped_column(String(8), server_default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrganizationSettingsModel(Base):
    """Localization and revision of one organization's configuration."""

    __tablename__ = "organization_settings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "setup_completed_by_membership_id"],
            ["memberships.organization_id", "memberships.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint("revision > 0", name="positive_revision"),
        CheckConstraint(
            """
            num_nonnulls(timezone, default_locale, default_language, date_format, time_format,
                         currency, week_starts_on, setup_completed_by_membership_id)
                = CASE WHEN setup_completed_at IS NULL THEN 0 ELSE 8 END
            """,
            name="setup_fields",
        ),
        CheckConstraint(
            "(default_locale, default_language) IN (('vi-VN', 'vi'), ('en-US', 'en'))",
            name="locale_language",
        ),
        CheckConstraint(
            "date_format IN ('DD/MM/YYYY', 'MM/DD/YYYY', 'YYYY-MM-DD')",
            name="date_format",
        ),
        CheckConstraint("time_format IN ('12h', '24h')", name="time_format"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("week_starts_on BETWEEN 1 AND 7", name="week_starts_on"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    timezone: Mapped[str | None] = mapped_column(String(100))
    default_locale: Mapped[str | None] = mapped_column(String(5))
    default_language: Mapped[str | None] = mapped_column(String(2))
    date_format: Mapped[str | None] = mapped_column(String(10))
    time_format: Mapped[str | None] = mapped_column(String(3))
    currency: Mapped[str | None] = mapped_column(String(3))
    week_starts_on: Mapped[int | None] = mapped_column(SmallInteger)
    revision: Mapped[int] = mapped_column(server_default=text("1"))
    setup_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    setup_completed_by_membership_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkspaceModel(Base):
    """The default Workspace of an organization in V1."""

    __tablename__ = "workspaces"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), unique=True
    )
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HolidayCalendarVersionModel(Base):
    """A version of a shared, published holiday calendar."""

    __tablename__ = "holiday_calendar_versions"
    __table_args__ = (
        UniqueConstraint("calendar_key", "version"),
        CheckConstraint("version > 0", name="positive_version"),
        CheckConstraint("coverage_start <= coverage_end", name="coverage_order"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    calendar_key: Mapped[str] = mapped_column(String(32))
    version: Mapped[int]
    name: Mapped[str] = mapped_column(String(160))
    coverage_start: Mapped[date]
    coverage_end: Mapped[date]
    source_reference: Mapped[str] = mapped_column(Text)


class HolidayCalendarDateModel(Base):
    """One holiday in a published calendar version."""

    __tablename__ = "holiday_calendar_dates"

    holiday_calendar_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("holiday_calendar_versions.id", ondelete="CASCADE"), primary_key=True
    )
    local_date: Mapped[date] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(160))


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


class OrganizationWorkingCalendarModel(Base):
    """Weekly working hours and optional holiday version for the organization."""

    __tablename__ = "organization_working_calendars"
    __table_args__ = (
        CheckConstraint(
            "public.organization_weekdays_are_valid(working_days)", name="iso_working_days"
        ),
        CheckConstraint(_WORKING_INTERVAL, name="working_interval"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organization_settings.organization_id", ondelete="CASCADE"), primary_key=True
    )
    working_days: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger))
    working_hours_start: Mapped[time]
    working_hours_end: Mapped[time]
    break_start: Mapped[time | None]
    break_end: Mapped[time | None]
    holiday_calendar_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("holiday_calendar_versions.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrganizationCalendarExceptionModel(Base):
    """Override the weekly hours or close one organization-local date."""

    __tablename__ = "organization_calendar_exceptions"
    __table_args__ = (
        CheckConstraint(
            f"""
            (kind = 'WORKING' AND ({_WORKING_INTERVAL}))
            OR (
                kind = 'NON_WORKING'
                AND working_hours_start IS NULL AND working_hours_end IS NULL
                AND break_start IS NULL AND break_end IS NULL
            )
            """,
            name="exception_interval",
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organization_working_calendars.organization_id", ondelete="CASCADE"),
        primary_key=True,
    )
    local_date: Mapped[date] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(11))
    label: Mapped[str | None] = mapped_column(String(160))
    working_hours_start: Mapped[time | None]
    working_hours_end: Mapped[time | None]
    break_start: Mapped[time | None]
    break_end: Mapped[time | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
