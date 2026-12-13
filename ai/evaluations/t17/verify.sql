-- Run before and after each batch. All checks are read-only.
BEGIN READ ONLY;
DO $$
DECLARE
    org uuid := '2e44cf2b-9150-4af9-a283-6524ad9f1997';
BEGIN
    IF current_database() <> 'wa_p0_demo' THEN RAISE EXCEPTION 'Wrong database'; END IF;
    IF EXISTS (
        WITH expected(name, tasks, done, blockers) AS (VALUES
            ('T17 Hải Đăng',7,0,2), ('T17 An Bình',3,3,0),
            ('T17 Sao Bắc Hà Nội',2,0,0), ('T17 Sao Bắc Huế',2,0,1),
            ('T17 Vườn Cam',100,0,1), ('T17 Vườn Táo',500,0,1)
        ), actual AS (
            SELECT p.name, count(DISTINCT t.id) AS tasks,
                count(DISTINCT t.id) FILTER (WHERE t.status='DONE') AS done,
                count(b.id) FILTER (WHERE b.status='OPEN' AND NOT b.archived) AS blockers
            FROM projects p LEFT JOIN tasks t ON t.project_id=p.id
            LEFT JOIN blockers b ON b.task_id=t.id
            WHERE p.organization_id=org AND p.name LIKE 'T17 %' GROUP BY p.name
        )
        SELECT 1 FROM actual FULL JOIN expected USING(name,tasks,done,blockers)
        WHERE actual.name IS NULL OR expected.name IS NULL
    ) THEN RAISE EXCEPTION 'T17 project counts changed'; END IF;

    IF EXISTS (
        WITH expected(src,dst) AS (VALUES
            ('Cấp quyền kho','Đồng bộ tồn kho'), ('Chốt mẫu tem','In tem'),
            ('Đồng bộ tồn kho','Đóng gói thử'), ('In tem','Đóng gói thử'),
            ('Đóng gói thử','Xuất lô đầu')
        ), actual AS (
            SELECT a.title src,b.title dst FROM task_dependencies d
            JOIN tasks a ON d.predecessor_task_id=a.id
            JOIN tasks b ON d.successor_task_id=b.id
            JOIN projects p ON p.id IN (a.project_id,b.project_id)
            WHERE p.organization_id=org AND p.name='T17 Hải Đăng'
        )
        SELECT 1 FROM actual FULL JOIN expected USING(src,dst)
        WHERE actual.src IS NULL OR expected.src IS NULL
    ) THEN RAISE EXCEPTION 'T17 graph changed'; END IF;

    IF EXISTS (
        WITH expected(name,title,status,issue) AS (VALUES
            ('T17 Hải Đăng','Cấp quyền kho','OPEN','Đối tác chưa kích hoạt tài khoản kho.'),
            ('T17 Hải Đăng','Chốt mẫu tem','OPEN','Xưởng chưa giao bản kẽm in tem.'),
            ('T17 Sao Bắc Huế','Kiện 001','OPEN','Kho Huế mất điện.'),
            ('T17 Vườn Cam','Kiện 100','OPEN','Lô 100 thiếu giấy kiểm dịch.'),
            ('T17 Vườn Táo','Kiện 500','OPEN','Lô 500 thiếu giấy kiểm dịch.'),
            ('Sao Mai Checkout','Dựng màn hình quét mã QR','RESOLVED',
             'Thiếu mẫu QR cho màn hình di động. Đội thiết kế đã bàn giao mẫu ngày 09/12.')
        )
        SELECT * FROM expected EXCEPT
        SELECT p.name,t.title,b.status::text,b.payload->>'text' FROM blockers b
        JOIN tasks t ON b.task_id=t.id JOIN projects p ON p.id=t.project_id
        WHERE p.organization_id=org AND NOT b.archived
    ) THEN RAISE EXCEPTION 'T17 blocker bindings changed'; END IF;
END $$;
with p as (select * from projects where organization_id='2e44cf2b-9150-4af9-a283-6524ad9f1997' and (name like 'T17 %' or name='Sao Mai Checkout')), t as (select * from tasks where project_id in (select id from p))
select 'project',md5(jsonb_agg(p order by id)::text) from p union all
select 'tasks',md5(jsonb_agg(t order by id)::text) from t union all
select 'deps',md5(jsonb_agg(d order by id)::text) from task_dependencies d where predecessor_task_id in (select id from t) or successor_task_id in (select id from t) union all
select 'blockers',md5(jsonb_agg(b order by id)::text) from blockers b where task_id in (select id from t) union all
select 'risk',md5(jsonb_agg(r order by id)::text) from risk_assessments r where task_id in (select id from t);
COMMIT;
