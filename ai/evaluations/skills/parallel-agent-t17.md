# T17 · SQL trong hai nhánh Work và Risk

Đo ngày 29/12/2026 trên worker tại `5aa0117` với bộ đo T17. Dùng cùng [model mô phỏng và dữ liệu T16](parallel-agent-t16.md). Mỗi lượt tạo tổ chức và hội thoại mới. Giữ mặc định tuần tự.

## Thiết kế

- [Một tiến trình](parallel-agent-t17-single.jsonl) chạy hai cặp mỗi kịch bản, thêm hai cặp Work + Risk với bộ đo T16 để ước lượng ảnh hưởng của truy vết. Đổi thứ tự đo ở cặp thứ hai.
- [Sáu tiến trình](parallel-agent-t17-multi.jsonl) khởi động cùng nhau, mỗi tiến trình chạy một cặp mỗi kịch bản, ba tiến trình bắt đầu ở mỗi kịch bản. Thời gian thực thi có thể lệch nhau. Các run dùng chung máy và PostgreSQL, không dùng chung job.
- A là tuần tự, C là nhóm chạy đồng thời. Work + Risk dùng độ trễ 0 ms, Risk + Risk dùng 1.500 ms. Mẫu nhỏ để tìm nguyên nhân, không dùng xét phát hành. Không so sánh hai kịch bản với nhau để suy ra tác động của độ trễ.

## Đọc số liệu

[Trình đo](../../../backend/tests/parallel_sql.py) chỉ gắn vào worker giả lập. Mỗi khóa trong `trace.stats` lưu số lần, tổng ms và số dòng nếu driver có cung cấp. Các chiều độc lập gồm mẫu SQL, giai đoạn, nhánh theo invocation và thao tác. Không cộng giữa các chiều. Mã mẫu lấy từ câu lệnh trước khi gắn giá trị, không lưu nội dung SQL, tham số hoặc log máy chủ. Nhãn bảng chỉ là gợi ý từ cú pháp, không thay thế kế hoạch thực thi.

- `cursor_union_ms` tính hợp khoảng cursor, kể cả lúc nhánh kia gọi model. Khác với cột độc quyền của T16 ưu tiên thời gian model. Tổng từng mẫu SQL hoặc giao dịch có thể trùng nhau.
- `tx` từ sự kiện begin đến trước commit hoặc rollback của SQLAlchemy. `job_hold` từ lúc cursor đầu tiên trả về dòng job có FOR UPDATE đến cùng điểm cuối. Đây là ước lượng, chưa gồm thời gian gửi và xác nhận commit.
- `waits_ms` tính những lần lấy được khóa sau khi chờ đủ ngưỡng ghi log. Ghép theo PID kết nối đã mở giao dịch trong lượt và phần log mới. Không lưu PID. Số 0 không loại trừ các lần chờ ngắn.
- `pool_block` đếm yêu cầu lấy kết nối ở chế độ chờ. `loop_lag` đo độ trễ callback hẹn sau 10 ms, không phải CPU. `claim_ms` đo từ lúc bắt đầu truy vết đến khi claim trả về, không đo hàng đợi trước khi worker chạy. Fixture gửi tin ngay trước khi gọi worker.

## Cách đo lại

Từ `backend`, dùng PostgreSQL 16.2 riêng ở migration 0065, `APP_ENVIRONMENT=test`, `RUN_POSTGRES_INTEGRATION=1`, `APP_DATABASE_URL` cùng đích với psql. Cấu hình log riêng trên máy đo với `log_lock_waits=on`, `deadlock_timeout=1ms`, `log_line_prefix='%m [%p] '`, thông báo tiếng Anh, không xoay log khi chạy. Đặt PG_LOG trỏ tới file log chỉ đọc bởi người chạy, không đưa log vào repo.

```bash
set -e
out=$(mktemp -d)
.venv/bin/python -m tests.parallel_t17 "$PG_LOG" > "$out/parallel-agent-t17-single.jsonl"
pids=()
for i in {0..5}; do
  .venv/bin/python -m tests.parallel_t17 "$PG_LOG" --shard "$i" > "$out/$i" &
  pids+=("$!")
done
for pid in "${pids[@]}"; do wait "$pid"; done
cat "$out"/[0-5] > "$out/parallel-agent-t17-multi.jsonl"
.venv/bin/python -m tests.parallel_t17_report --directory "$out" --verify-db
psql -X -f tests/parallel_t17_plans.sql
```

