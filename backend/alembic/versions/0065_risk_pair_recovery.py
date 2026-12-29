"""Fence takeover of an interrupted, task-bound Risk 1.2 pair member."""

from alembic import op

revision = "0065_risk_pair_recovery"
down_revision = "0064_work_goal_recovery"
branch_labels = None
depends_on = None

# Extend only the interval choices inside the existing live job and lease check.
_ANCHOR = "OLD.allocation_id IS NULL AND OLD.operation_id=substring("
_RISK = (
    """
    OLD.allocation_id IS NOT NULL
    AND state.prompt_version IN ('orchestrator-tool-loop.v23','orchestrator-tool-loop.v24')
    AND EXISTS (
      SELECT 1 FROM orchestration_session_events e
      JOIN orchestration_session_payloads p ON p.organization_id=e.organization_id
        AND p.orchestration_run_id=e.orchestration_run_id AND p.id=e.payload_id
        AND p.expires_at>clock_timestamp() AND p.kind='TOOL_ARGUMENTS'
        AND p.body->'batch'->>'id'=e.correlation_id::text
        AND p.body->'batch'->'delegation'->>'size'='2'
        AND p.body->'batch'->'delegation'->>'allocation_id'=OLD.allocation_id::text
        AND p.body->'arguments'->>'agent_id'='risk'
      JOIN orchestration_usage a ON a.organization_id=e.organization_id
        AND a.orchestration_run_id=e.orchestration_run_id AND a.operation_id=OLD.allocation_id
        AND a.kind='ALLOCATION' AND NOT a.closed
      JOIN orchestration_usage charge ON charge.organization_id=e.organization_id
        AND charge.orchestration_run_id=e.orchestration_run_id
        AND charge.operation_id=e.invocation_id AND charge.kind='HANDOFF' AND NOT charge.closed
      JOIN agent_handoffs h ON h.organization_id=e.organization_id
        AND h.orchestration_run_id=e.orchestration_run_id
        AND h.step_id='delegate:' || e.invocation_id::text
        AND h.target_agent_id='risk' AND h.target_agent_version='1.2.0'
        AND h.capability='orchestration.goal'
        AND (jsonb_array_length(h.context_references)=1 OR (
          jsonb_array_length(h.context_references)=2
          AND p.body->'arguments'->>'evidence_set_ref' IS NOT NULL
          AND h.context_references->0->>'resource_type'='TASK'
          AND h.context_references->1->>'resource_type'='RISK_CONTEXT'
          AND h.context_references->1->>'organization_id'=e.organization_id::text
          AND h.context_references->1->>'resource_id'=h.context_references->0->>'resource_id'
          AND h.context_references->1->>'version'=h.context_references->0->>'version'
          AND h.context_references->1->>'fingerprint' IS NOT NULL
        ))
        AND h.context_references->0->>'resource_type' IN ('TASK','RISK_CONTEXT')
        AND h.context_references->0->>'organization_id'=e.organization_id::text
        AND h.context_references->0->>'reference_id'
            =p.body->'arguments'->'context_ref_ids'->>0
      JOIN agent_runs child ON child.organization_id=h.organization_id
        AND child.orchestration_run_id=h.orchestration_run_id
        AND child.inbound_handoff_id=h.id AND child.agent_id=h.target_agent_id
        AND child.agent_version=h.target_agent_version AND child.status='RUNNING'
        AND child.capability=h.capability
      WHERE e.organization_id=OLD.organization_id
        AND e.orchestration_run_id=OLD.orchestration_run_id
        AND e.kind='tool.requested' AND e.tool_reference='delegate_agent@2'
        AND EXISTS (
          SELECT 1 FROM orchestration_session_events started
          WHERE started.organization_id=e.organization_id
            AND started.orchestration_run_id=e.orchestration_run_id
            AND started.invocation_id=e.invocation_id AND started.kind='tool.started'
        )
        AND NOT EXISTS (
          SELECT 1 FROM orchestration_session_events done
          WHERE done.organization_id=e.organization_id
            AND done.orchestration_run_id=e.orchestration_run_id
            AND done.invocation_id=e.invocation_id AND done.settlement_status IS NOT NULL
        )
    )
) OR (
    """
    + _ANCHOR
)


def _change_guard(before: str, after: str) -> None:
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
    _change_guard(_ANCHOR, _RISK)


def downgrade() -> None:
    _change_guard(_RISK, _ANCHOR)
