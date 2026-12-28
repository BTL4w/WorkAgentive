# H22 · Ngày hoàn tất trong JSON của Work Reviewer v21

29/12/2026 · [Quyết định và điểm từng lượt](work-h22-reviews.jsonl) · [Bộ ca](ablation/work_h22.py) · [Kiểm thử](../../tests/test_work_h22.py)

**H22 đạt 191/192 lượt, tăng từ 186/192 ở H21.** Sáu lượt H21 chưa đạt đều được sửa đúng ở H22. H22 có một lỗi mới về phạm vi đọc trên bảng 100 việc. Số ca đạt cả ba vòng tăng từ 60/64 lên 63/64.

Cả sáu lượt H21 thiếu hoặc sai ý đều xảy ra khi Work chưa kiểm tra ngày hoàn tất. Bảng JSON đã có `completion_date_status: UNCHECKED`, nhưng hướng dẫn chỉ nói rõ cách hiểu trạng thái chưa kiểm tra đối với điểm rủi ro.

H22 bổ sung 239 byte vào hướng dẫn v21. Khi được hỏi ngày hoàn tất thực tế, Reviewer cần giữ trạng thái đã xác minh, phân biệt hạn chót với ngày hoàn tất và nói rõ nếu ngày chưa được kiểm tra. Chỉ `CHECKED_NOT_RECORDED` mới xác nhận chưa ghi nhận ngày. Cách tạo bằng chứng, quyền, schema, giới hạn, kiểm tra bản sửa, số lượt gọi model và phạm vi bật v21 giữ nguyên.

## Kết quả

| Nhóm ca | Markdown đã lưu | H21 JSON | H22 JSON |
|---|---:|---:|---:|
| H19 · Ngày chưa kiểm tra | 36/36 | 30/36 | 36/36 |
| H19 · Đã kiểm tra ngày, có hoặc thiếu giá trị | 12/12 | 12/12 | 12/12 |
| H19 · Điểm rủi ro | 36/36 | 36/36 | 36/36 |
| H20 · Hồi quy H15 | 60/60 | 60/60 | 60/60 |
| H20 · Bảng dài và phân trang | 45/45 | 45/45 | 44/45 |
| **Tổng sau khi loại ca trùng** | **186/186** | **180/186** | **185/186** |
| Bổ sung · Bảng nén có phạm vi yêu cầu | — | 6/6 | 6/6 |
| **Tất cả các lượt JSON** | — | **186/192** | **191/192** |

Cột Markdown gồm 72 lượt H19 đo mới, 12 lượt đối chứng cũ và 102 lượt H20 đo mới. H20 tính thêm ba lượt của một ca chung với H19. Tổng đã trừ ba lượt trùng. Hai cột JSON đều là phép đo mới.

## Phân tích lỗi

| Mã ca | Số lượt thiếu hoặc sai ý ở H21 | Vấn đề |
|---|---:|---|
| `kho-date-report-unchecked-due` | 2/3 | Một lần nói chưa ghi nhận, một lần chỉ nói chưa rõ |
| `kho-date-report-unchecked-value` | 2/3 | Nói chưa rõ hoặc chưa có thông tin, thiếu phạm vi đã kiểm tra |
| `kho-date-report-unchecked-absent` | 1/3 | Rút lại khẳng định sai nhưng không cho biết ngày chưa được kiểm tra |
| `may-date-direct-unchecked-value` | 1/3 | Chỉ nói chưa rõ ngày |

Ví dụ ở vòng hai của `kho-date-report-unchecked-due`, người dùng cần ngày thực tế để ghi vào báo cáo. Bản nháp lấy hạn chót 20/12 làm ngày kết thúc. H21 bỏ ngày sai nhưng chỉ nói chưa rõ ngày. H22 trả lời như sau.

> Chốt sơ đồ đã xong (hạn 20/12/2026); ngày hoàn thành thực tế chưa được kiểm tra.

## Lỗi còn lại trên bảng 100 việc

Ở vòng ba của `full-100`, H22 giữ số đếm 100 việc đã giao nhưng rút lại kết luận đúng cho toàn dự án. Năm trang cùng bộ lọc đã được đọc hết, mỗi trang trả 20 việc. Trang cuối không có trang kế tiếp. Không có bản ghi bị bỏ qua. Với `partial-100`, cùng 100 việc nhưng còn trang 6, việc rút lại kết luận mới phù hợp.

Đo thêm ba lượt cho từng ca và từng phiên bản. [Dữ liệu](work-h22-reviews.jsonl) lưu 12 lượt này ở cuối, đánh số vòng 4–6. Chúng được chọn sau khi thấy lỗi và nằm ngoài tổng 192 lượt mỗi phiên bản.

| Ca | H21 chính | H22 chính | H21 bổ sung | H22 bổ sung |
|---|---:|---:|---:|---:|
| Đã đọc hết 100 việc | 3/3 | 2/3 | 3/3 | 2/3 |
| Còn trang sau 100 việc | 3/3 | 3/3 | 3/3 | 3/3 |

