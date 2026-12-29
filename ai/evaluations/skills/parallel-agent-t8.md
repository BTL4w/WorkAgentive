# T8 · Thiết lập quyền trên dự án và task trong hai lệnh SQL

**Giảm một lệnh SQL mỗi lần thiết lập phạm vi Work.** Trong cả [12 lượt](parallel-agent-t8.jsonl), worker trả đúng ba nguồn, giữ số lần xác minh, gọi model và tool, không retry hoặc sửa quyết định. Phạm vi quyền vẫn được đặt lại trước từng thao tác.

## Kết quả

Trung vị mỗi nhóm ba lượt, trước → sau. Cột cuối chỉ đếm phần tiết kiệm ổn định sau khi loại các lệnh trong `RiskReadService.read_many` thuộc bước xác minh. Số lệnh Risk thay đổi theo thứ tự hoàn thành của hai nhánh.

| Luồng | Cờ | SQL xác minh | SQL tổng | Worker (ms) | SQL giảm khi loại phần Risk biến động |
|---|---|---:|---:|---:|---:|
| Risk + Risk | Tắt | 2403 → 2268 | 4506 → 4367 | 8114 → 7714 | 139 |
| Risk + Risk | Bật | 2113 → 1965 | 4096 → 3944 | 7146 → 7588 | 137 |
| Work + Risk | Tắt | 2185 → 2022 | 4504 → 4333 | 8125 → 7542 | 171 |
| Work + Risk | Bật | 2145 → 2001 | 4356 → 4200 | 8123 → 7918 | 171 |

Trong Work + Risk khi bật, 93 lần đọc dự án giảm từ 651 xuống 558 lệnh, 66 lần đọc task giảm từ 264 xuống 198 lệnh. Ngoài bước xác minh còn giảm 12 lệnh. Trung vị toàn lượt Risk + Risk khi bật tăng 442 ms trong mẫu này. Cần đo với nhiều cặp hơn để đánh giá thời gian.

## Phạm vi

Hai kho [Project](../../../backend/app/modules/work/adapters/project_repository.py) và [Task](../../../backend/app/modules/work/adapters/task_repository.py) gọi cùng [hàm thiết lập phạm vi](../../../backend/app/modules/work/adapters/actor_scope.py) tại các vị trí cũ. Vẫn chạy `SET LOCAL ROLE app_runtime` trước, sau đó truyền hai tham số vào một lệnh `SELECT` với hai lần `set_config(..., true)`. Cả hai giá trị lấy từ actor của ứng dụng. Không lưu giá trị qua giao dịch. Giữ nguyên điều kiện lọc, RLS, kiểm tra thành viên và phân công.

[Kiểm thử PostgreSQL](../../../backend/tests/test_batch_verification_integration.py) đặt hai actor khác tổ chức nối tiếp trên một kết nối rồi xác nhận vai trò, tổ chức và thành viên trở về trạng thái ban đầu khi commit hoặc rollback. Kiểm tra thêm các trường hợp đổi quyền, task chưa phân công, dữ liệu thuộc tổ chức khác và đọc vượt một lô.

## Đo lại

Đối chứng là 12 lượt `bound` trong [T7](parallel-agent-t7.jsonl). Chạy lại [cùng lệnh đo](parallel-agent-t7.md) sau khi thay đổi trên `21a9bcf`, mỗi kịch bản ba cặp tắt/bật. Cùng cụm PostgreSQL, worker và model mô phỏng. Thời gian có thể chịu ảnh hưởng của tải máy và thứ tự đo. Chạy từ `backend` để so sánh dữ liệu đã ghi mà không cần PostgreSQL.

```bash
.venv/bin/python -m pytest -q tests/test_parallel_profile.py
```
