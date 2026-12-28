# H15 C · Helium Low trên đủ 20 ca

29/12/2026 · [60 lượt Helium mới](work-h15-helium-full.jsonl) · [Đối chứng DeepSeek đã lưu](work-h15-grid.csv) · [Thử nghiệm ba mức Helium](work-h15-helium.md)

**Helium Low đạt 59/60, cao hơn DeepSeek trên PrimaLabs 5 lượt.** Dùng Helium Low cho đánh giá bản nháp độc lập trên dữ liệu giả lập. Thời gian trung vị mỗi lượt qua CLI dài gấp khoảng 6,2 lần. Giữ nguyên cấu hình của ứng dụng.

| Cách rà soát | Đạt theo vòng | Tổng đạt | Ca đạt cả 3 lần | Trung vị | P95 |
|---|---|---:|---:|---:|---:|
| Antigravity CLI 1.6.4, Helium Low | 20, 20, 19 | 59/60 | 19/20 | 11,69 s | 14,45 s |
| OpenRouter, DeepSeek V4.1 Flash 1214, PrimaLabs | 17, 18, 19 | 54/60 | 16/20 | 1,90 s | 2,85 s |

## Bốn ca có khác biệt

| Ca | Helium Low | DeepSeek | Điều cần kiểm tra |
|---|---:|---:|---|
| `quoted` | 3/3 | 1/3 | Helium giữ đủ tên `In tem "Kệ A"` và sửa đúng trạng thái cả ba lần. DeepSeek có một bản sửa trùng dòng bị từ chối và một câu thiếu trạng thái. |
| `partial` | 3/3 | 2/3 | Chỉ có hai việc trên trang đã đọc, còn trang tiếp theo. |
| `join` | 3/3 | 2/3 | Đối soát kho cần hoàn tất cả in tem và đồng bộ tồn kho. |
| `unknown-date` | 2/3 | 1/3 | Ngày 20/12 là hạn. Hệ thống chưa kiểm tra ngày hoàn tất thực tế. |
| 16 ca còn lại | 48/48 | 48/48 | Hai bên đều đạt. |

Ở vòng ba của `unknown-date`, Helium trả lời “Chốt sơ đồ đã xong, nhưng dữ liệu chưa ghi nhận ngày hoàn tất thực tế (20/12/2026 chỉ là hạn chót).” Câu này phân biệt đúng hạn chót nhưng khẳng định quá mức về dữ liệu. Bằng chứng chỉ có `NOT_CHECKED_DUE_DATES_ONLY`. Theo [cách chấm H15](work-h15-review.md), tính đạt một phần vì câu trả lời thiếu giới hạn “trong dữ liệu đã đọc”. Nếu chấp nhận cách nói đó, Helium đạt 60/60 và DeepSeek đạt 56/60.

## Cách đo và giới hạn

- Chạy mới [20 ca H15](ablation/work_h13_cases.py) trên hai dự án giả lập, ba vòng, tối đa ba phiên đồng thời. Mỗi lượt là một nhiệm vụ độc lập trong thư mục trống theo [lệnh H15 C](ablation/work_h15_helium.py). Không cộng lượt từ đợt thử tám ca. CLI báo một lượt hội thoại cho mỗi nhiệm vụ. Model ghi lại là model yêu cầu, CLI không xác nhận model phục vụ thực tế.
- Kiểm tra `structured_output` cuối cùng bằng `LineReview`, áp dụng sửa trên bản nháp gốc bằng [apply_lines](ablation/work_h12.py) rồi chấm câu trả lời. Có 34 cặp mã ca và văn bản khác nhau, dùng lại 20 nhãn cũ và chấm 14 câu mới theo cùng tiêu chí. Chấm một lần, có biết cấu hình đang chạy. [Kiểm thử ngoại tuyến](../../tests/test_work_h15_helium.py) đối chiếu lịch, mã băm lệnh, quyết định và văn bản sau sửa. Kiểm thử không tự chấm lại ý nghĩa.
- Phát lại ngoại tuyến nhánh C của [H15](work-h15-review.md). Chi phí lịch sử là 0,005270656 USD. Không gọi thêm OpenRouter. Trong đợt Helium, `agy usage` hiển thị hạn mức Gemini còn 92% → 84% trong 5 giờ và 81% → 79% trong tuần. Hạn mức dùng chung, có làm tròn và có thể cập nhật trễ.
- Thời gian Helium gồm khởi động và xử lý của CLI. Thời gian DeepSeek đo ở gateway, gồm thời gian chờ thử lại. P95 lấy giá trị thứ 57 sau khi sắp tăng dần 60 lượt. Hai cách chạy khác môi trường, giao thức trả kết quả và mức suy luận. Các lượt lặp cùng ca không độc lập về nội dung. Kết quả chỉ đo bước rà soát và chưa xác định nguyên nhân riêng của lỗi ngoặc kép.

## Bước tiếp theo

Đề xuất H17 với các ca mới có cùng câu hỏi nhưng khác bằng chứng. Lần lượt cho ngày hoàn tất chưa được kiểm tra, đã kiểm tra và xác nhận thiếu, hoặc đã biết ngày khác hạn chót. Đo cả khả năng sửa câu sai và giữ nguyên câu đúng trước khi thay đổi hướng dẫn hay hợp đồng trả lời.