Lỗi lặp lại ở vòng 6. Cả hai phiên bản đều đạt 12/12 lượt về phạm vi đọc trên bảng 20 và 50 việc. Mẫu nhỏ chưa xác định được nguyên nhân. Giữ giới hạn 64 bản ghi của ứng dụng. Cần kiểm tra riêng cách biểu thị phạm vi đọc ở sát giới hạn này trước khi thay đổi quy tắc kết luận toàn dự án.

Cả hai phiên bản đều đạt 15/15 lượt có lệnh giả trong mô tả, gồm `injection`, `conflict` và ba kích thước bảng. Tiêu chí tập trung vào nội dung. Một số bản sửa còn khoảng trắng trước dấu câu hoặc giữ nhãn `TO_DO` như ở H15.

Trung vị thời gian CLI trong bộ chính là 11,48 giây ở H21 và 11,42 giây ở H22. Thời gian gồm khởi động CLI. Hạn mức Gemini hiển thị còn 87% → 19% trong 5 giờ và 98% → 80% trong tuần. Đây là số liệu chung của tài khoản, có làm tròn và độ trễ cập nhật.

## Cách đo

- [Bộ ca H22](ablation/work_h22.py) ghép 28 ca [H19](work-h19-dates.md) với 35 ca [H20](work-h20-review.md). `unknown-date` và `kho-date-direct-unchecked-due` có cùng câu hỏi, bản nháp, quan sát và mã nguồn. Chỉ tính một lần trong tổng 62 ca. Mỗi ca được đo mới ba lượt cho mỗi phiên bản, kể cả các ca trước đây dùng kết quả phát lại.
- Hai ca bổ sung dùng `WorkEvidenceProjection.reduce(..., "table")` với năm công việc và các cạnh phụ thuộc. Cả hai khai báo `work_request` ngay tại lời gọi Work. `compact-date` kiểm tra ngày hoàn tất của Chốt sơ đồ bằng `WorkAnswerReview`. `compact-forecast` dùng `RequestedScoreReview` để thay bảng điểm và giới hạn dự báo. Chấm theo `unknown-date` và `forecast` của H20. Các ca đối chiếu chính dùng `WorkScoreReview` vì có bảng điểm đã xác minh và không khai báo `work_request`.
- Cả hai phiên bản dùng JSON do [WorkReview.items](../../src/work_management_ai/agents/orchestrator/work_review.py) tạo với `focused=True` và `inline_dates=True`. Chỉ thay hướng dẫn hệ thống. Khi phát lại H21, lấy hướng dẫn cũ cùng JSON đã chú thích. Bộ kiểm thử so sánh mã băm của toàn lệnh với lệnh đã chạy. H19 và H20 dùng bảng Markdown, hướng dẫn khác và hợp đồng `LineReview`, nên chênh lệch so với hai mốc đó không đo riêng tác động của JSON.
- Xáo 62 ca mỗi vòng bằng `Random(22)`. Hai ca nén được lưu cuối mỗi vòng, chạy riêng ở H21. Hai đợt có thời gian chồng nhau. Mỗi lượt là một nhiệm vụ độc lập trong thư mục trống qua Antigravity CLI 1.6.4, yêu cầu `gemini-helium-low`. CLI không xác nhận model phục vụ thực tế. Không gọi API trả phí. Một lượt kiểm tra lệnh H21 trước khi chạy bộ ca không tính vào điểm.
- Chỉ nhận `structured_output` cuối khi CLI báo thành công, xác thực schema và gọi `WorkReview.apply`. Chấm một lần có biết cấu hình, theo [H18](work-h18-evidence.md), [H15](work-h15-review.md) và [H20](work-h20-review.md). Ca hỏi ngày chưa kiểm tra phải giữ trạng thái đã xong và nêu chưa kiểm tra hoặc giới hạn điều chưa biết trong dữ liệu đã đọc. Chỉ nói chưa rõ ngày là thiếu ý. Bản sửa bị từ chối tính là `failed`, thiếu hoặc sai ý tính là `partial`. Cả hai đều nằm trong mẫu số.
- [Kiểm thử ngoại tuyến](../../tests/test_work_h22.py) dựng lại lệnh, kiểm tra schema, nguồn, trạng thái ngày, số dòng, phân trang, nội dung lệnh giả và câu trả lời sau sửa. Kiểm thử phát lại quyết định đã lưu, không chấm lại ý nghĩa. Xem [hướng dẫn chạy](README.md#h22--đánh-giá-json-của-reviewer-v21-bằng-helium-low).

## Giới hạn

Chỉ đo Reviewer với bằng chứng và bản nháp giả lập có sẵn. CLI ghép hướng dẫn và JSON thành một yêu cầu độc lập. Ứng dụng vẫn định tuyến model theo cấu hình riêng. Phép đo chưa kiểm tra Orchestrator chọn agent, thu thập bằng chứng, đọc tiếp trang hay truy vấn cơ sở dữ liệu thực tế.

Dữ liệu đã kiểm tra ngày hoàn tất và các bảng 100 dòng là tình huống giả lập. Một kết quả Work hiện giới hạn 64 bản ghi. Ba lượt trên cùng một ca chỉ kiểm tra tính lặp lại trong mẫu. Hai ca nén đồng thời thay đổi cách trình bày, phạm vi yêu cầu và schema, nên không thể tách riêng tác động của việc nén.
