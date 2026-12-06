"""Raise storage ceilings for Retrieve tool-loop runs."""

from alembic import op

revision = "0058_retrieve_tool_loop_budget"
down_revision = "0057c_organization_profile"
branch_labels = None
depends_on = None

_TABLE = "retrieval_run_budgets"
_CAP_CHANGES = {
    "queries": (2, 3),
    "provider_requests": (8, 10),
    "tool_calls": (8, 10),
    "nodes": (12, 16),
    "model_attempts": (2, 5),
    "input_tokens": (12000, 32000),
    "output_tokens": (3200, 6400),
}


def _set_limits(version: int, seconds: int) -> None:
    deadline = op.f("ck_retrieval_run_budgets_deadline")
    op.drop_constraint(deadline, _TABLE, type_="check")
    op.create_check_constraint(
        deadline,
        _TABLE,
        f"deadline>started_at AND deadline<=started_at+interval '{seconds} seconds'",
    )
    for key, ceilings in _CAP_CHANGES.items():
        name = op.f(f"ck_retrieval_run_budgets_cap_{key}")
        op.drop_constraint(name, _TABLE, type_="check")
        op.create_check_constraint(
            name,
            _TABLE,
            f"caps ? '{key}' AND reserved ? '{key}' "
            f"AND jsonb_typeof(caps->'{key}')='number' "
            f"AND jsonb_typeof(reserved->'{key}')='number' "
            f"AND (caps->>'{key}')::int BETWEEN 0 AND {ceilings[version]} "
            f"AND (reserved->>'{key}')::int BETWEEN 0 AND (caps->>'{key}')::int",
        )


def upgrade() -> None:
    _set_limits(1, 40)


def downgrade() -> None:
    _set_limits(0, 25)
