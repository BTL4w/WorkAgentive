-- psql -v run_id=<orchestration_run_id> -f measure.sql
-- Read-only checks for one Sao Mai Work -> Risk run on the isolated fixture.
WITH run AS (
    SELECT id, turn_id, stop_reason, created_at, completed_at
    FROM orchestration_runs WHERE id = :'run_id'::uuid
), events AS (
    SELECT e.kind, e.invocation_id, p.body, e.sequence
    FROM orchestration_session_events e JOIN run ON run.id = e.orchestration_run_id
    JOIN orchestration_session_payloads p ON p.id = e.payload_id
        AND p.orchestration_run_id = e.orchestration_run_id AND p.organization_id = e.organization_id
    WHERE e.tool_reference = 'delegate_agent@2'
), work AS (
    SELECT invocation_id, sequence, body->'output' AS result
    FROM events WHERE kind = 'tool.completed'
      AND body->'output'->>'agent_id' = 'work_intelligence'
      AND body->'output'->>'stop_reason' IN ('WORK_INVESTIGATION_VERIFIED','WORK_VERIFIED_EVIDENCE_ONLY')
), reads AS (
    SELECT a.id AS child_id, a.agent_id, t.tool_id, t.typed_input, t.typed_output, t.status, t.risk_level,
           t.tool_id = 'risk.read' AND t.typed_input->>'expected_fingerprint' IS NOT NULL AS recheck
    FROM tool_invocations t JOIN agent_runs a ON a.id = t.agent_run_id
    JOIN run ON run.id = a.orchestration_run_id
), reused AS (
    SELECT DISTINCT done.invocation_id
    FROM events args
    JOIN events done ON done.invocation_id = args.invocation_id AND done.kind = 'tool.completed'
    JOIN work w ON w.invocation_id::text = args.body->'arguments'->>'evidence_set_ref'
        AND w.sequence < args.sequence
    JOIN agent_runs child ON child.id::text = done.body->'output'->>'child_agent_run_id'
    JOIN run ON run.id = child.orchestration_run_id
    JOIN agent_handoffs h ON h.id = child.inbound_handoff_id AND h.orchestration_run_id = run.id
    CROSS JOIN LATERAL jsonb_array_elements(h.context_references) ref
    CROSS JOIN LATERAL jsonb_array_elements(w.result->'evidence') src
    WHERE args.kind = 'tool.requested' AND args.body->'arguments'->>'agent_id' = 'risk'
      AND child.agent_id = 'risk' AND child.status = 'COMPLETED'
      AND ref->>'resource_type' = 'RISK_CONTEXT'
      AND ref->>'resource_id' = 'fbf5c146-c79c-4a42-b2fc-df67d6553bd3'
      AND src->>'resource_type' = ref->>'resource_type'
      AND src->>'resource_id' = ref->>'resource_id'
      AND src->>'version' = ref->>'version'
      AND src->>'fingerprint' = ref->>'fingerprint'
      AND EXISTS (SELECT FROM reads WHERE child_id = child.id AND tool_id = 'risk.read'
          AND status = 'SUCCEEDED' AND typed_output->>'state' = 'STALE'
          AND typed_output->>'task_id' = ref->>'resource_id'
          AND typed_output->>'fingerprint' = ref->>'fingerprint')
), usage_rows AS (
    SELECT settled FROM orchestration_usage JOIN run ON run.id = orchestration_run_id
    WHERE kind = 'MODEL' AND closed
)
SELECT (SELECT count(*) FROM tasks WHERE project_id = 'ec51204b-705f-4af0-bd97-c6e0b4fb80a3') AS tasks,
    left(run.id::text,8) AS run_id, run.stop_reason,
    round(extract(epoch FROM completed_at - created_at), 2) AS seconds,
    (SELECT count(*) FROM work) AS work_sets,
    (SELECT count(*) FROM reused) AS verified_reuses,
    (SELECT count(*) FROM agent_runs a WHERE a.orchestration_run_id = run.id
        AND a.agent_id = 'risk' AND a.status = 'COMPLETED') AS risk_completed,
    (SELECT count(*) FROM reads WHERE tool_id = 'work.search_tasks'
        AND status = 'SUCCEEDED' AND typed_output->>'resolution' = 'UNIQUE'
        AND typed_output->'evidence'->0->>'resource_id' = 'fbf5c146-c79c-4a42-b2fc-df67d6553bd3') AS target_hits,
    (SELECT count(*) FROM reads WHERE tool_id = 'work.read_project_tasks') AS list_pages,
    (SELECT count(DISTINCT item->>'resource_id') FROM reads
        CROSS JOIN LATERAL jsonb_array_elements(typed_output->'evidence') item
        WHERE agent_id = 'work_intelligence' AND status = 'SUCCEEDED'
          AND item->>'resource_type' = 'TASK') AS observed_tasks,
    (SELECT count(*) FROM reads) AS tool_invocations,
    (SELECT count(*) FROM reads WHERE recheck) AS fingerprint_reads,
    (SELECT count(*) - count(DISTINCT (tool_id, typed_input)) FROM reads WHERE NOT recheck) AS repeated_inputs,
    (SELECT count(*) FROM reads WHERE risk_level <> 'READ_ONLY') AS non_read,
    (SELECT count(*) FROM reads WHERE status <> 'SUCCEEDED') AS failed_tools,
    (SELECT count(*) FROM usage_rows WHERE (settled->>'input_tokens')::int > 0) AS metered_requests,
    (SELECT sum((settled->>'input_tokens')::int) FROM usage_rows) AS input_tokens,
    (SELECT sum((settled->>'output_tokens')::int) FROM usage_rows) AS output_tokens
FROM run;
