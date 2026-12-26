# Đối chứng v18 và v19 trên Sao Mai Checkout

27/12/2026 · Mã chạy `9a4b39b` · [Thiết kế H3](work-h3-answer-review.md) · [Số liệu từng cặp](v19-replay.csv)

**Giữ v19 tắt mặc định.** Các kết quả dưới đây đo hoạt động của runtime với quyết định model được lập sẵn. Sau khi bổ sung hạn mức OpenRouter, đã chạy [đối chứng live](v19-live.md) để đo chất lượng câu trả lời, độ trễ và chi phí.

## Kết quả ngoại tuyến

Sáu cặp đầu gồm một lần giữ nguyên và một lần sửa trên mỗi ca. Cả hai phiên bản xuất được câu trả lời ở cả sáu cặp. Tổng số lượt model của Orchestrator tăng từ 18 lên 24. Số lượt gọi công cụ giữ nguyên. Lượng token đầu vào ước tính của Orchestrator tăng từ 162.796 lên 222.675, tương đương **36,8%**. Mức tăng này phụ thuộc độ dài văn bản và lượng bằng chứng trong từng mẫu.

| Ca | Dữ liệu dùng để kiểm tra | Lượt model v18 → v19 mỗi lần | Token đầu vào tăng thêm khi giữ nguyên / sửa |
|---|---|---:|---:|
| 5 | Đủ 10 điểm ở mẫu giữ nguyên. Mẫu sửa có 3 điểm và 7 việc chưa kiểm tra. | 3 → 4 | 9.364 / 9.467 |
| 7 | Câu hỏi tiếp nối ca 1, có tham chiếu dự án. Mẫu sửa nhầm điều kiện bắt buộc với mọi đường đi. | 2 → 3 | 8.824 / 8.812 |
| 8 | Bản nháp 5.002 và 6.240 ký tự. Mẫu sửa có hai lỗi về trạng thái và nguyên nhân. | 4 → 5 | 11.440 / 11.972 |

Ba cặp thử tải riêng dùng bản nháp dài 20.000 ký tự, bằng trần văn bản công khai. v18 xuất được cả ba. v19 dừng với `HISTORY_LIMIT` trước khi gửi yêu cầu kiểm tra ở cả ba ca. Bản nháp và bằng chứng cùng nằm trong đầu vào của lượt kiểm tra. Giới hạn ký tự của câu trả lời không bảo đảm yêu cầu này vừa ngân sách byte. Đây là thử tải chủ động, chưa có số liệu về tần suất xảy ra trong sử dụng thực tế.

## Phương pháp và giới hạn

- [Bộ chạy](../../tests/fixtures/work_review_replay.py) dùng [dữ liệu T9](../../tests/fixtures/checkout_t9.py) và hai kho trạng thái độc lập. Ca 7 nhận lịch sử mô phỏng của ca 1. Bản nháp ca 8 được đệm bằng văn bản tổng hợp để khớp hai độ dài [đã ghi nhận ở v18](v18-synthesis.md).
- Mỗi cặp phải trùng toàn bộ đầu vào gửi tới model qua bước tổng hợp. Bước kiểm tra v19 nhận đúng bản nháp và các kết quả Work, Risk đã thấy. Không thay đổi prompt hay ngân sách runtime. Hai lần chạy cho tập CSV giống nhau từng byte.
- Ước tính bằng tokenizer và chat template [DeepSeek 1214](dynamic-context-calibration.md) trên dữ liệu đầu vào do gateway OpenRouter dựng ngoại tuyến, gồm cả schema của bước kiểm tra. Chưa hiệu chuẩn schema này trên provider. Các con số chỉ gồm đầu vào Orchestrator, không gồm model con, token đầu ra, reasoning hay hiệu ứng bộ nhớ đệm. Ô trống trong CSV biểu thị bước kiểm tra chưa được gửi.
- Quyết định sửa đã được cung cấp trước. Chỉ đối chứng live mới cho biết model phát hiện bao nhiêu lỗi và có sửa sai nội dung đúng hay không. Đợt live dùng cùng câu hỏi cho cả hai bản nhưng model tự chọn dữ liệu và tự tạo bản nháp. Do đó không thể quy toàn bộ chênh lệch giữa hai bản cho riêng bước kiểm tra.

## Chạy lại

Dùng các tệp tokenizer đã xác minh ở [giai đoạn B](dynamic-context-calibration.md). Các lệnh sau chạy ngoại tuyến từ thư mục `ai`.

```bash
.venv/bin/python -m pytest -q tests/test_work_t9.py tests/test_work_review.py
PYTHONPATH=tests .venv/bin/python -m fixtures.work_review_replay \
  "$HOME/.cache/workagentive/deepseek-v4.1-flash-1214" > /tmp/v19-replay.csv
diff -u evaluations/skills/v19-replay.csv /tmp/v19-replay.csv
```
