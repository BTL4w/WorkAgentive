"""Store immutable adaptive-plan reviews and reserve the approved outline projection."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0055_adaptive_planning_review"
down_revision: str | Sequence[str] | None = "20261201_orch_token_usage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("proposal_versions", sa.Column("planning_review", postgresql.JSONB()))
    op.add_column("projects", sa.Column("approved_plan_outline", postgresql.JSONB()))
    op.create_check_constraint(
        "adaptive_review_binding",
        "proposal_versions",
        "(workflow_version = '4.0.0') = (planning_review IS NOT NULL) AND "
        "(planning_review IS NULL OR ("
        "jsonb_typeof(planning_review) = 'object' AND "
        "planning_review->>'schema_version' = 'planning-review.v1' AND "
        "planning_review->'binding'->>'draft_id' = source_draft_id::text AND "
        "planning_review->'binding'->>'draft_version' = source_draft_version::text"
        ") IS TRUE)",
    )
    op.execute("""
        CREATE FUNCTION protect_adaptive_planning_review() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.planning_review IS NOT NULL AND NEW IS DISTINCT FROM OLD THEN
                RAISE EXCEPTION 'adaptive planning reviews are immutable';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER adaptive_planning_review_immutable
        BEFORE UPDATE ON proposal_versions
        FOR EACH ROW EXECUTE FUNCTION protect_adaptive_planning_review();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER adaptive_planning_review_immutable ON proposal_versions")
    op.execute("DROP FUNCTION protect_adaptive_planning_review()")
    op.drop_constraint("adaptive_review_binding", "proposal_versions", type_="check")
    op.drop_column("projects", "approved_plan_outline")
    op.drop_column("proposal_versions", "planning_review")
