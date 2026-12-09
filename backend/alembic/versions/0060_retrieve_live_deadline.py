"""Allow the longer Retrieve 1.3 deadline without renewing existing leases."""

from alembic import op

revision = "0060_retrieve_live_deadline"
down_revision = "0059_retrieve_interval_recovery"
branch_labels = None
depends_on = None

_TABLE = "retrieval_run_budgets"
_OLD_VERSION_CHECK = "h.target_agent_version='1.2.0'"
_LIVE_VERSION_CHECK = "h.target_agent_version IN ('1.2.0','1.3.0')"


def _set_deadline(seconds: int) -> None:
    name = op.f("ck_retrieval_run_budgets_deadline")
    op.drop_constraint(name, _TABLE, type_="check")
    op.create_check_constraint(
        name, _TABLE, f"deadline>started_at AND deadline<=started_at+interval '{seconds} seconds'"
    )


def _replace_version_check(old: str, new: str) -> None:
    # Preserve all job, tenant, lease and settled-invocation checks from 0059.
    op.execute(f"""
        DO $migration$
        DECLARE definition text;
        BEGIN
            definition := pg_get_functiondef(
                'guard_orchestration_interval_takeover()'::regprocedure
            );
            IF position($before${old}$before$ IN definition) = 0 THEN
                RAISE EXCEPTION 'Unexpected Retrieve interval guard definition';
            END IF;
            EXECUTE replace(definition, $before${old}$before$, $after${new}$after$);
        END
        $migration$;
    """)


def upgrade() -> None:
    _set_deadline(90)
    _replace_version_check(_OLD_VERSION_CHECK, _LIVE_VERSION_CHECK)


def downgrade() -> None:
    _set_deadline(40)
    _replace_version_check(_LIVE_VERSION_CHECK, _OLD_VERSION_CHECK)
