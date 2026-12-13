-- psql -v conversation=<uuid> -f t12-budget.sql on the isolated demo.
-- Counts are per orchestration run. ALLOCATION is not physical consumption.
-- Job completion includes retries and publication. It is not an expiry event.
WITH runs AS (
    SELECT organization_id, orchestration_run_id, conversation_id,
           sum(attempt_count) AS attempts, max(updated_at) AS finished
    FROM assistant_jobs
    WHERE current_database() = 'wa_p0_demo'
      AND organization_id = '2e44cf2b-9150-4af9-a283-6524ad9f1997'
      AND conversation_id = :'conversation'::uuid
      AND job_type = 'assistant.turn.execute'
    GROUP BY organization_id, orchestration_run_id, conversation_id
), usage AS (
    SELECT j.orchestration_run_id, max(j.attempts) AS attempts,
           min(u.started_at) FILTER (WHERE kind = 'INTERVAL' AND allocation_id IS NULL) AS start_at,
           max(j.finished) AS finished,
           max(u.started_at) FILTER (WHERE kind IN ('MODEL','TOOL','HANDOFF')) AS last_start,
           count(*) FILTER (WHERE kind = 'INTERVAL' AND allocation_id IS NULL) AS roots,
           count(*) FILTER (WHERE kind = 'INTERVAL') AS segments,
           count(*) FILTER (WHERE kind = 'MODEL' AND allocation_id IS NULL) AS root_requests,
           count(*) FILTER (WHERE kind = 'MODEL') AS models,
           count(*) FILTER (WHERE kind IN ('TOOL','HANDOFF')) AS tools,
           count(*) FILTER (WHERE kind = 'MODEL' AND NOT closed) AS open_models,
           count(*) FILTER (WHERE kind = 'HANDOFF' AND NOT closed) AS open_handoffs
    FROM runs j JOIN orchestration_usage u USING (organization_id, orchestration_run_id)
    GROUP BY j.orchestration_run_id
)
SELECT left(j.conversation_id::text, 8) AS conversation, r.stop_reason, s.attempts,
       CASE WHEN roots = 1 THEN round(extract(epoch FROM s.last_start - start_at), 1) END AS last_start_s,
       CASE WHEN roots = 1 THEN round(extract(epoch FROM s.finished - start_at), 1) END AS finish_s,
       p.amount->>'segment_seconds' AS segment_s,
       root_requests, p.amount->>'root_model_requests' AS root_cap,
       models, p.amount->>'total_model_requests' AS model_cap,
       tools, p.amount->>'total_tool_calls' AS tool_cap,
       segments, p.amount->>'segments' AS segment_cap, open_models, open_handoffs
FROM runs j JOIN usage s USING (orchestration_run_id)
JOIN orchestration_usage p USING (organization_id, orchestration_run_id)
JOIN orchestration_runs r ON r.id = j.orchestration_run_id AND r.organization_id = j.organization_id
WHERE p.kind = 'POOL'
ORDER BY start_at;
