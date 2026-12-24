-- Run with psql on a fresh, isolated copy of the ten-task Sao Mai fixture.
-- The database name selects the size. Never run against the source database.
\set ON_ERROR_STOP on
BEGIN;
DO $$
DECLARE
    target integer;
    project constant uuid := 'ec51204b-705f-4af0-bd97-c6e0b4fb80a3';
    template tasks%ROWTYPE;
BEGIN
    IF current_database() !~ '^t68_[a-z0-9]+_(10|50|100|500)$' THEN
        RAISE EXCEPTION 'Expected an isolated T6.8 benchmark database';
    END IF;
    target := split_part(current_database(), '_', 3)::integer;
    SELECT * INTO STRICT template FROM tasks
    WHERE project_id = project AND id = 'd5e11938-cdc0-4bde-9098-352e1459c936';
    IF (SELECT count(*) FROM tasks WHERE project_id = project) <> 10 THEN
        RAISE EXCEPTION 'Expected ten original tasks';
    END IF;
    INSERT INTO tasks (id, organization_id, project_id, title, description,
        assignee_membership_id, status, due_date, created_by_membership_id,
        updated_by_membership_id, created_at, updated_at, estimated_effort_hours)
    SELECT ('68000000-0000-4000-8000-' || lpad(i::text, 12, '0'))::uuid,
        template.organization_id, project, 'Đối soát giao dịch ' || lpad(i::text, 3, '0'),
        'Kiểm tra dữ liệu đối soát của cửa hàng thử nghiệm.',
        template.assignee_membership_id, template.status, template.due_date,
        template.created_by_membership_id, template.updated_by_membership_id,
        template.created_at + i * interval '1 second',
        template.updated_at + i * interval '1 second', template.estimated_effort_hours
    FROM generate_series(11, target) AS i;
    IF (SELECT count(*) FROM tasks WHERE project_id = project) <> target THEN
        RAISE EXCEPTION 'Unexpected task count';
    END IF;
END $$;
COMMIT;
