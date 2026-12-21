# T4 · Tiếp tục hội thoại Sao Mai sau khi đổi định dạng dữ liệu

Ngày 21/12/2026, mốc so sánh `aad0f5f`. **Chọn đúng dự án và đọc lại dữ liệu trong 3/3 lần sau sửa, so với 0/2 trước sửa.** Mẫu nhỏ này kiểm tra đường đi của tham chiếu. Chưa đánh giá toàn bộ chất lượng tư vấn.

## Điểm mất dữ liệu

Hai tin nhắn cách nhau 3 giờ 35 phút 36 giây. Cặp hỏi đáp trước đã hoàn tất, còn hạn và đã xác minh đầu ra. Lượt sau trong lịch sử giao Work với danh sách tham chiếu rỗng và gặp `BUDGET_EXHAUSTED`.

Trên bản sao PostgreSQL cô lập, cố định mốc truy vấn ngay trước tin nhắn thứ hai. Giữ cùng tổ chức, thành viên và hội thoại. Dùng câu hỏi thử bằng tiếng Việt về rủi ro sau khi tháo điểm nghẽn, yêu cầu kiểm tra lại dữ liệu và không nhắc tên dự án. Chạy qua API và worker với OpenRouter, nhà cung cấp Sail Research. Không phát lại nguyên văn câu hỏi gốc. Không tăng ngân sách.

| Bản chạy | Quan sát |
|---|---|
| Trước sửa, 2 lần | `prior_turns` chọn đúng cặp. `_prior_history` loại cả cặp với `CONTEXT_REVOKED`. Model nhận 0 tham chiếu, hỏi lại tên dự án cả hai lần. |
| Chỉ sửa xác minh, 1 lần | Giữ 25 tham chiếu trong 5.712 byte trên 48.000 byte. Work nhận đúng dự án nhưng khi đọc mới gặp `HISTORY_INVALID`. |
| Sửa cả hai chặng, 3 lần | Hai nguồn dự án đều qua kiểm tra. Model và danh sách cho phép cùng có một `PROJECT`. Cả ba lần giao Work đúng một tham chiếu, đọc lại 10 công việc, 11 phụ thuộc và 2 blocker. Câu trả lời nhận diện cụ thể điểm nghẽn sandbox ngân hàng và rủi ro tiến độ. |

Loại một lượt đo trung gian do lỗi biến đếm trong script quan sát. Mỗi lần phát lại đều dùng cùng mốc lịch sử, không dùng kết quả lần trước làm ngữ cảnh.

## Nguyên nhân và cách kiểm tra

- Hai nguồn dự án, 11 phụ thuộc và 2 blocker đều hợp lệ. Cả 10 công việc vẫn đúng phiên bản nhưng dấu vân tay chỉ khớp với bốn trường trước `7a25d88`. Sau thay đổi này dữ liệu có thêm thông tin mô tả và phân công.
- Sau khi đọc bằng quyền hiện tại và kiểm tra phiên bản, backend chấp nhận thêm đúng dấu vân tay của `title`, `project_id`, `status`, `due_date` với nguồn `TASK`. Work tạo mã tham chiếu riêng cho định dạng mới để tránh cùng mã mang hai dấu vân tay. Giữ nguyên kiểm tra xung đột, lịch sử đã lưu và quy tắc chọn đích.
- [Kiểm thử lịch sử](../../tests/runtime/test_tool_loop_history.py) dựng lại ngữ cảnh hai lần cho tin gộp, chuỗi ba lượt, đổi dự án, hai ứng viên, lượt xen giữa, mất quyền và thiếu ngân sách. Kiểm tra thêm các phạm vi tổ chức, thành viên, hội thoại. [Kiểm thử giao việc](../../tests/runtime/test_delegate_agent_v2.py) từ chối ID tài nguyên và tham chiếu giả. [Kiểm thử backend](../../../backend/tests/test_assistant_work_tools.py) kiểm tra dữ liệu cũ, mới, sai phiên bản và mất quyền.

## Hai ca độc lập trên bản sửa cuối

- Tin gộp trong hội thoại mới trả lời đủ điểm nghẽn sandbox, rủi ro còn lại và ưu tiên ba ngày.
- Chuỗi ba tin hoàn tất cả ba lượt. Lượt hai giao Work một tham chiếu `project` từ lượt đầu và đọc lại dữ liệu. Lượt ba dùng lịch sử đã tái xác minh để tư vấn cho ngày 21–23/12, không gọi lại Work. Lượt ngay trước không cung cấp ứng viên dự án cho handoff.
- Trong một chuỗi khác trên bản sửa trung gian, lượt ba chọn đúng dự án nhưng gặp `TOOL_OUTPUT_LIMIT`, sau đó hết lượt thử khi tiếp tục job (`JOB_ATTEMPTS_EXHAUSTED`). Chưa kết luận nguyên nhân hết lượt thử. Cần kiểm tra riêng với T5, phân biệt với lỗi vượt số chỗ trong nhóm `TOOL_BATCH`.
