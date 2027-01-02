-- psql -v conversation_id=... -f metrics.sql
-- A missing settlement is not a zero-token response.
SELECT t.id AS turn_id, r.status, r.stop_reason,
       round(extract(epoch FROM r.completed_at - r.created_at), 2) AS seconds,
       count(u.operation_id) AS model_requests,
       count(u.settled) AS settled_requests,
       array_agg((u.settled->>'input_tokens')::bigint ORDER BY u.started_at, u.operation_id)
           FILTER (WHERE u.operation_id IS NOT NULL) AS input_by_request,
       sum((u.settled->>'input_tokens')::bigint) AS input_tokens,
       sum((u.settled->>'output_tokens')::bigint) AS output_tokens
FROM assistant_turns t
JOIN orchestration_runs r ON r.turn_id = t.id AND r.organization_id = t.organization_id
LEFT JOIN orchestration_usage u ON u.orchestration_run_id = r.id
      AND u.organization_id = r.organization_id AND u.kind = 'MODEL'
WHERE t.conversation_id = :'conversation_id'::uuid
GROUP BY t.id, r.id
ORDER BY r.created_at;

-- Compare Planning's individual checks with Assignment's selected plan.
SELECT t.id AS turn_id, a.agent_id, a.status,
       a.typed_output #> '{typed_output,exploration,trials}' AS trials,
       a.typed_output #> '{typed_output,transfer_scope}' AS scope,
       a.typed_output #> '{typed_output,previous_option}' AS requested_option,
       w.option AS reviewed_option, w.status AS review_status
FROM assistant_turns t
JOIN orchestration_runs r ON r.turn_id = t.id AND r.organization_id = t.organization_id
JOIN agent_runs a ON a.orchestration_run_id = r.id AND a.organization_id = t.organization_id
LEFT JOIN workload_reviews w ON w.agent_run_id = a.id AND w.organization_id = t.organization_id
      AND w.actor_membership_id = t.actor_membership_id
WHERE t.conversation_id = :'conversation_id'::uuid
      AND a.agent_id IN ('assignment', 'planning')
ORDER BY a.created_at, w.created_at;

-- Match a local worker profile by time. Only compare isolated, serial runs.
SELECT t.id AS turn_id, extract(epoch FROM u.started_at) AS started,
       u.settled->>'input_tokens' AS input_tokens,
       u.settled->>'output_tokens' AS output_tokens
FROM assistant_turns t
JOIN orchestration_runs r ON r.turn_id = t.id AND r.organization_id = t.organization_id
JOIN orchestration_usage u ON u.orchestration_run_id = r.id
     AND u.organization_id = r.organization_id AND u.kind = 'MODEL'
WHERE t.conversation_id = :'conversation_id'::uuid
ORDER BY u.started_at, u.operation_id;

-- Inspect tool outcomes without disclosing arguments or conversation text.
SELECT t.id AS turn_id, e.sequence, e.kind, e.tool_reference, e.settlement_status, e.safe_code
FROM assistant_turns t
JOIN orchestration_runs r ON r.turn_id = t.id AND r.organization_id = t.organization_id
JOIN orchestration_session_events e ON e.orchestration_run_id = r.id
     AND e.organization_id = r.organization_id
WHERE t.conversation_id = :'conversation_id'::uuid
  AND (e.safe_code IS NOT NULL OR e.tool_reference IS NOT NULL)
ORDER BY r.created_at, e.sequence;
