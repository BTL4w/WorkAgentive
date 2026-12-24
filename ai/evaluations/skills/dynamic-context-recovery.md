# Phục hồi khi request vượt cửa sổ ngữ cảnh

25/12/2026 · [Giai đoạn F](dynamic-context-budget-implementation-plan.md) · Mốc đối chứng `90fb316` · Mặc định tắt thử lại

[Giai đoạn D](dynamic-context-projection.md) đã giữ đủ nguồn trong hai mẫu Work + Risk. Đợt này không thêm công cụ đọc lại ở E. Chỉ xử lý trường hợp provider từ chối một request đã qua kiểm tra cục bộ.

## Hành vi

[Gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py) đọc lỗi HTTP 400 có cấu trúc từ SDK. Với OpenRouter, cần cả `code=400` và `metadata.error_type=context_length_exceeded` theo [bảng mã lỗi OpenRouter](https://openrouter.ai/docs/api-reference/errors-and-debugging). Với OpenAI, gateway nhận diện `code=context_length_exceeded`. Không tìm cụm từ trong thông báo hoặc nội dung chat. Chỉ hai hồ sơ OpenRouter dưới đây được cấp quyền thử lại.

| Tình huống | Cách xử lý |
|---|---|
| Lỗi 400 khác, 401 hoặc 403 từ provider | Dừng lần gọi với `MODEL_UNAVAILABLE`, không tự gửi lại. Áp dụng cả khi tắt thử nghiệm. |
| Hết output, sai schema đầu ra, timeout, 429 | Giữ đường xử lý riêng. Không kích hoạt thu gọn vì tràn ngữ cảnh. |
| Tràn ngữ cảnh nhưng chưa bật, không đo được, hết lượt retry hoặc không thể giảm | Dừng với `HISTORY_LIMIT`. |
| Không còn ngân sách gọi model | Dừng với `BUDGET_EXHAUSTED` khi kiểm tra quota thử lại. |
| Được thử lại | Hủy preview, quyết toán lần bị từ chối, dựng lại từ journal, kiểm quyền và số dư, chỉ gửi khi prompt mới nhỏ hơn. |

[Runner](../../src/work_management_ai/agents/orchestrator/runner.py) đặt giới hạn lịch sử tạm thời thấp hơn một byte so với phần lịch sử vừa bị từ chối. Điều này buộc bộ chiếu chọn bản nhỏ hơn mà vẫn giữ mục tiêu và phần sửa lỗi. Trước khi giữ chỗ, gateway đo lại JSON UTF-8 của model, messages, tools và schema khi có. Dung lượng byte nhỏ hơn không bảo đảm số token ít hơn. Nếu tiếp tục bị từ chối, runner dừng. Không thay đổi cửa sổ, mức dự phòng đầu ra hay cách chọn endpoint.

Tối đa một lần thử lại, dùng chung hạn mức retry của lần quyết định trong checkpoint. Mỗi lần gửi có mã thao tác riêng. `retry_of` liên kết lần thử với lần đã quyết toán để [dịch vụ usage](../../../backend/app/modules/assistant/application/session_usage_service.py) kiểm tra giới hạn. Không tính phí cho việc dựng thử và không chạy lại delegation đã quyết toán. Chẩn đoán ghi `overflow_prompt_bytes` và `retry_prompt_bytes` khi có. Không lưu nội dung lỗi provider.

## Bật thử và quay lui

- Triển khai API và worker đọc được [pin mới](../../../backend/app/modules/assistant/application/driver_admission.py) trước khi mở cờ. Các pin cũ giữ nguyên JSON. Chính sách `smaller-prompt-v1` và phiên bản hồ sơ được lưu trong `execution_plan.driver_pin.context_recovery`. Không cần migration. Giới hạn tạm thời và nội dung request không ghi vào journal.
- `APP_ORCHESTRATOR_CONTEXT_RECOVERY_ORGANIZATIONS` là danh sách UUID dạng JSON, mặc định `[]`. Chỉ tổ chức đã vào tool loop và nhóm investigation mới được xét. Cờ này độc lập với cờ v17. [DriverAdmission](../../../backend/app/modules/assistant/adapters/tool_loop_runtime.py) đối chiếu model, endpoint, reasoning và cửa sổ với `1017-v1` hoặc `1214-auto-observe-v1`. 1214 vẫn giữ cận byte. Sai cấu hình khi tiếp quản pin mới dẫn đến `DRIVER_PIN_MISMATCH`.
- Để quay lui, xóa tổ chức khỏi danh sách và áp dụng lại cấu hình API, worker. Giữ worker hiểu pin mới cho đến khi các lượt cũ kết thúc. Quyền hiện tại vẫn được kiểm tra. Không sửa lịch sử hoặc tự chạy lại hành động đã thực hiện.

## Kiểm chứng

[Kiểm thử worker](../../../backend/tests/test_orchestrator_tool_loop_worker_integration.py) dùng tổ chức thử riêng, PostgreSQL thật và HTTP giả lập. Sau khi tắt cờ nhận lượt mới, worker vẫn xử lý pin đã lưu. Mô phỏng 400 rồi thành công, kiểm tra body thứ hai nhỏ hơn, giữ mục tiêu và hai bản ghi MODEL đều đóng với liên kết RETRY chính xác. [Kiểm thử runner](../../src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py) kiểm tra thêm preview, ngân sách, không lặp tool và dừng khi không thể giảm. [Kiểm thử gateway](../../tests/test_openai_tool_gateway.py) dùng SDK với HTTP giả lập.

Dùng các lệnh trong [kế hoạch](dynamic-context-budget-implementation-plan.md#5-lệnh-kiểm-tra-và-bàn-giao) trên PostgreSQL và Redis thử nghiệm. Có thể lọc theo `-k pinned_context_retry` để chạy riêng ca worker. Chưa mở cờ trên hệ thống đang chạy, chưa đánh giá câu trả lời live hay phát hành rộng.

Kết quả ngày 25/12/2026 gồm 633 ca AI, 49 ca admission backend, 90 ca tích hợp PostgreSQL và Redis cùng 1 ca worker mới chạy riêng. Tất cả đều qua. Ruff, Pyright và `docker compose config --quiet` đạt.
