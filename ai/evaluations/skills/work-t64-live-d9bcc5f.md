# Sao Mai Checkout · T6.4 · 24/12/2026

**7/12 lượt trả lời.** Hai lượt lỗi ứng dụng, ba lượt cuối bị OpenRouter chặn do khóa chạm hạn mức tháng. Cả 3 lần Orchestrator tự dùng tập Work cho Risk đều bàn giao đúng task. Lượt kiểm tra riêng với fingerprint Risk cũng thành công.

## Phạm vi

Chạy trên main tại `d9bcc5f` với Work 1.7, Risk 1.2, `work-investigation-v4`, API ASGI và worker thật trên bản sao PostgreSQL, Redis thử nghiệm. Provider OpenRouter `deepseek/deepseek-v4.1-flash-1017` qua `sail-research/fp4`. Giữ nguyên giới hạn 8 lượt model gốc, 24 lượt model chung và 24 lượt tool. Dùng cùng câu hỏi và thứ tự nhóm như [T6.2.2](work-t622-live-3128538.md). Ca 5 chạy ba lượt song song, sau đó ba nhóm ca 3, 8, 7. Chỉ ca 7 dùng mốc hội thoại cũ. So sánh bao gồm cả T6.3 và T6.4, mỗi ca chỉ có ba mẫu.

## Kết quả benchmark chính

| Ca | Run | Giây | Kết quả |
|---|---|---:|---|
| 5 | 0d4e4554 | 65 | ANSWERED, 4 task có kết quả Risk |
| 5 | e4d48f46 | 74 | ANSWERED, 7 task có kết quả Risk |
| 5 | c5f36cdf | 93 | ANSWERED, 9 task có kết quả Risk |
| 3 | 95926ad0 | 136 | JOB_ATTEMPTS_EXHAUSTED |
| 8 | c6812b8c | 126 | ANSWERED, chuyển TASK sang Risk |
| 7 | 2f342e11 | 43 | TOOL_OUTPUT_INVALID |
| 3 | 54f8b5d1 | 63 | ANSWERED, tìm đúng nhánh kiểm thử giả lập bỏ qua callback và đếm 7 task quá hạn |
| 8 | 94b2563d | 90 | ANSWERED, chuyển TASK sang Risk |
| 7 | bfd03748 | 78 | ANSWERED, chuyển TASK sang Risk |
| 3 | 08e9a663 | 7 | MODEL_UNAVAILABLE, HTTP 403 |
| 8 | 1594d037 | 7 | MODEL_UNAVAILABLE, HTTP 403 |
| 7 | 0bf04e15 | 18 | MODEL_UNAVAILABLE, HTTP 403 |

Ca 5 có 8, 14 và 18 lượt risk.read thành công kể cả xác minh. Số task phân biệt được đọc và bàn giao là 4, 7 và 9, so với 0, 5 và 1 lần trước. Tất cả đều STALE. Work tự đọc Risk trong ba lượt này. Chưa thể quy thay đổi độ phủ cho T6.4. Hai lượt sau dùng WORK_VERIFIED_EVIDENCE_ONLY với TOOL_OUTPUT_LIMIT. Lượt thứ ba suy rộng tình trạng điểm ra cả dự án dù chỉ có 9/10 task được kiểm tra.

Cả hai lượt ca 8 có trả lời đều ghi nhận triển khai 22/12 đã trễ 2 ngày. Ca 7 có trả lời phân biệt được nhánh bỏ qua sandbox. Chưa chấm độc lập toàn bộ khuyến nghị.

Có 81 phản hồi HTTP 200 và 7 phản hồi 403 do hạn mức tháng trong nhóm cuối. Ghi nhận 991.113 token vào, 108.324 token ra và 0,08617813755 USD ở benchmark chính. Không so sánh tổng chi phí hoặc độ trễ với lần trước vì ba lượt bị gián đoạn. Không còn job chờ. Dấu vân tay dự án, 10 task, 11 quan hệ, 2 blocker và 50 đánh giá Risk khớp trước và sau trên cả hai bản sao và khớp T6.2.2. Đã tắt tiếp nhận v4 trên hai bản sao và dừng các container thử nghiệm.

## Xác minh bàn giao Work → Risk

Trong 12 lượt chính, 7 tập Work qua kiểm tra fingerprint payload và liên kết nguồn. Cả 3 lần giao Risk sau Work đều chọn tập và một tham chiếu TASK. Đối chiếu nhật ký và risk.read xác nhận đúng ID, phiên bản khi đọc và đúng ID khi trả kết quả ở cả 3 lần. Hai run `94b2563d` và `bfd03748` dùng STORED_RATIONALE_FALLBACK. Không có lượt giao lại cho Work.

Chạy thêm một lượt trên bản sao độc lập trong lúc nhóm thứ hai đang chạy. Lượt này không tính vào 12 mẫu chính. Yêu cầu Work tìm task Kích hoạt sandbox ngân hàng và đọc đánh giá đã lưu, sau đó yêu cầu Risk giải thích bằng chứng vừa thu được. Model tự chọn đối số. Không chèn lệnh gọi tool.

- Run `9a29b2cd` nhận được Summary và schema mới. Model chọn đúng một nguồn từ tập Work. Nhật ký xác nhận lần đọc đầu tiên của Risk dùng đúng ID, phiên bản task và fingerprint của RISK_CONTEXT. Kết quả trả về đúng task và câu trả lời ghi nhận STALE, không đưa ra điểm hiện hành.
- Lượt này trả lời sau 36 giây, 8 lượt model, 6 lượt tool gồm hai lần bàn giao. Chi phí 0,00424810245 USD. Work đọc Risk hai lần và chuyên gia Risk đọc hai lần nữa. T6.4 giữ liên kết nguồn khi chuyển agent, chưa tiết kiệm các lượt xác minh.
- Trong ca 8, run `c6812b8c` chọn một TASK từ tập có 10 task. Risk đọc đúng task và phiên bản, không dùng fingerprint của TASK làm fingerprint đánh giá. Câu trả lời nêu rõ điểm Risk của sandbox đã cũ.

## Hai lỗi cần xử lý

1. **Ca 3, run `95926ad0`**. Work yêu cầu làm rõ với 23 dòng bằng chứng và 7 mục phạm vi. Nhật ký ghi `tool.denied` với `TOOL_OUTPUT_LIMIT`. Khi quyết toán, [dịch vụ usage](../../../backend/app/modules/assistant/application/session_usage_service.py) gặp `INTERVAL_OPERATIONS_PENDING`. Sau ba lần thử, job dừng ở `JOB_ATTEMPTS_EXHAUSTED`, còn một HANDOFF và một INTERVAL chưa đóng. Cần kiểm thử phục hồi khi kết quả yêu cầu làm rõ vượt giới hạn dung lượng.
2. **Ca 7, run `2f342e11`**. Work hoàn tất với 20 dòng bằng chứng. Lần bàn giao thất bại với `TOOL_OUTPUT_INVALID`. Kiểm tra lại payload đã lưu bằng [WorkIntelligenceOutput](../../src/work_management_ai/agents/work_intelligence/contracts.py) tái hiện lỗi độ dài của `read_coverage`. Có 10 mục trong khi hợp đồng chỉ nhận 8. [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) gắn phạm vi bằng `model_copy(update=...)` trước khi bàn giao. Cần đồng bộ giới hạn với ngân sách đọc và kiểm tra hợp đồng trước khi trả kết quả. Bỏ bớt trang có thể làm sai độ phủ.

Cả hai lỗi xảy ra trước khi giao cho Risk. Chưa xác định chúng xuất hiện lần đầu ở phiên bản nào.
