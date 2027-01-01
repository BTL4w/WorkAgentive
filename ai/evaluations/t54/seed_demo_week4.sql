-- Synthetic data for the dated local demo only. No updates to existing tasks.
DO $seed$
DECLARE
    demo projects%ROWTYPE;
    owner_id uuid;
    week_id uuid;
    label constant text := 'T54.1 · Kiểm thử cân bằng tải kho vận';
BEGIN
    IF current_database() <> 'work_management_demo_20270101' THEN
        RAISE EXCEPTION 'Expected the January 2027 local demo';
    END IF;
    SELECT * INTO STRICT demo FROM projects WHERE name = 'Hải Đăng Logistics' FOR UPDATE;
    SELECT tm.membership_id INTO STRICT owner_id
      FROM project_team_memberships tm
      JOIN memberships m ON m.id = tm.membership_id AND m.organization_id = tm.organization_id
      JOIN users u ON u.id = m.user_id
     WHERE tm.project_id = demo.id AND tm.organization_id = demo.organization_id
       AND tm.active AND m.is_active AND u.is_active AND u.display_name = 'Vũ Bảo Quân';
    SELECT id INTO week_id FROM project_weeks
     WHERE project_id = demo.id AND organization_id = demo.organization_id AND week_number = 4;
    IF week_id IS NOT NULL THEN
        IF EXISTS (SELECT 1 FROM project_weeks WHERE id = week_id AND objective = label)
           AND (SELECT count(*) FROM tasks WHERE project_week_id = week_id) = 8 THEN
            RETURN;
        END IF;
        RAISE EXCEPTION 'Week 4 already in use';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM project_weeks WHERE project_id = demo.id
                   AND week_number = 3 AND end_date = DATE '2027-01-17') THEN
        RAISE EXCEPTION 'Unexpected demo baseline';
    END IF;
    INSERT INTO project_weeks (id, organization_id, project_id, week_number, start_date,
        end_date, objective, status, created_by_membership_id, updated_by_membership_id)
    VALUES (gen_random_uuid(), demo.organization_id, demo.id, 4, '2027-01-18',
        '2027-01-24', label, 'PLANNED', demo.created_by_membership_id, demo.created_by_membership_id)
    RETURNING id INTO week_id;

    INSERT INTO tasks (id, organization_id, project_id, project_week_id, title,
        assignee_membership_id, estimated_effort_hours, status, due_date, required_skill_labels,
        created_by_membership_id, updated_by_membership_id)
    SELECT gen_random_uuid(), demo.organization_id, demo.id, week_id, task_name,
           owner_id, effort, 'TO_DO', DATE '2027-01-24', '["data engineering"]'::jsonb,
           demo.created_by_membership_id, demo.created_by_membership_id
      FROM (VALUES
        ('Chuẩn hóa mã kho', 5), ('Đối soát đơn hoàn', 6), ('Kiểm tra dữ liệu GPS', 7),
        ('Gộp tuyến trùng', 8), ('Đồng bộ tồn kho', 8), ('Đối chiếu phí giao hàng', 9),
        ('Tổng hợp thời gian chờ', 10), ('Đo độ trễ nhập kho', 11)
      ) AS sample(task_name, effort);
END
$seed$;
