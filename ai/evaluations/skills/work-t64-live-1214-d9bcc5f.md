# Sao Mai Checkout · T6.4 với DeepSeek V4.1 Flash 1214 · 24/12/2026

## Cách chạy

Dùng cùng bộ câu hỏi và mốc hội thoại của [lần chạy 1017](work-t64-live-d9bcc5f.md) trên main tại `d9bcc5f` với các thay đổi T6.4 trong thư mục làm việc. API ASGI và worker chạy trên bản sao PostgreSQL và Redis thử nghiệm. Work 1.7 dùng `work-investigation-v4`. Giữ giới hạn 8 lượt model gốc, 24 lượt model chung và 24 lượt tool. Gửi yêu cầu qua OpenRouter với ZDR, chỉ cho phép `primalabs/mxfp4`, tắt chuyển nhà cung cấp dự phòng. Ca 5 chạy ba lần song song. Các ca 3, 8 và 7 chạy cùng nhau theo từng nhóm, chỉ ca 7 cố định lịch sử.

Phiên trước dừng giữa nhóm thứ hai của các ca 3, 8 và 7. Worker nhận lại ba job sau khi hết hạn khóa, cả ba kết thúc với `BUDGET_EXHAUSTED`. Các run `ef052491`, `607fcf03`, `6cc981f1` lần lượt còn 5, 2 và 5 bản ghi usage chưa đóng khi loại trừ POOL. Mỗi run còn một MODEL chưa đóng. Cần kiểm tra quá trình quyết toán khi worker bị ngắt. Chạy lại cả nhóm với run mới để đủ ba mẫu không gián đoạn mỗi ca. Giữ nguyên các lượt lỗi model trong mẫu.

## Kiểm tra riêng Work → Risk

Run `26283155` trên bản sao độc lập trả lời sau 87 giây với 13 lượt model và 10 lượt tool, chi phí 0,003489952 USD. **Bàn giao thất bại.** Work đã đọc đánh giá của task Kích hoạt sandbox ngân hàng. Orchestrator dùng cùng ID của RISK_CONTEXT (`2b818946…`) cho cả `context_ref_ids` và `evidence_set_ref`. ID tập phải là ID lần gọi Work (`01ccc927…`). Runtime từ chối với `DELEGATION_CONTEXT_DENIED`. Không có lần chạy chuyên gia Risk. Câu trả lời nêu rõ giới hạn này và trạng thái STALE, không đưa ra điểm hiện hành.

## Kết quả 12 lượt không gián đoạn

11/12 lượt trả lời. Thời gian trung vị của 12 lượt là 83.5 giây. Trạng thái ANSWERED chỉ xác nhận có câu trả lời. Chưa chấm độc lập toàn bộ nội dung.

| Ca | Run | Giây | Kết quả |
|---|---|---:|---|
| 3 | 6876e105 | 79 | TOOL_ARGUMENTS_INVALID |
| 3 | 3d7dc1f5 | 68 | ANSWERED |
| 3 | 6c339d4c | 76 | ANSWERED |
| 5 | 53def05f | 100 | ANSWERED |
| 5 | 677852eb | 82 | ANSWERED |
| 5 | 084d5927 | 81 | ANSWERED |
| 7 | 1ae15043 | 85 | ANSWERED |
| 7 | 3075fc6b | 98 | ANSWERED |
| 7 | e4e9858b | 93 | ANSWERED |
| 8 | 6b385b3d | 97 | ANSWERED |
| 8 | 025c8d18 | 71 | ANSWERED |
| 8 | 2eb570aa | 117 | ANSWERED |

## Đối chiếu kết quả

- Ca 3, `6876e105` bị từ chối hai lần liên tiếp. Orchestrator gửi cả tập Work lẫn 2 rồi 4 tham chiếu riêng, trái với [hợp đồng bàn giao](../../src/work_management_ai/tools/delegation/contracts.py). Hai lượt còn lại tìm được nhánh kiểm thử giả lập bỏ qua callback và đếm đúng 7 task quá hạn. Tuy nhiên, `3d7dc1f5` nói không task quá hạn nào nằm trên mọi đường tới triển khai, rồi lại ghi đúng Nghiệm thu thanh toán QR nằm trên cả 3 đường. Dữ liệu xác nhận nghiệm thu đã quá hạn và là tiền nhiệm trực tiếp duy nhất của triển khai.
- Ca 5 có 9, 3 và 2 task được đọc Risk trên tổng số 10. Cả ba lượt nêu STALE. Lượt đầu chạm TOOL_OUTPUT_LIMIT. Hai lượt sau ghi nhận missing_final_call rồi trả lời từ bằng chứng đã xác minh với NO_PROGRESS. Không thể suy rộng kết quả cho các task chưa đọc.
- Ca 8 cả ba lượt nhận ra triển khai 22/12 trễ 2 ngày. Ca 7 cả ba lượt có câu trả lời.
- Trong 12 lượt, 12 tập Work qua kiểm tra fingerprint và liên kết nguồn. Không có yêu cầu bàn giao Risk nào được ghi vào nhật ký thực thi. Bản 1017 có 3 lần bàn giao tự nhiên thành công nhưng 3 lượt benchmark bị chặn hạn mức. Mẫu nhỏ và nhà cung cấp khác nhau, chưa thể kết luận bản nào tốt hơn.

## Chi phí và dữ liệu

12 lượt chính ghi nhận 115 phản hồi HTTP 200, 1.635.938 token vào, 68.264 token ra và 0,038728008 USD. Tính cả nhóm bị ngắt và ca riêng có 145 phản hồi HTTP 200, đều từ DeepSeek V4.1 Flash 1214 qua PrimaLabs, tổng ghi nhận 0,047077008 USD. Hai yêu cầu trong nhóm bị ngắt không có biên nhận nên chưa xác định chi phí cuối cùng.

Không còn job chờ. Cả 12 lượt chính đã đóng các bản ghi usage ngoài POOL. Dấu vân tay dự án, 10 task, 11 quan hệ, 2 blocker và 50 đánh giá Risk khớp trước và sau trên cả hai bản sao. Đã tắt tiếp nhận v4 trên hai bản sao.
