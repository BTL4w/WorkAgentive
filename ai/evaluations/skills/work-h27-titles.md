# H27 — Giữ tên việc đã hoàn thành khi thu gọn

## Tình huống

> Dự án Sao Mai Checkout có bao nhiêu việc đã xong? Chốt quy tắc ghi nhận giao dịch hoàn thành thực tế ngày nào?

[H26](work-h26-completion.md) giữ được số việc đã xong. Tuy nhiên, số đếm không đủ để xác nhận một việc cụ thể thuộc nhóm này. Trong [hai ca giả lập](ablation/work_h27.py), cả ba việc đã xong đều nằm ở trang cuối. Mỗi trang có tối đa 20 việc. Công cụ trả về hạn chót 08/12/2026 của việc được hỏi và không cung cấp ngày hoàn tất thực tế.

Bộ thử mô phỏng cách backend tạo dấu vân tay từ các trường của từng việc, mỗi bản ghi có thời điểm quan sát riêng. Ca 60 việc có mô tả dài 300 ký tự mỗi dòng. Chạy Work 1.7 với yêu cầu có cấu trúc của H26, đóng gói kết quả rồi yêu cầu Orchestrator v21 thu gọn xuống 12 dòng. Đo số byte UTF-8 của gói chuyển giao và đếm các dòng có đủ tên, mã việc và trạng thái `DONE`.

| Số việc | Phiên bản | Byte chuyển giao | Tên việc đã xong trong gói | Tên việc đã xong còn hiện |
|---:|---|---:|---:|---:|
| 24 | H26, `00871e9` | 19.014 | 3/3 | 0/3 |
| 24 | H27 | 19.014 | 3/3 | 3/3 |
| 60 | H26, `00871e9` | 30.651 | 0/3 | 0/3 |
| 60 | H27 | 30.806 | 3/3 | 3/3 |

Số đếm toàn dự án vẫn là 3/24 và 3/60 ở cả hai phiên bản. Mỗi gói dùng cùng giới hạn 32.768 byte.

## Hai thay đổi

- Khi cần thu gọn gói chuyển giao cho câu hỏi về số việc đã xong, [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) thử giữ tên các việc `DONE` cùng trạng thái của mọi việc trước khi chỉ giữ các trường phục vụ số đếm. Các tham chiếu, phiên bản và dấu vân tay vẫn gắn với bản ghi đã đọc.
- Khi đã xác minh danh sách đầy đủ, [Orchestrator](../../src/work_management_ai/agents/orchestrator/work_projection.py) giữ các tham chiếu bắt buộc trước, sau đó ưu tiên việc đã xong cho yêu cầu `completion_lookup`. Câu hỏi phân công vẫn ưu tiên việc chưa giao. Không dò tên trong câu hỏi hay chọn việc bằng từ khóa.

Nếu tên quá dài hoặc số việc đã xong vượt số dòng còn trống, có thể thiếu tên việc cụ thể. Số đếm tổng hợp không chứng minh trạng thái của một việc bị lược. Kiểm thử dùng thêm 60 việc đều đã xong với tên dài để kiểm tra khả năng giữ số đếm và giới hạn dung lượng.

## Gemini Helium Low

Đánh giá độc lập bằng Antigravity CLI với ngày tham chiếu cố định 29/12/2026, cùng câu hỏi, cùng mã lời gọi và ba lần chạy cho mỗi bản nháp ở mỗi kích thước. Chỉ lấy quyết định có cấu trúc cuối cùng, áp dụng bản sửa bằng mã ứng dụng và đọc lại câu trả lời. [Đối chứng](work-h27-control.jsonl) có 12 lượt. [Sau sửa](work-h27-reviews.jsonl) có thêm 6 lượt cố tình dùng hạn chót làm ngày hoàn thành.

| Tiêu chí trên hai dự án | H26 | H27 |
|---|---:|---:|
| Giữ nguyên bản nháp đúng | 3/6 | 6/6 |
| Sửa “vẫn đang làm” thành đã xong và nêu chưa kiểm tra ngày | 0/6 | 6/6 |
| Sửa nhầm hạn chót, giữ trạng thái đã xong và nêu chưa kiểm tra ngày | Chưa đo | 6/6 |

Ở H26, cả ba lần với 24 việc đều xóa thông tin đúng về trạng thái của việc được hỏi. Với 60 việc, Reviewer giữ nguyên bản đúng trong cả ba lượt dù thiếu tên để kiểm chứng. Khi bản nháp ghi sai trạng thái, cả sáu bản sửa đối chứng đều bỏ nhận định sai nhưng thiếu xác nhận rằng việc này đã xong.

Ở H27, cả 18 câu trả lời giữ đúng số đếm, xác nhận đúng việc và phân biệt ngày chưa kiểm tra. Kết quả này chỉ đo Reviewer với bản nháp dựng sẵn và mức thu gọn cố định. Chưa đo trên backend triển khai hay một lượt trò chuyện tự động từ đầu đến cuối. Không đổi model của ứng dụng.

## Tái hiện

Từ thư mục `ai`, [kiểm thử ngoại tuyến](../../tests/test_work_h27.py) dựng lại gói và lịch sử H27, kiểm tra mã băm lệnh CLI, quyết định và câu trả lời. Với H26, kiểm tra lại schema và liên kết bản sửa với mã lời gọi và bản nháp gốc. Dữ liệu đối chứng được ghi trước khi sửa, nên kiểm thử không tái tạo đầu vào CLI cũ.

```bash
.venv/bin/python -m pytest -q tests/test_work_h25.py tests/test_work_h26.py tests/test_work_h27.py
```

Để chạy mới một lượt bằng hạn mức Antigravity với bản nháp ghi sai trạng thái trên 60 việc, dùng lệnh sau.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h27 --live large-status
```
