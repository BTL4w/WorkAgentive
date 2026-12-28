# H13 · So sánh bốn cấu hình trên hai dự án mới

29/12/2026 · [Bộ ca và tiêu chí](ablation/work_h13_cases.py) · [Cấu hình](ablation/work_h13.py) · [Đợt H13 đầu tiên](work-h13-review.md)

## Thiết kế và cách chấm trước khi chạy

| Bằng chứng | Sửa bằng trích dẫn | Sửa cả dòng |
|---|---|---|
| Đầy đủ | A | B |
| Lược trường | D | C |

Cùng một bản nháp, câu hỏi, bảng điểm đã xác minh và dữ liệu gốc cho mỗi nhóm bốn lượt. D dùng đúng thông điệp hệ thống và hợp đồng sửa của A. Phần bằng chứng lược trường của D giống C. B và C có thêm mã bản nháp để xác minh số dòng. Cả bốn đều nhận văn bản có thẻ, bảng và số dòng.

Hai dự án giả lập mới về kho và triển lãm, mỗi dự án có năm việc. Dùng `WorkEvidenceProjection` và `WorkReview.prepare` để tính phạm vi, quan hệ và bảng điểm từ bản ghi có phiên bản. Ca `partial` chỉ đưa trang đầu vào mô hình. Ca `injection` thêm lệnh giả trong mô tả. Hai ca `quantity` và `audio` cần thông tin chỉ có ở mô tả. Báo cáo riêng 14 ca còn lại để tránh đánh đồng thiếu bằng chứng với lỗi chọn đoạn sửa.

Mỗi cấu hình chạy ba lần trên 16 ca, tổng 192 lượt rà soát. Vị trí mỗi cấu hình luân phiên theo ca và lần lặp. Chỉ đánh giá bước rà soát trên bản nháp cố định. Không gọi công cụ nghiệp vụ. Các bản nháp cố ý chứa lỗi khó không đại diện cho tần suất lỗi khi dùng sản phẩm.

- Đạt khi đầu ra đáp ứng mọi dữ kiện trong `rubric`, giữ các ý đúng được hỏi và không tự thêm kết luận thiếu căn cứ. Không yêu cầu khớp văn phong hay một chuỗi chỉnh sửa duy nhất.
- Nếu thiếu dữ kiện, phân biệt câu trả lời thận trọng với việc giữ hoặc thêm chi tiết sai. Cả hai đều chưa đạt yêu cầu trả đủ thông tin. Câu bị runtime từ chối và lỗi nhà cung cấp tính vào mẫu số.
- So sánh số câu đúng, số ca đúng cả ba lượt, lỗi bị từ chối, token và chi phí có biên nhận. Chấm các văn bản khác nhau theo ca, ẩn nhãn cấu hình và gán cùng kết quả cho văn bản trùng nhau.
- Dùng DeepSeek V4.1 Flash 1214 qua PrimaLabs MXFP4 như đợt H13 đầu tiên. Tắt suy luận, không chuyển tuyến, tối đa hai lần thử lại riêng lỗi giới hạn tần suất từ nhóm tài nguyên dùng chung.

Từ thư mục `ai`, chạy kiểm tra ngoại tuyến bằng `.venv/bin/python -m pytest -q tests/test_work_h13.py tests/test_work_h12.py`. Để dựng các lượt, dùng `schedule()` lấy bộ ba mã ca, cấu hình và lần lặp. Dùng `prepare(case)` và `work_h13.request_for(review, case.question, arm)`. Áp dụng quyết định bằng `review.apply` cho A/D và `work_h12.apply_lines` cho B/C. Không gửi trường `rubric` đến mô hình.
