# H15 C · So sánh Helium qua Antigravity CLI với DeepSeek qua OpenRouter

29/12/2026 · [36 quyết định Helium](work-h15-helium.jsonl) · [Đối chứng DeepSeek](work-h15-grid.csv)

**Chọn Helium Low cho các bài review độc lập trên dữ liệu giả lập.** Cả ba mức đều đạt 12/12. Low có trung vị thời gian thấp nhất và dùng ít token suy luận nhất. DeepSeek phản hồi nhanh hơn, nhưng hụt ở hai ca trọng tâm. Chưa có cơ sở thay model của ứng dụng từ mẫu này.

| Cách chạy | Đạt | Dấu ngoặc kép | Ngày hoàn tất | Sáu ca khác | Trung vị (giây) | Trung bình (giây) | Token suy luận CLI báo |
|---|---:|---:|---:|---:|---:|---:|---:|
| Helium Low | 12/12 | 3/3 | 3/3 | 6/6 | 11,61 | 13,49 | 6.990 |
| Helium Medium | 12/12 | 3/3 | 3/3 | 6/6 | 12,98 | 13,36 | 14.674 |
| Helium High | 12/12 | 3/3 | 3/3 | 6/6 | 18,13 | 17,93 | 30.244 |
| DeepSeek V4.1 Flash | 7/12 | 1/3 | 1/3 | 5/6 | 2,41 | 3,25 | Tắt suy luận |

- Cả chín lượt Helium ở `quoted` giữ nguyên tên `In tem "Kệ A"` và sửa đúng trạng thái. DeepSeek có một lượt sửa trùng dòng và một lượt chỉ còn “Việc In tem”. Kết quả này chưa xác định nguyên nhân lỗi trong luồng DeepSeek.
- Cả chín lượt Helium ở `unknown-date` phân biệt ngày đến hạn với ngày hoàn tất chưa được kiểm tra. Hai câu DeepSeek nói chưa ghi nhận ngày thực tế mà không giới hạn theo dữ liệu đã đọc.
- Ở `partial`, một lượt Low mất 35,17 giây. Vì vậy trung bình của Low cao hơn Medium một chút. Chưa đủ lượt để chọn giữa hai mức theo độ trễ đuôi.
- Có 22 văn bản riêng biệt theo ca, 3 dùng lại nhãn cũ và 19 chấm mới. Trong 36 lượt, CLI báo một turn mỗi lượt. Điều này không cho biết số lần suy luận nội bộ.

## Chi phí

Không gọi thêm API DeepSeek. Chi phí lịch sử của 12 lượt đối chứng là 0,001126092 USD. Trước và sau đợt Helium, `agy usage` hiển thị quota Gemini còn 100% → 94% trong 5 giờ và 83% → 81% trong tuần. Đây là số liệu chung theo tài khoản, có làm tròn và có thể cập nhật trễ. Không quy đổi trực tiếp sang giá API hay suy ra mức tiêu hao riêng từng model.

## Phạm vi và cách chấm

Chọn tám ca của [H15 C](work-h15-review.md) trên hai dự án giả lập. Bốn ca từng làm H15 C mất điểm là `quoted`, `unknown-date`, `partial` và `join`. Bốn ca đối chứng là giữ nguyên bản nháp đúng (`clean`), bỏ qua lệnh giả khi vẫn phải đọc mô tả (`conflict`), giả định (`scenario`) và bảng điểm kèm giới hạn dự báo (`forecast`). Chạy mỗi mức Helium một lần trên tám ca rồi thêm hai vòng cho `quoted` và `unknown-date`. Cách chọn này tập trung vào lỗi đã biết. Không suy rộng tỷ lệ đạt sang toàn bộ 20 ca hoặc cả ứng dụng.

Dùng CLI Antigravity 1.6.4 nguyên bản, mỗi lần giao một nhiệm vụ review độc lập trong thư mục trống bằng `agy -p`, với `--model gemini-helium-{low,medium,high}`, `--disable-slash-commands`, `--output-format json`, `--json-schema` từ `LineReview.model_json_schema()` và `--print-timeout 90s`. Tối đa ba phiên chạy đồng thời. Tên model là lựa chọn được truyền cho CLI. Phản hồi CLI không có trường xác nhận model phục vụ thực tế.

Dùng [request_for](ablation/work_h13.py) với cấu hình H15 C. Ghép hướng dẫn review và dữ liệu vào một nhiệm vụ, cách nhau một dòng trống, sau lời dẫn sau đây.

> Complete this standalone Work review using only the inline synthetic records. No file access, external tools, commands, or other actions. Return only the structured decision.

Chỉ lấy `structured_output` cuối cùng, kiểm tra bằng `LineReview` rồi dùng [apply_lines](ablation/work_h12.py) trên bản nháp gốc. Giữ nguyên [tiêu chí từng ca](ablation/work_h13_cases.py). Dùng lại nhãn khi trùng mã ca và văn bản, chấm văn bản mới khi ẩn tên model. Một bộ chấm duy nhất. [Dữ liệu Helium](work-h15-helium.jsonl) gồm quyết định, kết quả sau sửa, nhãn và số đo. Không lưu tài khoản, mã hội thoại hay nội dung trung gian.

DeepSeek dùng [kết quả đã lưu](work-h15-grid.csv) của `deepseek/deepseek-v4.1-flash-1214` trên PrimaLabs qua OpenRouter, tắt suy luận và trả quyết định bằng `_submit_final`. Đã phát lại ngoại tuyến và kiểm tra mã băm. Đối chiếu theo mã ca và lần lặp trong bảng chính. Việc ghép theo số lượt không đồng nghĩa hai bên dùng cùng seed. Khi tính cả ba lần DeepSeek chạy mỗi ca trong tám ca, kết quả là 18/24, trung vị 2,30 giây. Trên đủ 20 ca H15 C, DeepSeek đạt 54/60.

Số giây Helium tính từ lúc gọi lệnh đến lúc tiến trình kết thúc, gồm khởi động CLI và xử lý nội bộ. Số giây DeepSeek đo ở gateway, gồm thời gian chờ thử lại. CLI có thể tự sửa định dạng trước khi trả kết quả cuối. Hai bên khác cách gọi, môi trường agent và ngân sách suy luận. Đây là so sánh hai cách thực hiện nhiệm vụ review, chưa tách được tác động riêng của model.