Kiểm tra ngoại tuyến từ `backend` bằng `.venv/bin/python -m tests.parallel_t17_report` và `.venv/bin/python -m pytest -q tests/test_parallel_t17.py`.

## Kết quả

Trung bình mỗi chế độ trong nhóm bật truy vết, làm tròn đến ms. Cột cuối là tổng chờ khóa job trên các kết nối, có thể trùng với việc hữu ích. Không trừ trực tiếp khỏi thời gian worker.

| Tiến trình | Cặp | Worker A → C | Lệnh SQL A → C | Hợp cursor A → C | Chờ job A → C |
|---|---|---:|---:|---:|---:|
| 1 | Work + Risk | 9652 → 9516 | 4333 → 4208 | 4190 → 5344 | 0 → 408 |
| 1 | Risk + Risk | 21463 → 17207 | 4379 → 3952 | 4359 → 4669 | 0 → 454 |
| 6 | Work + Risk | 8682 → 8829 | 4333 → 4198 | 3873 → 4755 | 0 → 359 |
| 6 | Risk + Risk | 20122 → 18079 | 4367 → 3947 | 3603 → 5278 | 0 → 487 |

Đối chiếu 36 job trong PostgreSQL theo run và invocation. Mỗi job hoàn thành sau một lần, 108 nhánh đúng nguồn, không sửa quyết định hay thử lại. Thời gian nhận job trung bình từng ô khoảng 20–24 ms. Không ghi nhận yêu cầu chờ pool. Với một tiến trình, Work + Risk bỏ truy vết T17 mất 9297 → 8475 ms. Bật truy vết tăng khoảng 355 ms ở A và 1041 ms ở C trong hai cặp. Hai mức tăng gồm cả dao động của máy. Dùng lại bộ đo nhẹ T16 khi so hiệu năng.

### Xếp hạng và quyết định

Ở Work + Risk, sáu tiến trình, C có trung bình 746 giao dịch. Trong đó 475 giao dịch nằm trong 100 lần kiểm tra quyền và bằng chứng. Theo tổng thời gian cursor, xác minh đứng đầu với 1508 ms, tiếp đến là các thao tác chưa tách riêng 1029 ms, đặt trước ngân sách 608 ms, quyết toán 440 ms, ghi thêm sự kiện 356 ms và đọc nhật ký kèm header 303 ms.

- **T18**. Mẫu SET LOCAL ROLE chạy khoảng 746 lần, tổng 541 ms. Giảm số giao dịch lặp trong cùng phạm vi xác minh, bắt đầu với Risk có nhiều tham chiếu. Chỉ lấy các trường cần thiết khi kiểm tra claim. Giữ vai trò hạn chế và các lần kiểm tra trước mỗi hành động.
- **T19**. Hai mẫu khóa job cộng lại khoảng 590 ms qua 276 lệnh. Chờ xuất hiện cả khi chỉ có một worker. Thời gian ước lượng giữ khóa cao ở đặt trước ngân sách (670 ms), quyết toán (462 ms) và ghi sự kiện (419 ms). Ưu tiên giảm công việc dưới khóa. Chưa có bằng chứng để nâng pool hoặc đặt hạn mức theo tenant.
- **T20**. Mẫu đọc sổ đầy đủ lấy trung bình 550 dòng qua 45 lần. Kiểm tra đường đọc nào chỉ cần dữ liệu của một nhánh. Giữ phép tính toàn sổ khi cần cân đối giữa các nhánh.
- **T22**. Cập nhật trạng thái phiên lặp lại sau khi đã khóa và đọc trạng thái. Thử loại bỏ lần đọc lại trước khi ghi thay vì đệm sự kiện cần cho khôi phục.

[Ba truy vấn đại diện](../../../backend/tests/parallel_t17_plans.sql) dưới app_runtime trên job đã hoàn thành dùng index ở bảng chính. Thời gian thực thi một mẫu lần lượt 0,320 ms cho job, 1,774 ms cho trạng thái và 0,881 ms cho sổ. Không mô phỏng tranh chấp, tải thật hay trigger khi ghi. Chưa đề xuất thêm index.
