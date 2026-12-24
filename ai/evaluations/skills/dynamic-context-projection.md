# Giữ bằng chứng Work và Risk khi thu gọn lịch sử

25/12/2026 · [Giai đoạn D](dynamic-context-budget-implementation-plan.md) · Đối chứng [trước khi đổi cách chiếu](dynamic-context-baseline.md) tại `2bc630c`

Cả hai request v17 dựng lại đều giữ đủ **10 việc, 11 cạnh có hướng, 2 blocker trong đó 1 đang mở và hạn 22/12/2026**. Không đọc lại nguồn, gọi thêm model hoặc nâng ngân sách. Risk vẫn ở trạng thái `STALE`. Kết quả này kiểm tra dữ liệu đi vào request. Chưa đánh giá cách model trả lời trên tuyến live.

| Mẫu | Byte lịch sử ban đầu | Trước D | Sau D | Cạnh trước → sau | Số lần kiểm tra dung lượng sau D | Token 1214 ước lượng trước → sau |
|---|---:|---:|---:|---:|---:|---:|
| board24 | 36.777 | 24.399 | 23.802 | 0 → 11 | 5 | 14.034 → 14.312 |
| board23 | 35.391 | 24.425 | 23.968 | 4 → 11 | 4 | 14.195 → 14.591 |

Theo chi phí cố định đã ghi của prompt, schema và khung, hai request lần lượt dùng 47.229 và 47.395 trên 48.000 byte. Lịch sử được dùng tối đa 24.573 byte. Bản có đủ nguồn tốn thêm 278 và 396 token ước lượng so với bản mất cạnh. Khi dùng bộ đếm 1017 trên cùng đầu vào, hai request ban đầu vừa ngay ở 19.641 và 19.117 token. 1214 vẫn dùng cận byte theo [đánh giá tuyến](dynamic-context-calibration.md).

## Quyết định khi dựng lịch sử

1. Giữ bản đầy đủ khi vừa. Lượt hiện tại được xét trước lượt cũ. Giữ nguyên quy tắc chờ, đối soát, kiểm quyền và nhóm gọi tool. Thử bản gọn còn tổng hợp đường đi trước khi chuyển sang bảng.
2. Với v17, nếu cần thêm chỗ, [WorkEvidenceProjection](../../src/work_management_ai/agents/orchestrator/work_projection.py) đưa việc và cạnh vào hai bảng có tên cột. Mỗi số thứ tự chỉ có nghĩa trong cùng kết quả. Dùng ID gốc để gắn blocker, dùng `reference_id` để dẫn nguồn. Các việc trùng tên vẫn tách riêng. Thiếu đầu mút, khác dự án hoặc xung đột phiên bản thì giữ dòng gốc và báo số cạnh chưa xác minh. Văn bản Risk trùng khớp từng ký tự được dẫn lại từ một quan sát duy nhất. Giữ các xác nhận, nguồn, phiên bản và giới hạn của Risk.
3. [Session history](../../src/work_management_ai/runtime/session_history.py) thử bảng cùng cặp đọc gốc, sau đó cùng bản đọc gọn. Nếu vẫn quá lớn, thử tối đa 12 mức số dòng gồm hai đầu và các mức cách đều. Chọn bản vừa có ít nguồn bị bỏ nhất trong các mức đã thử. Chi phí thống kê và trường dùng chung có thể làm bản ít dòng dài hơn. Khi có hơn 12 mức, cách này có thể bỏ qua mức tối ưu.
4. Với bản thiếu, `unread_next_pages` và `graph_continuations` chỉ đường đọc tiếp khi có. `evidence_set_summary.unpublished_by_read` mô tả dữ liệu đã đọc chưa công bố. `omitted_by_type` mô tả các dòng bị lược khỏi bản chiếu. Giữ `evidence_set_ref` khi nguồn đủ điều kiện. Không dùng tổng trên phần còn thấy để kết luận toàn dự án.

Ở 22.000 byte, board24 còn 5 việc và 3 cạnh, board23 còn 10 việc và 0 cạnh. Cả hai báo thiếu. Ở 100 byte cả hai dừng với `HISTORY_LIMIT`. Trung vị 10 lần phát lại sau một lần làm nóng, gồm đọc fixture và dựng schema, lần lượt khoảng 78 và 65 ms ở 24.573 byte, 116 và 119 ms ở 22.000 byte trên máy thử. Đây là thời gian cục bộ, phụ thuộc tải máy.

## Kiểm tra và quay lui

Chạy từ thư mục ai với tài nguyên cục bộ của giai đoạn B.

```bash
.venv/bin/python -m pytest -q tests/test_context_replay.py tests/test_checkout_history.py tests/test_work_t9.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py tests/runtime/test_tool_loop_history.py
.venv/bin/python tests/fixtures/context_replay.py
.venv/bin/python tests/fixtures/context_replay.py --observe-1214 ~/.cache/workagentive/deepseek-v4.1-flash-1214
.venv/bin/python tests/fixtures/context_replay.py ~/.cache/workagentive/deepseek-v4.1-flash-1017
```

[Kiểm thử giải mã](../../tests/test_context_replay.py) đối chiếu từng nguồn, chiều cạnh, trường dữ liệu, phiên bản, thời điểm, trang đọc và thẻ Risk với bản đầy đủ. Dữ liệu minh họa đã được thay văn bản. Chưa đủ căn cứ để phát hành rộng. Không thêm công cụ đọc lại hay tóm tắt bằng model. Để quay lui riêng D, dùng lại mã chiếu Work và lịch sử của `2bc630c` trong bản dựng tương thích. Bảng chỉ tồn tại trong request, không cần đổi journal hoặc checkpoint. Giữ nguyên chính sách hiệu chuẩn B.

Bộ hồi quy trong kế hoạch đạt 615 ca AI và 47 ca backend. Chạy riêng 14 ca tích hợp PostgreSQL và Redis về lịch sử, cache và phát trước câu trả lời, tất cả đều đạt. Ruff và Pyright đạt trên 5 tệp Python thay đổi.
