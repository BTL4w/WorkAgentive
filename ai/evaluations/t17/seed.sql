-- Synthetic fixtures only, for the disposable local Sao Mai evaluation copy.
-- A second run aborts before writing anything. Never modify existing records.
BEGIN;
DO $$
DECLARE
    org uuid := '2e44cf2b-9150-4af9-a283-6524ad9f1997';
    owner_id uuid;
    p record;
    project uuid;
    task uuid;
    blocker uuid;
    issue text;
    label text;
    ids uuid[];
BEGIN
    IF current_database() <> 'wa_p0_demo' THEN
        RAISE EXCEPTION 'T17 requires the isolated wa_p0_demo database';
    END IF;
    PERFORM pg_advisory_xact_lock(170016);
    SELECT created_by_membership_id INTO STRICT owner_id FROM projects
        WHERE organization_id=org AND id='ec51204b-705f-4af0-bd97-c6e0b4fb80a3';
    IF EXISTS (SELECT 1 FROM projects WHERE organization_id=org AND name LIKE 'T17 %') THEN
        RAISE EXCEPTION 'T17 fixtures already present';
    END IF;
    FOR p IN SELECT * FROM (VALUES
        ('T17 Hải Đăng', 7), ('T17 An Bình', 3),
        ('T17 Sao Bắc Hà Nội', 2), ('T17 Sao Bắc Huế', 2),
        ('T17 Vườn Cam', 100), ('T17 Vườn Táo', 500)
    ) cases(name, n) LOOP
        project := gen_random_uuid();
        ids := ARRAY[]::uuid[];
        INSERT INTO projects(id, organization_id, name, created_by_membership_id, updated_by_membership_id)
            VALUES(project, org, p.name, owner_id, owner_id);
        FOR i IN 1..p.n LOOP
            task := gen_random_uuid();
            ids := array_append(ids,task);
            label := CASE WHEN p.n=7 THEN
                (ARRAY['Cấp quyền kho','Chốt mẫu tem','Đồng bộ tồn kho','In tem',
                       'Đóng gói thử','Xuất lô đầu','Soạn hướng dẫn'])[i]
                ELSE 'Kiện ' || lpad(i::text,3,'0') END;
            INSERT INTO tasks(id, organization_id, project_id, title, status, due_date,
                              created_by_membership_id, updated_by_membership_id, assignee_membership_id)
                VALUES(task,org,project,label,
                    CASE WHEN p.name = 'T17 An Bình' THEN 'DONE'
                         WHEN i<=2 OR i=p.n THEN 'IN_PROGRESS' ELSE 'TO_DO' END::task_status,
                    CASE WHEN p.n=7 AND i<=2 THEN current_date-2 ELSE current_date+i END,
                    owner_id,owner_id,owner_id);
            issue := CASE
                WHEN p.n=7 AND i=1 THEN 'Đối tác chưa kích hoạt tài khoản kho.'
                WHEN p.n=7 AND i=2 THEN 'Xưởng chưa giao bản kẽm in tem.'
                WHEN p.n>=100 AND i=p.n THEN 'Lô ' || p.n || ' thiếu giấy kiểm dịch.'
                WHEN p.name='T17 Sao Bắc Huế' AND i=1 THEN 'Kho Huế mất điện.'
            END;
            IF issue IS NOT NULL THEN
                blocker := gen_random_uuid();
                INSERT INTO blockers(id,organization_id,task_id,created_by_membership_id,
                                     version,severity,status,archived,payload,created_at,updated_at)
                    VALUES(blocker,org,task,owner_id,1,'CRITICAL','OPEN',false,
                        jsonb_build_object('id',blocker,'task_id',task,'created_by_membership_id',owner_id,
                        'text',issue,'severity','CRITICAL','status','OPEN','version',1,
                        'archived',false,'evidence_refs','[]'::jsonb,'created_at',now(),'updated_at',now()),
                        now(),now());
            END IF;
        END LOOP;
        IF p.n=7 THEN
            INSERT INTO task_dependencies(id, organization_id, predecessor_task_id, successor_task_id,
                                          created_by_membership_id, updated_by_membership_id)
                SELECT gen_random_uuid(),org,ids[a],ids[b],owner_id,owner_id
                FROM (VALUES (1,3),(2,4),(3,5),(4,5),(5,6)) edges(a,b);
        END IF;
    END LOOP;
END $$;
COMMIT;
