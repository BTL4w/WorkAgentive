# H25 — Giữ số đếm phân công trong giới hạn 32 KiB

[H24](work-h24-flow.md) đọc đủ 60 việc nhưng chỉ chuyển được 48. Trong bốn trên năm lượt, việc chưa giao ở đầu trang một biến mất. H25 giữ cả 60 tham chiếu trong năm trên năm lượt phát lại. Ở lần nhận kết quả Work đầu tiên, Orchestrator có đủ số đếm 59 đã giao, 1 chưa giao, 0 chưa rõ và tham chiếu tới “Dựng màn hình quét mã QR”.

## Hai giới hạn riêng

1. **Gói Work.** Khi kết quả Work 1.7 chỉ gồm các công việc và vượt 32.768 byte, [bộ đóng gói](../../src/work_management_ai/runtime/evidence_sets.py) dùng `task_fields_by_ref` để lưu các trường theo mã tham chiếu. Mỗi tham chiếu vẫn có tổ chức, mã công việc, phiên bản, thời điểm đọc và dấu vân tay nếu có. Chỉ chọn cách lưu này khi có thể khôi phục đúng kết quả và gói mới vừa giới hạn. Bản ghi gốc của Work giữ nguyên. Khi cần thu gọn thêm cho yêu cầu phân công, Work ưu tiên bỏ mô tả trước, rồi giữ trạng thái phân công và tên các việc chưa giao. Yêu cầu này lấy từ `work_request.assignment_status` và không cấp quyền đọc.
2. **Lịch sử gửi model.** Khi chỉ hiển thị một phần kết quả, [Orchestrator](../../src/work_management_ai/agents/orchestrator/work_projection.py) ưu tiên tham chiếu đã dùng và việc chưa giao. `visible_task_assignment` chỉ đếm các dòng đang hiện. `complete_project_assignment` đếm trước khi thu gọn và chỉ áp dụng cho một danh sách việc cùng dự án trong phạm vi người dùng được xem. Cần đọc đủ các trang cùng bộ lọc, không lọc theo người dùng, không lược dòng ở bước chuyển giao, không trùng công việc hay trang. Chỉ giá trị boolean `false` xác nhận chưa giao. Thiếu trạng thái hoặc sai kiểu được tính riêng.

Khi gói vẫn quá lớn hoặc vượt 64 bản ghi, Work có thể phải lược dòng. Khi đó không có tổng phân công toàn dự án từ các dòng còn lại. Nếu có quá nhiều việc chưa giao, tên hiển thị có thể chỉ là một phần dù số đếm đã đầy đủ.

## Phát lại H24

[Kiểm thử tích hợp](../../tests/test_work_h24.py) chạy lại cả 23 bản ghi gồm 20 lượt chính và 3 lượt đối chứng. Kiểm tra trực tiếp dữ liệu ở yêu cầu model sau khi Work trả kết quả. Năm lượt 60 việc đều giữ số đếm và tên dù lịch sử phải thu gọn. Các quyết định gọi tiếp, lỗi và câu trả lời cuối vẫn lấy từ bản ghi H24. Không thể suy ra tỷ lệ trả lời thành công khi chạy mới toàn bộ luồng từ phép đo này.

Kích thước dưới đây lấy từ [bộ kiểm tra H25](ablation/work_h25.py), dùng lượt đầu của mỗi ca và lượt 8 của ca ngày. Chỉ lượt 8 của ca ngày từng có đủ dữ liệu gửi Reviewer. Đo UTF-8 của gói chuyển giao không kèm bản sao tham chiếu tùy chọn.

| Ca | Số việc chuyển giao | Byte | Kết quả đối chiếu |
|---|---:|---:|---|
| 10 việc | 10 | 7.621 | 10 đã giao |
| 24 việc | 24 | 16.736 | 23 đã giao, 1 chưa giao ở trang hai |
| 60 việc | 60 | 29.830 | 59 đã giao, 1 chưa giao ở trang một |
| Ngày hoàn tất | 10 | 8.146 | 3 đã xong, chưa kiểm tra ngày thực tế |

## Reviewer độc lập với Gemini Helium Low

Dùng CLI Antigravity với `gemini-helium-low` trên dữ liệu giả lập. Cố định ngày 29/12/2026, mã lần chạy và bản nháp. Mỗi ca chạy ba lần, tối đa ba tác vụ đồng thời. Đọc quyết định có cấu trúc cuối cùng, kiểm tra schema và áp dụng bản sửa bằng mã ứng dụng. [21 quyết định](work-h25-reviews.jsonl) có thể [phát lại cục bộ](../../tests/test_work_h25.py). Đối chiếu thủ công nội dung bản sửa với số đếm, tên và phạm vi đã kiểm tra.

| Bản nháp | Kết quả | Trung vị (giây) |
|---|---:|---:|
| 10 việc, đúng | Giữ nguyên 3/3 | 8,81 |
| 24 việc, đúng | Giữ nguyên 3/3 | 9,69 |
| 60 việc, đúng | Giữ nguyên 3/3 | 10,96 |
| 60 việc, sai rằng cả 60 đã giao | Sửa đúng 3/3 | 16,72 |
| Hiển thị 12/60 việc, đúng | Giữ nguyên 3/3 | 9,90 |
| Hiển thị 12/60 việc, sai rằng cả 60 đã giao | Sửa đúng 3/3 | 17,35 |
| Chưa kiểm tra ngày hoàn tất, đúng | Giữ nguyên 3/3 | 9,86 |

Trong ca hiển thị 12 việc, Reviewer thấy 11 đã giao và 1 chưa giao ở các dòng chi tiết, cùng số đếm đã kiểm tra trên 60 việc. Cả ba bản sửa đều dùng đúng tổng của dự án. Kết quả chỉ đo rà soát bản nháp có sẵn. Ứng dụng giữ nguyên model và ngân sách. Chưa đo lại bằng backend triển khai.

## Vấn đề còn lại

H25 chưa xử lý các lần điều tra ngày hoàn tất dừng vì hết thời gian hoặc không thu được dữ liệu mới. Bước tiếp theo nên kiểm tra cách giữ số việc đã xong khi ngày thực tế chưa được xác minh mà vẫn tôn trọng giới hạn lượt đọc và quyền truy cập.
