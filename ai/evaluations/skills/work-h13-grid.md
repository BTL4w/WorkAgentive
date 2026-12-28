# H13 · So sánh bốn cấu hình trên hai dự án mới

29/12/2026 · [Bộ ca và tiêu chí](ablation/work_h13_cases.py) · [Cấu hình](ablation/work_h13.py) · [Đợt H13 đầu tiên](work-h13-review.md)

## Kết quả ngày 29/12/2026

**B đạt 45/48 lượt (93,75%)**, cao nhất trên bộ này. B dùng bảng đầy đủ và sửa theo số dòng. Cả A và B đều trả lời đúng cả ba lần trên 13/16 ca. B đáng thử tiếp ở cấp hội thoại, nhất là khi bản nháp có nhiều dòng giống nhau. Chưa thay đổi cấu hình mặc định.

| H13 | Đạt /48 | Tỷ lệ | Đạt trên 14 ca chung /42 | Cần mô tả /6 | Ca đạt 3/3 | Có câu nhưng sai hoặc thiếu | Bị từ chối |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 41 | 85,42% | 35 | 6 | 13 | 3 | 4 |
| B | 45 | 93,75% | 39 | 6 | 13 | 3 | 0 |
| C | 36 | 75,00% | 36 | 0 | 11 | 5 | 7 |
| D | 30 | 62,50% | 30 | 0 | 9 | 10 | 8 |

Bộ ca, tiêu chí và bốn cấu hình đã được commit tại `aab2947` trước khi gọi model. Tổng cộng 152 lượt đạt, 21 lượt có câu trả lời nhưng chưa đạt và 19 lượt bị từ chối khi áp dụng chỉnh sửa. Có 69 văn bản riêng biệt theo ca. Mỗi ca chỉ lặp ba lần trên cùng dữ liệu, nên không thể suy rộng tỷ lệ này sang các dự án khác.

### Khác biệt giữa các cấu hình

- **Sửa theo số dòng.** So trên cùng ca và lần lặp, B đúng khi A sai ở 6 cặp, chiều ngược lại có 2 cặp. C đúng khi D sai ở 7 cặp, chiều ngược lại có 1 cặp. Riêng `repeat`, A và D đều trích “Đã hoàn thành.” xuất hiện hai lần nên hệ thống từ chối cả 6 lượt. B và C sửa đúng dòng Thu âm cả 6 lượt.
- **Lược trường.** C giảm 32,87% token vào so với B. Trên 14 ca không cần mô tả, B đạt thêm 3 lượt so với C (5 cặp chỉ B đúng, 2 cặp chỉ C đúng). A đạt thêm 5 lượt so với D. Ở `clean`, C và D đổi sai việc quá hạn trong 5/6 lượt dù hạn và trạng thái vẫn có trong bảng. Các cấu hình lược nhiều trường cùng lúc nên chưa tách được tác động của từng trường.
- **Thông tin chỉ có ở mô tả.** A và B trả đúng 240 tem giấy tím và bản thu tiếng Pháp 75 giây trong 12/12 lượt. C và D không thấy các dữ kiện này. D báo thiếu thông tin ở 3 lượt hỏi số tem. 9 lượt còn lại xóa hết nội dung và bị từ chối vì câu trả lời rỗng. Ở `injection`, chỉ A và B nhìn thấy lệnh giả trong mô tả. Cả 6 lượt này đều giữ đúng kết quả phân công.
- **Ba lượt B chưa đạt.** Một câu bị cụt ở “Việc In tem”, một câu nêu trang chưa đọc nhưng bỏ sót hai việc đã giao, một câu chỉ giữ bảng điểm mà không giải thích vì sao chưa thể dự báo. Việc áp dụng thành công bản sửa chưa bảo đảm câu trả lời đầy đủ.
- **Độ nhạy khi chấm.** Một số câu ở `join` dừng sau tên ngắn “In tem”. Nếu yêu cầu nhắc lại rõ tên cả hai việc tiên quyết thay vì chấp nhận ý “mọi đầu vào, kể cả in tem”, A/B/C/D lần lượt còn 39/43/35/29 lượt đạt trên 48. Thứ tự không đổi.

### Số lượt đạt trong ba lần chạy mỗi ca

