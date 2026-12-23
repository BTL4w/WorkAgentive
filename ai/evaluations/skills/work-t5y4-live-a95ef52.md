# T5.y.4 · Kiểm thử live Sao Mai Checkout ngày 23/12/2026

Commit `a95ef52` trên `main`. Dùng DeepSeek `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter, chỉ định `sail-research/fp4`, ZDR, không chuyển nhà cung cấp. Gọi API ASGI và worker thật với Work 1.7, release `work-investigation-v4`, trên bản sao PostgreSQL của dữ liệu demo và Redis riêng. Giữ nguyên prompt và mã ứng dụng trong khi chạy.

## Phương pháp

- Lặp ba lần mỗi câu hỏi 3, 5, 7 và 8 theo [bộ Sao Mai](work-1.7-sao-mai-live-563f65c.md). Ca 7 dùng lại hội thoại và mốc đọc lịch sử gốc. Ba ca khác dùng hội thoại mới. Chạy tối đa ba job cùng lúc.
- Đối chiếu theo ID run trong PostgreSQL. Số lượt model và tool tính từ các khoản đã quyết toán. Giây tính từ lúc tạo job đến cập nhật cuối, gồm thời gian chờ khi thử lại. Cột Risk đếm số ID công việc phân biệt có bản ghi RISK_CONTEXT trong kết quả Work trả về, không đo số điểm còn hiệu lực.
- Cả 10 công việc đã được phân công. Có 3 việc hoàn tất và 7 việc quá hạn vào 23/12 theo giờ Việt Nam. Câu hỏi gốc của ca 3 vẫn nêu 6 việc. Hạn triển khai 22/12 vừa qua, nên số liệu đối chứng khác [lần chạy ngày 22/12](work-json-repair-live-b8a7b9d.md). Kết quả này không đủ để suy ra quan hệ nhân quả.

## Kết quả từng lượt

| Ca | Run | Trạng thái | Giây | Model gốc/tổng | Tool | Handoff | Tool từng lần giao Work | Risk |
|---|---|---|---:|---:|---:|---:|---|---:|
| 3 | `4b586173` | ANSWERED | 41 | 3/5 | 5 | 1 | 3 | 0 |
| 3 | `619f9cf1` | ANSWERED | 45 | 3/6 | 6 | 1 | 4 | 0 |
| 3 | `cc5d7d1f` | ANSWERED | 71 | 3/9 | 10 | 1 | 8 | 0 |
| 5 | `1cb02c54` | JOB_ATTEMPTS_EXHAUSTED | 159 | 4/12 | 23 | 3 | 19, 1 | 0 |
| 5 | `65e1fa70` | ANSWERED | 124 | 5/14 | 24 | 2 | 18, 2 | 0 |
| 5 | `5a541ba9` | NO_PROGRESS_LIMIT | 93 | 6/15 | 13 | 3 | 1, 1, 5 | 0 |
| 7 | `c16872ad` | ANSWERED | 49 | 2/5 | 4 | 1 | 3 | 0 |
| 7 | `507ffda1` | ANSWERED | 79 | 3/10 | 7 | 2 | 1, 4 | 0 |
| 7 | `4128e3ed` | ANSWERED | 92 | 4/11 | 11 | 2 | 3, 5 | 0 |
| 8 | `9599ccca` | ANSWERED | 98 | 6/12 | 12 | 3 | 4 | 0 |
| 8 | `509ee49f` | ANSWERED | 44 | 3/5 | 5 | 1 | 3 | 0 |
| 8 | `29b3e90c` | ANSWERED | 71 | 4/9 | 8 | 2 | 3 | 0 |

10/12 lượt có câu trả lời. Trung vị thời gian xử lý là 75 giây. Hai lượt không trả lời đều thuộc ca 5. Trạng thái ANSWERED chỉ xác nhận có phản hồi, không đảm bảo đủ bằng chứng.

## Phạm vi kiểm chứng T5.y.4

Trong 18 lần giao Work, có 12 lần `WORK_INVESTIGATION_VERIFIED`, 1 lần `WORK_VERIFIED_EVIDENCE_ONLY`, 2 lần `TOOL_OUTPUT_LIMIT`, 2 lần `WORK_SOURCE_INVALID` và 1 lần `NO_PROGRESS`. Lần trả bằng chứng một phần có mã `WORK_SOURCE_UNKNOWN`. Không lần nào ghi mã `TOOL_BATCH` trên kết quả một phần. Vì vậy chưa kiểm chứng được [nhánh mới của T5.y.4](work-t5y-results.md) bằng model thật. Ca mô phỏng trong [test Work](../../tests/test_work_live.py) vẫn là bằng chứng trực tiếp cho tình huống cần 6 lượt khi chỉ còn 4.

## Ca 5 · Phân công và điểm Risk

Không lượt nào cung cấp đủ điểm cho 10 công việc. Dữ liệu đọc được ở hai lượt đầu đều mang trạng thái `STALE`. Cần phân biệt điểm đã lưu với đánh giá còn hiệu lực.

- `1cb02c54` có 16 lệnh Risk thành công cho 8 nhiệm vụ, gồm đọc và xác minh. Lần giao Work đầu dừng với `TOOL_OUTPUT_LIMIT`. Sau các lần giao tiếp theo, còn một khoản `HANDOFF` chưa quyết toán. Lần chạy lại cuối gặp `INTERVAL_OPERATIONS_PENDING` khi [dịch vụ ngân sách](../../../backend/app/modules/assistant/application/session_usage_service.py) đóng khoảng thực thi. Job hết 3 lần thử. Bảng chỉ tính 23 lượt tool đã quyết toán. Thời gian gồm lúc khởi động lại trình thử để worker xử lý hàng đợi.
- `65e1fa70` có 14 lệnh Risk thành công cho 7 nhiệm vụ. Work cũng dừng vì `TOOL_OUTPUT_LIMIT`. Lần giao sau trả bản ghi một phần do `WORK_SOURCE_UNKNOWN`. Câu trả lời cuối xác nhận đúng 10 việc đã phân công, nhưng thiếu toàn bộ điểm. Câu “chưa có dữ liệu rủi ro nào được đọc” không phản ánh những lần đọc trước khi bàn giao thất bại.
- `5a541ba9` dừng với `NO_PROGRESS_LIMIT` sau ba lần giao Work. Không có lệnh Risk nào được thực thi.

Giới hạn kết quả [bàn giao Work chỉ đọc](../../src/work_management_ai/runtime/tool_pipeline.py) là 32.768 byte. Hai lần vượt giới hạn đều đã xác minh Risk. Cần kiểm tra kích thước kết quả sau khi đóng gói và khả năng trả tập bản ghi nhỏ hơn trên đường kết luận thông thường. Đọc thành công chưa đảm bảo Orchestrator nhận được bằng chứng.

## Các ca còn lại

- Ca 3 trả lời cả ba lượt. Cả ba bác bỏ hai nhận định, tìm thấy đường qua kiểm thử giả lập tránh callback và nhận ra có 7 việc quá hạn.
- Ca 7 trả lời cả ba lượt, xác định blocker ngân hàng và dùng mốc 23/12. Hai lượt phải giao lại Work sau lỗi tham chiếu nguồn.
- Ca 8 trả lời cả ba lượt. Các báo cáo xác định việc thiếu mã merchant sandbox cho 5 cửa hàng là trở ngại đang mở. Chưa đánh giá độc lập từng đề xuất điều hành.

## Chi phí và kiểm tra

Ghi nhận 113 phản hồi HTTP 200, 1.218.180 token vào, 127.857 token ra, tổng chi phí 0,08356662705 USD. Sổ ngân sách ghi 128 lượt tool đã quyết toán trên 12 run. Dấu vân tay của dự án, nhiệm vụ, liên kết phụ thuộc, blocker và đánh giá Risk không đổi. Không còn job đang chờ. Đã tắt tiếp nhận v4 trên bản sao thử nghiệm.
