-- psql -v conversation=<uuid> -f measure.sql. One row per user turn, including follow-ups.
-- No message text, tool payloads, user IDs or internal exception details in the report.
WITH jobs AS (
    SELECT j.orchestration_run_id AS run, j.created_at, j.updated_at, j.status,
           j.attempt_count, j.conversation_id, j.turn_id
    FROM assistant_jobs j
    WHERE current_database() = 'wa_p0_demo'
      AND j.organization_id = '2e44cf2b-9150-4af9-a283-6524ad9f1997'
      AND j.conversation_id = :'conversation'::uuid
      AND j.job_type = 'assistant.turn.execute'
), reads AS (
    SELECT j.run, t.tool_id AS tool, t.typed_input::jsonb::text AS arg, t.status::text AS status
    FROM jobs j JOIN agent_runs a ON a.orchestration_run_id = j.run
    JOIN tool_invocations t ON t.agent_run_id = a.id
    UNION ALL
    SELECT j.run, e.tool_reference, e.arguments_fingerprint, 'STARTED'
    FROM jobs j JOIN orchestration_session_events e ON e.orchestration_run_id = j.run
    WHERE e.kind = 'tool.started' AND e.tool_reference LIKE 'explore%'
), pages AS (
    SELECT j.run,
           string_agg(DISTINCT (t.typed_input::jsonb->>'page'), ','
                      ORDER BY (t.typed_input::jsonb->>'page')) AS pages_read,
           bool_or(t.typed_output::jsonb->>'next_page' IS NOT NULL) AS more_pages
    FROM jobs j JOIN agent_runs a ON a.orchestration_run_id = j.run
    JOIN tool_invocations t ON t.agent_run_id = a.id
    WHERE t.tool_id='work.read_project_tasks' AND t.status='SUCCEEDED'
    GROUP BY j.run
), counts AS (
    SELECT run, count(*) AS reads, count(*) - count(DISTINCT (tool, arg)) AS duplicates,
           count(*) FILTER (WHERE status = 'REJECTED') AS rejected
    FROM reads GROUP BY run
), usage AS (
    SELECT j.run, count(*) FILTER (WHERE kind = 'MODEL') AS requests,
           count(*) FILTER (WHERE kind = 'MODEL' AND settled IS NULL) AS pending,
           count(*) FILTER (WHERE kind IN ('TOOL', 'HANDOFF')) AS calls,
           sum((settled->>'input_tokens')::int) FILTER (WHERE kind = 'MODEL') AS tokens_in,
           sum((settled->>'output_tokens')::int) FILTER (WHERE kind = 'MODEL') AS tokens_out
    FROM jobs j JOIN orchestration_usage u ON u.orchestration_run_id = j.run GROUP BY j.run
)
SELECT left(j.conversation_id::text, 8) AS conversation,
       row_number() OVER (ORDER BY j.created_at, j.turn_id) AS turn,
       s.prompt_version, j.status, r.stop_reason, j.attempt_count,
       round(extract(epoch FROM (j.updated_at - j.created_at)), 1) AS seconds,
       u.requests, u.pending, u.calls, u.tokens_in, u.tokens_out,
       coalesce(c.reads,0) AS reads, coalesce(c.duplicates,0) AS duplicates,
       coalesce(c.rejected,0) AS rejected,
       p.pages_read, p.more_pages,
       (SELECT string_agg(DISTINCT safe_code, ',' ORDER BY safe_code)
        FROM orchestration_session_events e WHERE e.orchestration_run_id = j.run) AS codes
FROM jobs j
LEFT JOIN orchestration_runs r ON r.id = j.run
LEFT JOIN orchestration_runtime_states s ON s.orchestration_run_id = j.run
LEFT JOIN usage u ON u.run = j.run
LEFT JOIN pages p ON p.run = j.run
LEFT JOIN counts c ON c.run = j.run
ORDER BY j.created_at, j.turn_id;