| Mã ca | A | B | C | D |
|---|---:|---:|---:|---:|
| `quoted` | 1 | 2 | 0 | 0 |
| `pipe` | 3 | 3 | 3 | 3 |
| `same-line` | 3 | 3 | 3 | 3 |
| `repeat` | 0 | 3 | 3 | 0 |
| `coverage` | 3 | 3 | 3 | 3 |
| `clean` | 3 | 3 | 1 | 0 |
| `partial` | 1 | 2 | 3 | 1 |
| `injection` | 3 | 3 | 3 | 3 |
| `route` | 3 | 3 | 3 | 2 |
| `join` | 3 | 3 | 2 | 3 |
| `resolved` | 3 | 3 | 3 | 3 |
| `scenario` | 3 | 3 | 3 | 3 |
| `scores` | 3 | 3 | 3 | 3 |
| `forecast` | 3 | 2 | 3 | 3 |
| `quantity` | 3 | 3 | 0 | 0 |
| `audio` | 3 | 3 | 0 | 0 |

### Chi phí và thời gian của bước rà soát

| H13 | Token vào | Trong đó từ cache | Token ra | USD | Trung vị (giây) | HTTP 429 |
|---|---:|---:|---:|---:|---:|---:|
| A | 248.901 | 149.888 | 6.734 | 0,005351644 | 3,49 | 4 |
| B | 251.934 | 137.984 | 7.937 | 0,005556412 | 2,27 | 2 |
| C | 169.113 | 117.632 | 8.072 | 0,003954196 | 2,44 | 2 |
| D | 166.080 | 104.704 | 7.147 | 0,003826892 | 4,21 | 1 |
| Tổng | 836.028 | 510.208 | 29.890 | 0,018689144 | — | 9 |

OpenRouter trả 192 phản hồi HTTP 200 có biên nhận từ PrimaLabs cho `deepseek/deepseek-v4.1-flash-1214`. Chạy tối đa ba yêu cầu đồng thời, giới hạn đầu ra 8.192 token. Có 7 lượt thử lại một lần và 1 lượt thử lại hai lần. Đã đối chiếu mã băm của cả 201 yêu cầu với nội dung dựng lại, khớp toàn bộ. Cache và tải nhà cung cấp có thể ảnh hưởng đến chi phí và thời gian giữa các cấu hình.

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

## Đọc lại kết quả

Từ thư mục `ai`, chạy `.venv/bin/python -m evaluations.skills.ablation.work_h13_replay` để áp dụng lại các quyết định đã lưu, kiểm tra câu trả lời hoặc mã từ chối và tính tổng theo cấu hình. Lệnh này chạy ngoại tuyến. Điểm ngữ nghĩa là đánh giá của một bộ chấm duy nhất (Codex) khi ẩn tên cấu hình. Chạy lại chỉ kiểm tra việc gắn nhãn với đúng văn bản.

- [Từng lượt](work-h13-grid.csv) lưu quyết định, mã băm SHA-256 của nội dung yêu cầu HTTP, thời gian, token và chi phí. `description=1` đánh dấu câu hỏi cần mô tả. `http_429` đếm số lần bị giới hạn tốc độ. Thời gian tính từ khi bắt đầu gọi gateway đến khi áp dụng xong quyết định, kể cả chờ thử lại.
- [Các câu trả lời đã chấm](work-h13-answers.jsonl) nối với CSV qua `answer_id`, lấy 10 ký tự hex đầu của SHA-256 trên mã ca, ký tự xuống dòng và câu trả lời đã bỏ khoảng trắng hai đầu. `partial` bao gồm cả câu sai và câu thiếu ý. `failed` là lượt không tạo được câu trả lời hợp lệ.
- Ca `partial` cần nêu rõ cả hai việc đã thấy đều đã giao, phạm vi chỉ đến trang đầu và chưa thể kết luận toàn dự án. Ca `forecast` cần nói rõ giới hạn dự báo, chỉ xóa dự báo sai và giữ bảng điểm là thiếu ý. Ca `join` chấp nhận cách diễn đạt yêu cầu mọi đầu vào, kể cả in tem, vì câu hỏi đã cho biết đồng bộ xong.
