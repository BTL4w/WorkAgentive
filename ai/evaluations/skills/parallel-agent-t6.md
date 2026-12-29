# T6 · Thời gian chờ khi Work và Risk chạy song song

**Ưu tiên rút ngắn giao dịch giữ khóa trên job.** Trong [20 lượt](parallel-agent-t6.jsonl), PostgreSQL báo 234 lần chờ khóa đủ lâu để ghi log. Cả 10 lượt song song đều có chờ trên `assistant_jobs`. Không có lần lấy kết nối nào phải dùng chế độ chờ của pool trong khi xác minh. Chưa có cơ sở tăng kích thước pool, nới khóa hoặc thay đổi cờ mặc định.

## Thời gian chờ khóa trên toàn lượt

Mỗi ô là trung vị của năm lượt. Cột chờ ghi số lần và tổng ms trong một lượt, tính trung vị riêng cho từng chỉ số. Tổng thời gian chờ của các kết nối có thể trùng với công việc hữu ích ở nhánh kia. Không thể trừ trực tiếp số này khỏi thời gian worker.

| Luồng | Cờ | Worker (ms) | Job (lần / ms) | Thành viên (lần / ms) |
|---|---|---:|---:|---:|
| Risk + Risk | Tắt | 7598 | 0 / 0 | 0 / 0 |
| Risk + Risk | Bật | 6872 | 21 / 434,49 | 4 / 42,40 |
| Work + Risk | Tắt | 8880 | 0 / 0 | 0 / 0 |
| Work + Risk | Bật | 8488 | 21 / 457,68 | 1 / 9,84 |

Các giá trị 0 chỉ có nghĩa PostgreSQL không ghi nhận chờ đủ ngưỡng. Cả 20 lượt đều trả đúng nguồn theo kịch bản, không cần thử lại hoặc sửa quyết định. Cỡ mẫu này dùng để định vị nguyên nhân, không thay thế [T5](parallel-agent-t5.md).

## Bên trong xác minh quyền và bằng chứng

Mỗi ô theo thứ tự tắt → bật. Các dòng thời gian tính bằng ms, lấy trung vị riêng. SQL tính cả các lệnh thiết lập vai trò và tổ chức.

| Chỉ số | Risk + Risk | Work + Risk |
|---|---:|---:|
| Tổng thời gian xác minh | 2657 → 2633 | 2936 → 3298 |
| Số lệnh SQL xác minh | 2403 → 2098 | 2185 → 2145 |
| Lấy kết nối | 6,76 → 9,22 | 7,90 → 10,73 |
| Thực thi qua cursor | 986 → 1244 | 1115 → 1559 |
| Số lần đọc Risk | 60 → 41 | 22 → 22 |
| Số lệnh SQL khi đọc Risk | 900 → 615 | 330 → 330 |
| Thời gian đọc Risk | 1006 → 787 | 406 → 555 |
| Lấy kết nối khi đọc Risk | 0,95 → 0,68 | 0,32 → 0,35 |
| Thực thi qua cursor khi đọc Risk | 399 → 361 | 176 → 280 |

Với Work + Risk, số lần đọc Risk giữ nguyên nhưng thời gian đọc tăng 149 ms. Với Risk + Risk, thời gian đọc Risk giảm 219 ms trong khi tổng thời gian xác minh chỉ giảm 24 ms. Nhật ký khóa bao phủ toàn lượt, không chỉ ra riêng phần chờ bên trong mỗi lần đọc Risk. Cần phân biệt [kiểm tra quyền xử lý job](../../../backend/app/modules/assistant/adapters/repository.py) với [giao dịch giữ khóa để ghi sổ phiên và ngân sách](../../../backend/app/modules/assistant/application/session_usage_service.py). Giữ thứ tự khóa, kiểm tra phiên thực thi và thời hạn trước khi ghi.

## Phương pháp

Đo ngày 29/12/2026 trên `main` tại `47ae437`, chỉ bổ sung bộ đo trong kiểm thử. Dùng [worker và dữ liệu T5](parallel-agent-t5.md), model mô phỏng và PostgreSQL 16.2 riêng. Mỗi lúc chạy một worker, lần lượt hai kịch bản. Năm cặp mỗi kịch bản, đảo thứ tự bật/tắt ở mỗi cặp. Mỗi lượt dùng tổ chức và hội thoại mới. Không so trực tiếp thời gian với T5 vì tải đồng thời khác nhau.

Từ `backend`, đặt `APP_ENVIRONMENT=test`, `RUN_POSTGRES_INTEGRATION=1`, `APP_DATABASE_URL` trỏ đến cụm PostgreSQL thử nghiệm riêng ở migration `0065_risk_pair_recovery`. Bật `log_lock_waits=on` và `deadlock_timeout=1ms` riêng trên cụm đo. Giữ log cục bộ trong lúc đối chiếu.

```bash
out=$(mktemp -d)
for scenario in risk-risk work-risk; do
  .venv/bin/python -m tests.parallel_t4 "$scenario" --trials 5 --access-detail > "$out/$scenario.jsonl" || exit 1
done
```

- [Bộ đo](../../../backend/tests/parallel_profile.py) chỉ theo dõi các thao tác bên trong `CandidateAccess.assert_refs` khi tính thời gian truy cập cơ sở dữ liệu. Các khoảng chồng lấn trong từng chỉ số được tính một lần. Thời gian `Engine.raw_connection` bao gồm lấy hoặc mở kết nối. Đếm riêng các lần SQLAlchemy yêu cầu lấy kết nối ở chế độ chờ qua `AsyncAdaptedQueue.get` với `block=True`.
- Thời gian cursor tính giữa hai sự kiện `before_cursor_execute` và `after_cursor_execute`. Chỉ số gồm cả việc chờ máy chủ, trình điều khiển và vòng lặp sự kiện. Nó không đo riêng CPU PostgreSQL, chi phí dựng câu lệnh hay chuyển đổi kết quả ORM. Phần Risk là tập con nằm trong `RiskReadService.read_many`.
- Hậu kiểm trên cụm riêng. Ghép thời điểm PostgreSQL báo đã lấy được khóa với khoảng `started_at` đến `completed_at` của đúng một run, đối chiếu PID với dòng ngữ cảnh ghi tên bảng. Thêm thời lượng vào `lock_waits_ms` theo bảng. Chỉ đếm dòng báo lấy được khóa, tránh đếm lại thông báo đang chờ. Dữ liệu lưu không chứa câu SQL, tham số, PID hay nhật ký thô.
- Kiểm tra lại từ gốc repo bằng `(cd backend && .venv/bin/python -m pytest -q tests/test_parallel_profile.py)` và `(cd ai && .venv/bin/python -m pytest -q tests/test_parallel_t4.py)`. Các kiểm thử này đọc biên nhận đã lưu, không cần PostgreSQL.

Xem [T7 · Giảm dữ liệu đọc khi quyết toán ngân sách](parallel-agent-t7.md) để đối chiếu số dòng, truy vấn và thời gian giữ khóa.
