# Đối chứng ngân sách ngữ cảnh Work + Risk

Ngày 25/12/2026 · [Giai đoạn A](dynamic-context-budget-implementation-plan.md) · Chính sách `projection-v1`

Cả hai lịch sử đều dưới 48.000 byte. **Cận đầu vào còn 24.573 byte** sau khi trừ prompt 15.205, schema 7.710 và khung 512 byte theo chẩn đoán gốc. Không có lượt sửa ở bước này. Cả hai lần kiểm tra đầu đều chỉ báo `input_bytes`. Khi thu gọn, cả hai giữ 10 việc và 2 trở ngại nhưng mất quan hệ phụ thuộc.

| Mẫu và lượt v17 | Byte lịch sử đầu → cuối | Tham chiếu bằng chứng đầu → cuối | Cạnh còn thấy | Token 1017 của request thu gọn → đầy đủ |
|---|---:|---:|---:|---:|
| board24 · `993927fc` | 36.777 → 24.399 | 26 → 15 | 0/11 | 14.034 → 19.641 |
| board23 · `d11ed4c7` | 35.391 → 24.425 | 25 → 18 | 4/11 | 14.195 → 19.117 |

Với bộ đếm cục bộ 1017, cả hai bản đầy đủ vừa theo cấu hình thử và giữ 11/11 cạnh. Đây là ước lượng trên request dựng lại. Tuyến OpenRouter 1214 chưa được hiệu chuẩn. Giữ nguyên cận đang dùng và trạng thái thử nghiệm v17. Chưa đánh giá lại chất lượng câu trả lời live.

## Tái hiện từ thư mục ai

Số liệu trên thuộc phiên bản trước D (commit `2bc630c`). Các lệnh dưới chạy bản chiếu của checkout hiện tại. Xem [đối chiếu sau D](dynamic-context-projection.md).

```sh
.venv/bin/python -m pytest -q tests/test_context_replay.py
.venv/bin/python tests/fixtures/context_replay.py
.venv/bin/python tests/fixtures/context_replay.py ~/.cache/workagentive/deepseek-v4.1-flash-1017
```

Lệnh thứ hai chạy độc lập với DB, khóa API và tài nguyên tokenizer. Khi thiếu bộ đếm, kết quả ghi `COUNTER_UNAVAILABLE`. Lệnh cuối cần bộ tài nguyên 1017 đã kiểm tra digest. Mỗi dòng JSON là một mẫu. So sánh `baseline` với `shadow_1017`, bỏ qua `fit_ns` khi kiểm tra tính lặp lại. Trường này đo tổng thời gian kiểm tra dung lượng, gồm callback đếm token nếu có. Kiểm thử tự động dùng bộ đếm giả để kiểm tra lựa chọn dữ liệu.

## Nguồn và giới hạn

- [Hai fixture](../../tests/fixtures/context_baseline/) dựng lại từ journal demo theo thứ tự tìm dự án, Work, Risk. Mỗi lần gọi là một nhóm riêng. Risk trả `STALE`. Mẫu 24 có thêm một dòng dự án. ID và văn bản được thay bằng dữ liệu giả giữ kích thước đại diện. Không dùng văn bản thay thế để đánh giá chất lượng ngôn ngữ.
- [Trình phát lại](../../tests/fixtures/context_replay.py) dựng prompt v17 và năm schema từ mã nguồn, mô phỏng số dư và mô tả chuyên gia, dùng native tool calling, reasoning low và trả lời dạng văn bản. Không có toàn bộ payload gốc. Kích thước ban đầu khớp [hai lượt cũ](work-t9-runs.csv). Số byte sau thu gọn phụ thuộc phiên bản phép chiếu và dữ liệu dựng lại. Kết quả phát lại riêng Work trong kế hoạch dùng đầu vào khác.
- Chế độ so sánh chạy riêng trong bộ nhớ, không gửi HTTP, ghi ledger hay checkpoint. Chẩn đoán phân biệt số mục, tham chiếu, byte, dung lượng token request và số dư run qua các lý do kiểm tra. Xem thêm `scan_limit_exceeded` cho quét journal và `provider_failure` cho lỗi sau khi gửi.
- Khi đo gateway có ngân sách, dùng `trace_attempts()` và bọc từng lần gửi của transport đo bằng `http_attempt()`. Tra `trace.operations[operation_id].metrics()` trong phạm vi đánh giá. Mỗi thao tác có usage riêng và danh sách biên nhận theo thứ tự thử HTTP. Thiếu phép đo HTTP cho giá trị null. Thiếu usage ghi null và `USAGE_UNAVAILABLE`. Chỉ xuất chỉ số, không xuất khóa nối. Log lịch sử ghi tổng số thao tác, HTTP và biên nhận lần lượt 11/11/11 và 9/9/9. Thiếu khóa chung để ghép chắc chắn từng lần gửi cũ.
