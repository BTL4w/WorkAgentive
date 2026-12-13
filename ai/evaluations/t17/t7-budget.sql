-- psql -v conversation=<uuid> -f t7-budget.sql
-- Cumulative physical reservations at each budget failure in a demo conversation.
-- ALLOCATION earmarks capacity and must not be counted again as consumption.
-- These counts do not reconstruct active time or outstanding child balances.
WITH failures AS (
    SELECT j.conversation_id, j.created_at, e.organization_id, e.orchestration_run_id,
           e.sequence, e.occurred_at, e.safe_code
    FROM assistant_jobs j
    JOIN orchestration_session_events e
      ON e.organization_id = j.organization_id
     AND e.orchestration_run_id = j.orchestration_run_id
    WHERE current_database() = 'wa_p0_demo'
      AND j.organization_id = '2e44cf2b-9150-4af9-a283-6524ad9f1997'
      AND j.conversation_id = :'conversation'::uuid
      AND j.job_type = 'assistant.turn.execute'
      AND e.safe_code IN ('DELEGATION_BUDGET_EXHAUSTED', 'TOOL_BUDGET_DENIED', 'BUDGET_EXHAUSTED')
)
SELECT left(f.conversation_id::text, 8) AS conversation, f.sequence, f.safe_code,
       count(*) FILTER (WHERE u.kind = 'MODEL' AND u.allocation_id IS NULL) AS root_requests,
       count(*) FILTER (WHERE u.kind = 'MODEL') AS total_requests,
       count(*) FILTER (WHERE u.kind IN ('TOOL', 'HANDOFF')) AS tool_calls,
       count(*) FILTER (WHERE u.kind = 'HANDOFF') AS handoffs,
       count(*) FILTER (WHERE u.kind = 'INTERVAL') AS segments,
       max((u.amount->>'segments')::int) FILTER (WHERE u.kind = 'POOL') AS segment_cap
FROM failures f
JOIN orchestration_usage u
  ON u.organization_id = f.organization_id
 AND u.orchestration_run_id = f.orchestration_run_id
 AND u.started_at <= f.occurred_at
GROUP BY f.conversation_id, f.created_at, f.orchestration_run_id, f.sequence, f.safe_code
ORDER BY f.created_at, f.sequence;
