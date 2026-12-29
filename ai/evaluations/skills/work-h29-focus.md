# H29 · Giữ trạng thái của nhiều việc được hỏi đích danh

> Sao Mai Checkout có bao nhiêu việc đã hoàn thành? Dựng màn hình quét mã QR và Chốt quy tắc ghi nhận giao dịch đã xong chưa?

[H28](work-h28-focus.md) giữ được một tên. Trong ca đối chứng, chỉ việc thứ hai có mặt trong 12 dòng hiển thị. H29 giữ cả hai tên, trạng thái DONE, phiên bản và tham chiếu đã xác minh. Số đếm vẫn là 20/24. Gói kết quả tăng từ 19.055 lên 19.098 byte. Work đọc hai trang và không cần gọi model.

## Hợp đồng và giới hạn

- Model truyền một tên qua `completion_task_title` hoặc danh sách 1–12 tên đầy đủ qua `completion_task_titles`. Mỗi tên dài tối đa 200 ký tự. Không nhận đồng thời hai trường có giá trị. Chỉ chuyển tên cho Work khi đủ điều kiện `completion_lookup`. Đây là tùy chọn hiển thị và không mở thêm quyền.
- Work kiểm tra lại quyền và độ đầy đủ của các trang trước khi đối chiếu từng tên theo quy tắc H28. `completion_matches` tương ứng theo thứ tự danh sách. Tên lặp dùng chung tham chiếu. `AMBIGUOUS` yêu cầu làm rõ, `NOT_FOUND` không có tên khớp chính xác và `UNVERIFIED` chưa đủ bằng chứng. Thu hồi quyền làm dừng lượt đọc.
- Khi vượt 32 KiB, Work giữ trạng thái cả dự án trước, rồi giữ các tên theo thứ tự đã yêu cầu trong phạm vi còn lại. Khi thu gọn lịch sử, các tham chiếu bắt buộc vẫn được ưu tiên. Mục mất bằng chứng chuyển sang `UNVERIFIED`. Nếu cả chỉ mục không vừa, bản duyệt phải nêu thiếu dữ liệu. Không dùng hạn chót làm ngày hoàn tất.
- Để giữ giới hạn đầu vào, bỏ nhãn `title` do Pydantic tự sinh trên các trường của WorkAnswerRequest. Giữ mô tả ý nghĩa, kiểu và ràng buộc. [Schema và quy tắc H28](work-h28-scope.json) dùng riêng khi phát lại các quyết định cũ.

## Đánh giá độc lập

[15 quyết định đã lưu](work-h29-reviews.jsonl) dùng Antigravity CLI với Gemini Helium Low trên dữ liệu giả lập. Mỗi ca chạy ba lần. Chỉ lấy kết quả có cấu trúc cuối cùng, xác thực tại máy rồi áp dụng bản sửa bằng mã ứng dụng.

| Ca | Kết quả |
|---|---|
| Chọn phạm vi | 3/3 lấy đúng hai tên theo thứ tự |
| Đối chứng một tên | 3/3 chưa xác minh được việc đầu |
| Hai tên | 3/3 sửa đúng cả hai trạng thái và giữ số đếm |
| Trùng tên thứ hai | 3/3 hỏi lại và xác nhận đúng việc đầu |
| Không khớp tên thứ hai | 3/3 nêu không khớp và xác nhận đúng việc đầu |

Các ca model tách riêng chọn phạm vi và duyệt bản nháp. [Bộ kiểm thử](../../tests/test_work_h29.py) phát lại cả luồng với quyết định dựng sẵn, kiểm tra giới hạn byte, giới hạn dòng, quyền bị thu hồi, tên lặp và trang chưa đọc. Không suy ra chất lượng vận hành từ bộ dữ liệu này.

Từ thư mục `ai`, chạy `.venv/bin/python -m pytest -q tests/test_work_h29.py` để phát lại ngoại tuyến. Để đo mới một ca bằng hạn mức CLI, chạy `.venv/bin/python -m evaluations.skills.ablation.work_h29 --live scope`. Các ca khác là `control`, `last`, `duplicate`, `missing`.
