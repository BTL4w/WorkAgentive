# P0 · Đọc tăng dần nhật ký thực thi theo sequence

Ngày 13/12/2026. Mốc trước thay đổi là `d5018b9`. Phạm vi đo là nhật ký của lượt thực thi hiện tại. Việc chọn các lượt chat trước để đưa vào context vẫn do SessionHistory thực hiện.

## Cách đọc

Orchestrator tạo một SegmentJournal cho mỗi lần chạy run_segment. Lần đầu đọc từ 0, kể cả khi khôi phục từ checkpoint. Những lần tiếp theo lấy các bản ghi có sequence lớn hơn mốc cuối đã kiểm tra. Chỉ nối cả lô khi mọi bản ghi thuộc đúng scope và sequence liên tục từ 1. Các tool song song dùng chung khóa khi đọc và ghi theo sequence dự kiến. Trước khi thực thi tool, backend kiểm tra riêng chứng từ theo invocation_id và sequence của yêu cầu.

Bộ nhớ của segment chỉ giữ header bất biến. PostgreSQL vẫn kiểm tra quyền khi đọc ngay cả khi không có event mới. Nội dung, hạn dùng, quyền truy cập và độ mới của nguồn vẫn được kiểm tra khi dựng context. Segment mới đọc lại nhật ký bền vững. Nếu nhật ký ngắn hơn checkpoint, runner dừng với HISTORY_INVALID.

## Đối chứng

| Phép đo | Đọc từ đầu | Đọc tăng dần |
|---|---:|---:|
| Ca hai tool song song, số lần gọi read | 9 | 9 |
| Ca hai tool song song, tổng số header trả về | 44 | 9 |
| PostgreSQL, tổng số header cho 32 lần đọc | 272 | 16 |
| PostgreSQL, tổng thời gian đọc đợt 1 (ms) | 725,4 | 600,4 |
| PostgreSQL, tổng thời gian đọc đợt 2 (ms) | 666,2 | 521,3 |
| PostgreSQL, tổng thời gian đọc đợt 3 (ms) | 700,9 | 571,9 |

- Trong test_independent_reads_overlap_and_model_receives_results_in_call_order, đếm số bản ghi trả về từ InMemorySessionLog.read. Hai tool hoàn tất theo thứ tự ngược, kết quả đưa vào model vẫn theo thứ tự yêu cầu. Event kết thúc được ghi sau lần đọc cuối.
- Trên PostgreSQL test, mỗi đợt dùng fixture journal mới của test_orchestrator_session_log_integration.py. Thêm lần lượt 16 event context.selected, mỗi event trỏ đến một payload riêng. Sau mỗi lần thêm, so sánh hai lần đọc liên tiếp của mỗi cách, đảo thứ tự theo lần đọc và đợt. So sánh toàn bộ tuple SessionRecord sau từng cặp. Đếm độ dài kết quả ở recorder.read trước khi ghép. Đo bằng perf_counter quanh recorder.read từ 0 và SegmentJournal.refresh, không tính ghi dữ liệu. Cả 96 cặp cho cùng kết quả.
- Trung vị tổng thời gian cho 32 lần đọc giảm 18,4%. Mẫu nhỏ trên máy phát triển, không dùng để dự báo độ trễ toàn bộ hội thoại. Không gọi provider live hay thêm Redis.

## Kiểm tra lại

Từ thư mục ai chạy các kiểm thử runtime và orchestrator.

```bash
uv run --locked python -m pytest -q -m "not live_provider" \
  tests/runtime/test_session_log.py tests/runtime/test_tool_pipeline.py \
  tests/runtime/test_tool_loop_history.py src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py
uv run --locked python -m work_management_ai.evaluation.orchestrator_tool_loop
```

Từ thư mục backend dùng PostgreSQL test đã migrate và Redis test như hướng dẫn trong README.

```bash
RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 uv run --locked python -m pytest -q \
  tests/test_orchestrator_session_log_integration.py \
  tests/test_orchestrator_session_retention_integration.py \
  tests/test_orchestrator_tool_loop_worker_integration.py
```
