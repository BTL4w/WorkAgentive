from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKeyConstraint, Index, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Grant(Base):
    __tablename__ = "mcp_grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "membership_id", "user_id"],
            ["memberships.organization_id", "memberships.id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        Index(
            "uq_active_mcp_identity",
            "issuer",
            "subject",
            "client_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    organization_id: Mapped[UUID]
    membership_id: Mapped[UUID]
    user_id: Mapped[UUID]
    issuer: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(String(255))
    client_id: Mapped[str] = mapped_column(String(255))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
