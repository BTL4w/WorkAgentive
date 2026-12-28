# H16 · Bản sửa bị cụt ở tên có dấu ngoặc kép

29/12/2026 · [Tám lượt đo](work-h16-quoted.jsonl) · [Kiểm thử ngoại tuyến](../../tests/test_work_h16.py) · [Thí nghiệm H15](work-h15-review.md)

**Ở cả năm lượt lỗi, trường `replacement` trong phản hồi HTTP của OpenRouter đã dừng ngay sau “Việc In tem ”.** Cả tám lượt đều giữ nguyên dữ liệu qua LangChain và bước xác thực của WorkAgentive. Điểm mất nội dung nằm trước khi SDK phía ứng dụng đọc phản hồi. Không quan sát được đầu ra của model trước khi PrimaLabs và OpenRouter xử lý, nên chưa thể quy lỗi riêng cho DeepSeek hay cho một dịch vụ trung gian.

| Cấu hình | Lượt | Nội dung đủ ở HTTP | Cụt, áp dụng thành công | Cụt, sửa trùng dòng nên bị từ chối |
|---|---:|---:|---:|---:|
| H15 C | 5 | 1 | 2 | 2 |
| H14 | 3 | 2 | 1 | 0 |
| Tổng | 8 | 3 | 3 | 2 |

Trong lượt 1, giá trị trong chuỗi JSON của `tool_calls[0].function.arguments` đã là `"replacement":"Việc In tem "`. Dấu cách cuối chuỗi cũng được giữ nguyên. Lượt 3 và 8 mỗi lượt có sẵn hai yêu cầu sửa dòng 1 với cùng chuỗi bị cụt. Ba lượt đủ nội dung đều dùng `&quot;Kệ A&quot;`. Đây là tương quan trên một ca, chưa chứng minh được cơ chế gây lỗi hoặc hiệu quả của việc đổi encoding.

## Cách đo

Chỉ dùng ca giả lập `quoted` trong [bộ H15](ablation/work_h13_cases.py). Gửi tuần tự tới `deepseek/deepseek-v4.1-flash-1214` qua OpenRouter, cố định `primalabs/mxfp4`, tắt chuyển tuyến, suy luận và streaming. Trước khi gửi, đối chiếu SHA-256 trên byte của từng request với [đợt H15](work-h15-grid.csv). Cả tám đều khớp cấu hình tương ứng. Dùng lại giới hạn đầu ra 8.192 token. Cả tám có biên nhận HTTP 200 từ PrimaLabs và `finish_reason=tool_calls`, mỗi lượt dùng 161–220 token đầu ra. Tổng 34.069 token đầu vào, 1.478 token đầu ra, 0,000786172 USD. Không thử lại.

Các điểm quan sát trong tiến trình đánh giá được cô lập với ứng dụng.

1. Đọc phản hồi HTTP trước khi chuyển cho SDK. Lưu `http_arguments` dưới dạng chuỗi gốc sau khi giải mã lớp JSON ngoài. Không lưu toàn bộ HTTP, khóa, header hay mã phiên.
2. Sao chép `args` từ `AIMessage.tool_calls` ngay sau khi LangChain trả về vào `langchain_calls`. Kiểm tra không có `invalid_tool_calls`.
3. Lưu `decision` sau khi [gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py) kiểm tra schema. So sánh toàn bộ giá trị đã giải mã với hai điểm trên, kể cả thứ tự phần tử, khoảng trắng trong văn bản và lệnh sửa trùng.
4. Áp dụng [apply_lines](ablation/work_h12.py) lên bản nháp gốc. Ghi lại `answer` hoặc mã từ chối `rejected`. Bản sửa có thể đúng kiểu, đúng nguồn và đúng vị trí mà vẫn thiếu nội dung.

## Phát lại và đối chứng

Từ thư mục `ai`, chạy `.venv/bin/python -m pytest -q tests/test_work_h16.py`. Bài kiểm tra dùng lại chuỗi đối số của từng lượt trong phản hồi HTTP giả lập và chạy qua SDK đã cài. Không cần khóa thật hoặc gọi model. Ba ca đối chứng bổ sung dùng cùng một câu hoàn chỉnh với ba cách biểu diễn dấu ngoặc kép trong JSON. Cả `\"` và `\u0022` đều cho ra đúng `Việc In tem "Kệ A" đang thực hiện.` Dấu ngoặc kép không escape làm gateway từ chối JSON sai cú pháp.

Giữ nguyên gateway và mặc định ứng dụng. Sửa cú pháp JSON ở client không khôi phục được nội dung đã mất trong một chuỗi hợp lệ. Thử nghiệm kế tiếp nên so sánh hợp đồng hiện tại với việc để model tham chiếu tên bằng mã công việc đã xác minh và để runtime điền lại tên gốc, kể cả tên chứa ký tự đặc biệt.
