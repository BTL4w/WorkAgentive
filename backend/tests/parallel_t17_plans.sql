-- Run only on the isolated benchmark DB after the worker. Roll back even the row lock.
\set ON_ERROR_STOP on
BEGIN;
SELECT id AS job, organization_id AS org, orchestration_run_id AS run,
       requester_membership_id AS member
  FROM assistant_jobs WHERE status = 'COMPLETED' ORDER BY created_at LIMIT 1 \gset
SET LOCAL ROLE app_runtime;
SET LOCAL app.organization_id TO :'org';
SET LOCAL app.membership_id TO :'member';
EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)
SELECT * FROM assistant_jobs WHERE id = :'job' AND organization_id = :'org' FOR UPDATE;
EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)
SELECT * FROM orchestration_runtime_states
 WHERE organization_id = :'org' AND orchestration_run_id = :'run' FOR UPDATE;
EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)
SELECT * FROM orchestration_usage
 WHERE organization_id = :'org' AND orchestration_run_id = :'run';
ROLLBACK;
