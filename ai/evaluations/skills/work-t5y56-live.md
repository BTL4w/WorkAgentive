# T5.y.5 và T5.y.6 · Sao Mai Checkout ngày 23/12/2026

Chạy trên bản sửa từ `c40a9c4` ở `main`. Đối chứng với [T5.y.4](work-t5y4-live-a95ef52.md) bằng cùng bốn câu hỏi, mỗi câu ba lần. Dùng API ASGI, worker, Work 1.7 và release `work-investigation-v4` trên bản sao PostgreSQL và Redis riêng. Model `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter, endpoint `sail-research/fp4`. Ca 7 dùng lại mốc đọc lịch sử cũ. Các ca khác tạo hội thoại mới.

## Cách đọc

- Giây tính từ lúc tạo job đến lần cập nhật cuối. Cột model ghi số lượt Orchestrator và số lượt toàn run. Số lượt tool đã quyết toán bao gồm bàn giao. Giới hạn toàn run giữ ở 24.
- Cột Risk đếm số công việc phân biệt có bản ghi `RISK_CONTEXT` trong kết quả Work. Lượt giao thẳng cho chuyên gia Risk được ghi riêng trong nhận xét. Các bản ghi `STALE` có thể có điểm rỗng.
- `ANSWERED` cho biết hệ thống đã trả lời. Chưa chấm độc lập toàn bộ nhận định và đề xuất. Số mẫu ít và các lần chọn công cụ khác nhau, nên chưa thể quy mọi thay đổi cho bản sửa.

## Kết quả

| Ca | Run | Trạng thái | Giây | Model gốc/tổng | Tool | Handoff | Tool từng lần giao Work | Risk |
|---|---|---|---:|---:|---:|---:|---|---:|
| 3 | `975843ab` | ANSWERED | 80 | 3/7 | 5 | 1 | 3 | 0 |
| 3 | `b7cf5d62` | ANSWERED | 68 | 4/7 | 5 | 1 | 3 | 0 |
| 3 | `7d727ff4` | ANSWERED | 51 | 3/6 | 5 | 1 | 3 | 0 |
| 5 | `a118990a` | ANSWERED | 87 | 3/10 | 21 | 1 | 19 | 8 |
| 5 | `1ad7968b` | ANSWERED | 62 | 4/8 | 8 | 2 | 3 | 0 |
| 5 | `4209a6bf` | ANSWERED | 117 | 4/13 | 24 | 2 | 5, 16 | 7 |
| 7 | `61a44307` | ANSWERED | 68 | 2/5 | 8 | 1 | 7 | 0 |
| 7 | `04f7428e` | ANSWERED | 175 | 4/15 | 14 | 2 | 7, 4 | 0 |
| 7 | `a5b30ccc` | ANSWERED | 59 | 2/5 | 5 | 1 | 4 | 0 |
| 8 | `bca6f2a2` | ANSWERED | 96 | 4/11 | 10 | 2 | 5 | 1 |
| 8 | `90a3f9cb` | ANSWERED | 95 | 4/8 | 9 | 2 | 4 | 0 |
| 8 | `8d288ce3` | ANSWERED | 72 | 4/8 | 9 | 2 | 4 | 0 |

12/12 lượt có phản hồi, so với 10/12 ở T5.y.4. Trung vị thời gian xử lý là 76 giây, trước đó 75 giây. Sổ ngân sách ghi 103 lượt model và 123 lượt tool. Không có khoản MODEL, TOOL hoặc HANDOFF chưa quyết toán. Không có job chờ. Dấu vân tay của dự án, công việc, quan hệ phụ thuộc, blocker và đánh giá Risk giữ nguyên. Đã tắt tiếp nhận v4 trên bản sao và dừng Redis thử nghiệm.

Trình theo dõi HTTP ghi nhận 102 phản hồi 200 với 1.171.517 token vào và 126.271 token ra, chi phí ghi nhận 0,07695255345 USD. Một yêu cầu của run `04f7428e` không có biên nhận HTTP trong log, nên chưa xác định tổng chi phí thực.

## Phạm vi xác minh và lỗi còn lại

- **Ca 5** trả lời 3/3 so với 1/3 ở T5.y.4. Cả ba xác nhận đủ 10 công việc đã phân công. Run `a118990a` đi qua nhánh thu gọn với mã chẩn đoán `TOOL_OUTPUT_LIMIT`, trả 8 bản ghi Risk đã xác minh sau 19 lượt tool Work. Run `4209a6bf` trả 7 bản ghi Risk. Run `1ad7968b` gặp `WORK_SOURCE_UNVERIFIED`, rồi Orchestrator giao riêng cho Risk kiểm tra một việc. Các điểm đọc được đều ở trạng thái `STALE`, giá trị rỗng. Không lượt nào xác minh đủ Risk cho cả 10 việc.
- **Ca 7** có một kết luận sai ở run `04f7428e`. Lần giao Work đầu gặp `WORK_SOURCE_INVALID`, lần sau hết thời gian điều tra. Orchestrator vẫn khẳng định mọi đường tới nghiệm thu đều qua sandbox. Đối chiếu 11 cạnh trong PostgreSQL cho thấy đường từ Chốt quy tắc ghi nhận giao dịch qua Viết bộ kiểm thử với máy chủ giả lập và Kiểm thử giao dịch QR đầu cuối tới Nghiệm thu thanh toán QR. Đường này tránh cả sandbox và callback. Sự tồn tại của đường này không đủ để kết luận có thể bỏ qua các điều kiện đầu vào khác khi nghiệm thu.
- Run `a5b30ccc` cũng xác định đúng blocker ngân hàng nhưng nói sandbox có 0 phụ thuộc đầu vào. Dữ liệu có một cạnh từ Chốt quy tắc ghi nhận giao dịch tới Kích hoạt sandbox ngân hàng. Cần phân biệt số điều kiện đầu vào với số điều kiện chưa hoàn thành.
- **Quyết toán** được kiểm tra trực tiếp bằng [ca giả lập lỗi Assignment](../../tests/runtime/test_delegate_agent_v2.py), gồm lần gọi đầu, khôi phục sau gián đoạn và phát lại. Bộ live này không tái hiện lỗi Assignment của `1cb02c54`. Xem [kết quả phát lại hai ca quá dung lượng](work-t5y-results.md).

## Kiểm thử bổ sung

Bộ AI ngoại tuyến qua 2.066 kiểm thử, loại 17 ca theo bộ lọc `not live_provider`. Ruff, Pyright và 12 ca đánh giá Orchestrator giả lập đều qua. Với PostgreSQL, 12 ca mô phỏng ngắt worker không chạm điểm ngắt khi dùng cấu hình thử live. Chạy lại hai bộ `test_orchestrator_usage_integration.py` và `test_skill_decisions_integration.py` với cấu hình test riêng trên cùng cơ sở dữ liệu kiểm thử đã qua 47/47. Chưa xác định biến cấu hình cụ thể gây khác biệt.
