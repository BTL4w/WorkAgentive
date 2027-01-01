-- Dedicated five-day example with one candidate for redistribution.
DO $seed$
DECLARE
    demo projects%ROWTYPE;
    source_id uuid;
    recipient uuid;
    week_id uuid;
    label constant text := 'T55 · Phân tách đối soát dữ liệu';
BEGIN
    IF current_database() <> 'work_management_demo_20270101' THEN
        RAISE EXCEPTION 'Expected January 2027 local demo';
    END IF;
    SELECT * INTO STRICT demo FROM projects WHERE name = 'Hải Đăng Logistics' FOR UPDATE;
    SELECT id INTO week_id FROM project_weeks
     WHERE project_id = demo.id AND organization_id = demo.organization_id AND week_number = 5;
    IF week_id IS NOT NULL THEN
        IF EXISTS (SELECT 1 FROM project_weeks WHERE id = week_id AND objective = label) THEN
            RETURN;
        END IF;
        RAISE EXCEPTION 'Week 5 in use';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM project_weeks WHERE project_id = demo.id
                   AND week_number = 4 AND end_date = DATE '2027-01-24') THEN
        RAISE EXCEPTION 'Seed week 4 first';
    END IF;
    SELECT tm.membership_id INTO STRICT source_id FROM project_team_memberships tm
      JOIN memberships m ON m.id=tm.membership_id JOIN users u ON u.id=m.user_id
      WHERE tm.project_id=demo.id AND tm.organization_id=demo.organization_id AND tm.active
        AND m.is_active AND u.is_active AND u.display_name='Vũ Bảo Quân';
    SELECT tm.membership_id INTO STRICT recipient FROM project_team_memberships tm
      JOIN memberships m ON m.id=tm.membership_id JOIN users u ON u.id=m.user_id
      WHERE tm.project_id=demo.id AND tm.organization_id=demo.organization_id AND tm.active
        AND m.is_active AND u.is_active AND u.display_name='Đặng Mai Trang';
    INSERT INTO project_weeks (id, organization_id, project_id, week_number, start_date,
        end_date, objective, status, created_by_membership_id, updated_by_membership_id)
    VALUES (gen_random_uuid(), demo.organization_id, demo.id, 5, '2027-01-25',
        '2027-01-31', label, 'PLANNED', demo.created_by_membership_id, demo.created_by_membership_id)
    RETURNING id INTO week_id;
    INSERT INTO tasks (id, organization_id, project_id, project_week_id, title, description,
        assignee_membership_id, estimated_effort_hours, status, due_date, required_skill_labels,
        created_by_membership_id, updated_by_membership_id)
    SELECT gen_random_uuid(), demo.organization_id, demo.id, week_id, task_name, details,
           person, effort, 'TO_DO', DATE '2027-01-29', jsonb_build_array(skill),
           demo.created_by_membership_id, demo.created_by_membership_id
      FROM (VALUES
        ('Đối soát dữ liệu ba miền',
         'Đối soát độc lập tệp đơn giao miền Bắc (6 giờ), miền Trung (4 giờ) và miền Nam (4 giờ). Mỗi miền có báo cáo đối chiếu số đơn, mã trùng và các bản ghi thiếu theo kho.',
         source_id,14,'data engineering'),
        ('Chuyển cụm lưu trữ sang vùng mới',NULL,source_id,34,'cloud infrastructure'),
        ('Kiểm thử API định tuyến',NULL,recipient,28,'fastapi')
      ) AS sample(task_name,details,person,effort,skill);
END
$seed$;
