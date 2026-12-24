# Work → Risk khi phản hồi có cả DSML và native tool calls

Ngày 24/12/2026, chạy trên main tại `abdfa15` kèm các thay đổi cục bộ, gồm cơ chế phục hồi `single_decision` có sẵn trong checkout. Dùng API ASGI, worker, PostgreSQL và Redis thử nghiệm riêng, release `work-investigation-v4`, OpenRouter `deepseek/deepseek-v4.1-flash-1214` qua `primalabs/mxfp4`. Tắt chuyển nhà cung cấp và bật ZDR. Mỗi lượt bắt đầu bằng hội thoại mới. Các nhóm chạy lần lượt gồm 3, 3, 4, 4, 3 và 3 hội thoại đồng thời.

> Trong dự án Sao Mai Checkout, hãy nhờ Work xác định công việc Kích hoạt sandbox ngân hàng trong danh sách task và đọc đánh giá Risk đã lưu của công việc đó. Sau đó nhờ chuyên gia Risk giải thích đánh giá cho đúng công việc bằng cách dùng lại tập bằng chứng của Work. Nêu giới hạn về độ mới và không thay đổi dữ liệu.

## Điều kiện kiểm tra

Ở [gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py), khi Orchestrator nhận native tool calls, phần văn bản kèm theo bị loại khỏi kết quả. Gateway vẫn xác thực từng lệnh và runtime kiểm tra quyền, phạm vi cùng quy tắc chạy song song. DSML đứng riêng vẫn bị chặn. [Test gateway](../../tests/test_openai_tool_gateway.py) kiểm tra cả streaming, markup trỏ sang công cụ khác và tham số native bị thiếu.

Đối chiếu từng run qua nhật ký thực thi. Kiểm tra Work dừng với `WORK_INVESTIGATION_VERIFIED`, Risk hoàn thành một lần, `evidence_set_ref` của lần bàn giao Risk trùng với ID lần gọi Work đã hoàn thành trong cùng run, và `RISK_CONTEXT` trỏ tới task đích. Kiểm tra câu trả lời có nêu giới hạn độ mới. So sánh dấu vân tay của dự án, task, quan hệ phụ thuộc, blocker và đánh giá Risk trước và sau từng nhóm.

## Kết quả

**15/20 lượt đạt (75%).** Cả 15 đều giao đúng bằng chứng cho Risk một lần và nêu trạng thái STALE. Trung vị thời gian từ lúc Orchestrator bắt đầu tới khi kết thúc là 61,4 giây. Sáu lượt trước khi sửa có 3 câu trả lời. Hai mẫu nhỏ và checkout có các thay đổi khác nên chưa thể quy toàn bộ chênh lệch cho bản sửa.

| Phản hồi khi bàn giao | Run theo thứ tự tạo hội thoại | Đạt |
|---|---|---|
| DSML kèm một lệnh Risk hợp lệ, xử lý ngay | 4b14986b, 06463334, 7627eba2 | 3/3 |
| DSML kèm nhiều lệnh, phục hồi được | 3f652e9c, 08eb82fd, ba2faa92, 2c4b3c59 | 4/4 |
| DSML kèm nhiều lệnh, phục hồi thất bại | dfd1892f, 3ce5c8b5, 9cac024d, 20e0ff71 | 0/4 |
| Nhiều lệnh không kèm DSML, phục hồi thất bại | 70aaaac6 | 0/1 |
| Các lượt còn lại | e5cf9377, b78c4f33, 544a86cf, a076c372, f7c14f2b, 90e9627c, 9fe95275, c34b88fa | 8/8 |

Đối chiếu phản hồi của từng worker với run bằng toàn bộ các cặp số token vào và ra trong sổ quyết toán. Mỗi run khớp duy nhất một nhóm phản hồi. Worker nhận job theo thứ tự khác với thứ tự tạo hội thoại.

Cả 5 lượt lỗi đều chặn nhóm gọi vi phạm `TOOL_BATCH_REQUIRES_READS`, rồi nhận HTTP 400 hai lần và kết thúc với `MODEL_UNAVAILABLE`. Riêng `dfd1892f` còn gặp `DELEGATION_CONTEXT_DENIED` trước đó. Trong 17 lượt có ghi tên schema trên đường truyền, cả 11 phản hồi 400 đều ứng với `single_decision`, cùng schema cũng nhận 4 phản hồi 200. Ba lượt đầu không ghi trường này. Chưa xác định nguyên nhân phía nhà cung cấp.

Không thấy DSML trong các tin nhắn trả về hay payload phiên đã lưu. Cả 117 lần gọi trong `tool_invocations` đều chỉ đọc, thành công và dấu vân tay của 5 nhóm dữ liệu khớp qua 6 đợt. Tất cả 20 job đã kết thúc. 170 phản hồi HTTP 200 báo tổng 1.429.303 token vào, 120.181 token ra và 0,0389952 USD. 13 phản hồi 400 không có số liệu chi phí.

Kiểm tra ngoại tuyến trong thư mục `ai` bằng `python -m pytest -q -m "not live_provider"` đạt 2.157 test, loại 17 test. Bộ `tests/test_openai_tool_gateway.py` đạt 113 test. Ruff và Pyright đạt trên hai file Python liên quan.
