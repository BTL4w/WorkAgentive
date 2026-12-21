"""Allow fenced inline recovery for Work 1.7 alongside Work 1.4 and 1.6."""

from alembic import op

revision = "0064_work_goal_recovery"
down_revision = "0063_work_adaptive_recovery"
branch_labels = None
depends_on = None

_PREVIOUS = "child.agent_id='work_intelligence' AND child.agent_version IN ('1.4.0','1.6.0')"
_GOAL = "child.agent_id='work_intelligence' AND child.agent_version IN ('1.4.0','1.6.0','1.7.0')"


def _change_guard(before: str, after: str) -> None:
    # Preserve every other takeover condition installed by 0059 through 0063.
    op.execute(f"""
        DO $migration$
        DECLARE definition text;
        BEGIN
            definition := pg_get_functiondef(
                'guard_orchestration_interval_takeover()'::regprocedure);
            IF cardinality(string_to_array(definition, $before${before}$before$)) <> 2 THEN
                RAISE EXCEPTION 'Unexpected interval guard definition';
            END IF;
            EXECUTE replace(definition, $before${before}$before$, $after${after}$after$);
        END
        $migration$;
    """)


def upgrade() -> None:
    _change_guard(_PREVIOUS, _GOAL)


def downgrade() -> None:
    _change_guard(_GOAL, _PREVIOUS)
