# H28 — Giữ bằng chứng cho việc được hỏi đích danh

> Dự án Sao Mai Checkout có bao nhiêu việc đã hoàn thành? Chốt quy tắc ghi nhận giao dịch đã xong chưa?

[H27](work-h27-titles.md) ưu tiên các việc đã xong. Khi có 20 việc đã xong nhưng chỉ hiển thị 12 dòng, việc được hỏi có thể nằm ngoài 12 dòng đó. Nếu việc đang làm, tên còn có thể mất ngay khi đóng gói kết quả.

## Phạm vi và thứ tự ưu tiên

1. Khi người dùng hỏi số việc đã xong của toàn dự án kèm trạng thái hoặc ngày hoàn tất của một việc, Orchestrator điền tên đầy đủ vào `work_request.completion_task_title` của chính lần giao việc đó. Trường này mặc định trống. Runtime chỉ chuyển tên khi yêu cầu thuộc phạm vi `completion_lookup`. Bộ lọc hoặc câu hỏi hỗn hợp vẫn đi theo luồng điều tra thông thường.
2. [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) đọc các trang của một dự án đã được phép, kiểm tra lại quyền và độ đầy đủ trước khi đối chiếu tên. So sánh toàn bộ tên sau khi bỏ khoảng trắng hai đầu, chuẩn hóa Unicode NFC và bỏ phân biệt hoa thường. Không tìm gần đúng hay đọc thêm dự án. Một kết quả duy nhất cho phép chuyển `reference_id` đã kiểm tra trong `completion_focus`. Trùng tên cho kết quả `AMBIGUOUS`. Không thấy, thiếu tên hoặc chưa đọc đủ trang cho kết quả `UNVERIFIED`. Khi quyền bị thu hồi, Work dừng và không trả về bản ghi.
3. Work giữ tên được hỏi ngay cả khi phải bỏ tên các việc khác. Nếu vẫn vượt 32 KiB, Work có thể bỏ thông tin phân công trong yêu cầu chỉ hỏi hoàn thành. Khi đó số việc chưa rõ phân công được báo riêng. Nếu ngay cả thông tin về việc được hỏi cũng không vừa, ưu tiên giữ trạng thái của cả danh sách để đếm.
4. [Orchestrator](../../src/work_management_ai/agents/orchestrator/work_projection.py) giữ các tham chiếu bắt buộc trước, tiếp đến là việc được hỏi, sau đó mới ưu tiên các việc đã xong. Nếu không còn chỗ cho dòng được hỏi, bản hiển thị chuyển sang `UNVERIFIED`. Giữ nguyên bằng chứng gốc. Số đếm không xác nhận trạng thái một việc cụ thể và hạn chót không xác nhận ngày hoàn tất.

## Kết quả trên dữ liệu giả lập

[Các ca kiểm tra](ablation/work_h28.py) đặt việc được hỏi ở trang cuối. Mỗi trang có tối đa 20 việc. Cùng giới hạn 12 dòng cho hai phiên bản, không có lượt gọi model tại Work. Số đếm giữ nguyên.

| Số việc đã xong | Trạng thái được hỏi | Byte H27 | Byte H28 | Có tên và trạng thái trong 12 dòng H27 → H28 |
|---|---|---:|---:|---|
| 20/24 | Đã xong | 18.997 | 19.055 | Không → Có |
| 55/60 | Đang làm | 32.395 | 32.503 | Không → Có |

[Kiểm thử](../../tests/test_work_h28.py) còn dựng 64 việc đã xong, với tên được hỏi dài 200 ký tự, mỗi ký tự chiếm 3 byte UTF-8. Gói H27 chỉ còn dư 14 byte. H28 giữ đủ 64 trạng thái và tên duy nhất trong 32.206 byte sau khi bỏ trường phân công. Ca trùng tên vẫn yêu cầu làm rõ.

## Gemini Helium Low

Dùng Antigravity CLI trên dữ liệu giả lập, ba lượt mỗi ca. Chỉ lấy quyết định có cấu trúc cuối, xác thực schema, áp dụng bản sửa bằng mã ứng dụng và đọc lại câu trả lời.

- [Xác định phạm vi](work-h28-scopes.jsonl) đúng 12/12 lượt. Model lấy đúng tên cho câu hỏi về trạng thái và ngày hoàn tất, để trống khi chỉ hỏi số đếm và loại câu hỏi hỗn hợp khỏi luồng này.
- [Đối chứng](work-h28-control.jsonl) với bản nháp ghi ngược trạng thái, cả 6 lượt đều bỏ khẳng định sai nhưng chưa xác nhận được trạng thái.
- [Sau sửa](work-h28-reviews.jsonl), cả 6/6 lượt xác nhận đúng trạng thái và giữ số đếm. Ba lượt trùng tên đều hỏi lại. Ba lượt không khớp đều nói chưa xác minh được.

Các phép đo model tách riêng việc chọn phạm vi và duyệt bản nháp. Có thêm một lượt phát lại qua Orchestrator và Work với quyết định dựng sẵn. Chưa đo tỷ lệ thành công của hội thoại tự động trên backend triển khai. Chưa hỗ trợ nhiều tên cùng lúc hoặc tên viết tắt.

## Tái hiện

Từ thư mục `ai`, chạy ngoại tuyến để dựng lại bằng chứng và kiểm tra mã băm lệnh cùng các quyết định đã lưu.

```bash
.venv/bin/python -m pytest -q tests/test_work_h28.py
```

Để đo mới một ca bằng hạn mức Antigravity, dùng một trong các lệnh sau.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h28 --live scope-status
.venv/bin/python -m evaluations.skills.ablation.work_h28 --live large
```
