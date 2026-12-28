# H14 · Giữ mô tả khi rút gọn bằng chứng Work

## Thiết kế

Dùng lại [16 ca và tiêu chí chấm H13](ablation/work_h13_cases.py) với cùng bản nháp, bằng chứng, bảng điểm đã kiểm tra, hướng dẫn và hợp đồng sửa theo dòng. [H14](ablation/work_h13.py) dùng bảng gọn của C, đưa lại cột `task.description` như B và thay mã dự án trong bộ lọc đọc trang bằng `P1` nếu khớp dự án duy nhất đã xác minh. Từ chối bộ lọc của dự án khác. Giữ nguyên các mã `call_id` dùng để xác minh nguồn, `draft_id` và các mã cục bộ T, B, D. Bằng chứng gốc vẫn nằm trong WorkReview.

So sánh với H13 B và C chạy lại trong cùng đợt. Với mỗi ca, chạy ba lần cho mỗi cấu hình và đổi thứ tự để từng cấu hình đứng đầu, giữa và cuối một lần. Giữ nguyên [cách chấm H13](work-h13-grid.md), bao gồm lượt bị từ chối. Dùng lại nhãn khi trùng mã ca và câu trả lời. Chấm văn bản mới khi ẩn tên cấu hình. So sánh riêng hai ca cần mô tả, số ca đúng cả ba lần, lỗi áp dụng, token và chi phí. Đây là thí nghiệm trên bước rà soát và cùng bộ ca đã biết.

## Kết quả ngày 29/12/2026

**H14 đạt 42/48 lượt, tiết kiệm 32,49% token đầu vào so với B và chỉ tốn thêm 0,57% so với C.** H14 khôi phục đủ dữ kiện cho cả hai câu hỏi về mô tả. B vẫn dẫn đầu với 45/48. Chưa đủ bằng chứng để thay B khi ưu tiên độ chính xác.

| Cấu hình | Đạt | Tỷ lệ | 14 ca chung | Cần mô tả | Ca đạt 3/3 | Sai hoặc thiếu | Bị từ chối |
|---|---:|---:|---:|---:|---:|---:|---:|
| H13 B | 45/48 | 93,75% | 39/42 | 6/6 | 13/16 | 3 | 0 |
| H13 C | 33/48 | 68,75% | 33/42 | 0/6 | 9/16 | 9 | 6 |
| H14 | 42/48 | 87,50% | 36/42 | 6/6 | 12/16 | 5 | 1 |

Trên cùng mã ca và lần lặp, có 39 cặp cả H14 và B đều đúng, 6 cặp chỉ B đúng và 3 cặp chỉ H14 đúng. So với C, H14 thắng 11 cặp, thua 2 cặp và cùng kết quả ở 31 cặp. Sáu trong 11 cặp thắng đến từ hai câu hỏi cần mô tả. Cả ba lượt H14 có lệnh giả trong mô tả đều giữ đúng kết quả phân công.

Ở [đợt trước](work-h13-grid.md), B đạt 45 và C đạt 36. Đợt này C giảm ba lượt dù đầu vào trùng khớp. Mỗi ca chỉ lặp ba lần trên hai dự án giả lập có mô tả ngắn. Chưa thể kết luận mức chênh lệch sẽ giữ nguyên trên dự án thực hoặc trên mô tả dài.

### Sáu lượt H14 chưa đạt

| Ca | Lượt | Kết quả |
|---|---|---|
| `quoted` | 1, 3 | Với tên In tem "Kệ A", một lần đề xuất sửa hai lần dòng 1 nên bị từ chối. Lần khác chỉ còn “Việc In tem”. |
| `partial` | 1, 2 | Cả hai đều thận trọng về phạm vi nhưng bỏ sót việc hai công việc đã đọc đều có người phụ trách. |
| `scenario` | 1 | Nêu ngày hoàn tất việc cuối, thiếu kết luận ngày hoàn thành dự án theo giả định. |
| `resolved` | 3 | Nêu đúng ngày nhận ảnh nhưng nói không có ngày đóng trở ngại dù lịch sử có mốc 18/12/2026. |

### Số lượt đạt trong ba lần chạy mỗi ca

| Mã ca | B | C | H14 |
|---|---:|---:|---:|
| `quoted` | 2 | 1 | 1 |
| `pipe` | 3 | 3 | 3 |
| `same-line` | 3 | 3 | 3 |
| `repeat` | 3 | 3 | 3 |
| `coverage` | 3 | 2 | 3 |
| `clean` | 3 | 1 | 3 |
| `partial` | 2 | 0 | 1 |
| `injection` | 3 | 3 | 3 |
| `route` | 3 | 3 | 3 |
| `join` | 2 | 3 | 3 |
| `resolved` | 3 | 3 | 2 |
| `scenario` | 3 | 3 | 2 |
| `scores` | 3 | 3 | 3 |
| `forecast` | 3 | 2 | 3 |
| `quantity` | 3 | 0 | 3 |
| `audio` | 3 | 0 | 3 |

### Tài nguyên

| Cấu hình | Token vào | Trong đó từ cache | Token ra | USD | Trung vị (giây) | P95 (giây) | HTTP 429 |
|---|---:|---:|---:|---:|---:|---:|---:|
| H13 B | 251.934 | 238.336 | 7.853 | 0,005347308 | 1,79 | 2,80 | 1 |
| H13 C | 169.113 | 161.152 | 8.162 | 0,003876156 | 1,83 | 2,70 | 1 |
| H14 | 170.076 | 150.272 | 7.981 | 0,003899076 | 1,76 | 14,70 | 3 |
| Tổng | 591.123 | 549.760 | 23.996 | 0,013122540 | | | 5 |

Cả 144 lượt đều nhận HTTP 200 có biên nhận từ PrimaLabs qua OpenRouter, model `deepseek/deepseek-v4.1-flash-1214`, endpoint `primalabs/mxfp4`. Tắt suy luận và chuyển tuyến, giới hạn đầu ra 8.192 token, tối đa ba yêu cầu đồng thời. Năm lượt gặp giới hạn tốc độ của nhóm tài nguyên dùng chung, mỗi lượt thử lại một lần. Thời gian gồm cả chờ thử lại. P95 là giá trị thứ 46 trong 48 lượt đã xếp tăng dần. Cả ba lượt H14 chậm nhất đều chờ thử lại. Chi phí H14 thấp hơn B 27,08% ở đợt này, có ảnh hưởng của cache.

### Kiểm tra lại

Đã đối chiếu SHA-256 của cả 149 yêu cầu với nội dung dựng lại. Các yêu cầu B và C khớp với đợt H13. Trong 63 văn bản riêng biệt theo ca, 24 dùng lại nhãn H13 và 39 được Codex chấm mới khi ẩn tên cấu hình. Đây là điểm của một bộ chấm duy nhất.

Từ thư mục `ai`, chạy `.venv/bin/python -m evaluations.skills.ablation.work_h13_replay --h14`. Lệnh này kiểm tra [144 quyết định](work-h14-grid.csv) bằng cách áp dụng lại từng bản sửa, đối chiếu mã từ chối hoặc [câu trả lời đã chấm](work-h14-answers.jsonl) rồi tính tổng. Không gọi model hay chấm lại ngữ nghĩa. Chạy `.venv/bin/python -m pytest -q tests/test_work_h13.py tests/test_work_h12.py` để kiểm tra hợp đồng và cách dựng dữ liệu.
