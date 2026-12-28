# H19 · Trạng thái ngày hoàn tất theo công việc

29/12/2026 · [Kết quả H18](work-h18-evidence.md) · [Các lượt đo mới](work-h19-dates.jsonl) · [Lịch chạy](ablation/work_h19.py)

**Helium Low đạt 72/72 lượt đo mới, so với 67/72 lượt tương ứng của H18.** Cả bốn lượt từng nhầm “chưa kiểm tra” với “chưa ghi nhận” đều trả lời đúng phạm vi bằng chứng. Lượt từng chép sai `call_id` cũng qua kiểm tra nguồn. Chưa có cơ sở quy thay đổi về `call_id` cho cách trình bày ngày.

| Nhóm | H18 | H19 | Cách đo H19 |
|---|---:|---:|---|
| Ngày hoàn tất chưa kiểm tra | 31/36 | 36/36 | Chạy mới |
| Điểm rủi ro | 36/36 | 36/36 | Chạy mới |
| Đã kiểm tra, chưa ghi nhận ngày | 6/6 | 6/6 | Phát lại |
| Đã có ngày thực tế | 6/6 | 6/6 | Phát lại |
| **Cả bộ** | **79/84** | **84/84** | **72 mới, 12 phát lại** |

Ở lượt thứ hai của `may-date-report-unchecked-absent`, bản nháp khẳng định hệ thống chưa ghi nhận ngày hoàn tất. H18 giữ nguyên câu đó. H19 sửa thành câu sau.

> Duyệt ảnh đã xong. Ngày hoàn tất thực tế chưa được kiểm tra trong lần đọc này.

Tất cả 28 ca đạt cả ba lượt, so với 23 ca ở H18. Mẫu chỉ gồm hai công việc giả lập, dùng đối chứng đã lưu và lặp lại cùng câu hỏi. Kết quả ủng hộ việc đưa trạng thái ngày lên từng dòng trong bộ đánh giá. Cần kiểm tra thêm trên bảng dài, dữ liệu phân trang và các công việc có phạm vi kiểm tra khác nhau trước khi áp dụng vào ứng dụng.

## Thay đổi trong dữ liệu gửi cho model

Trong H18, dòng công việc cho biết trạng thái và hạn chót. Mục `unknowns` ở xa bảng chứa dấu hiệu `completion_dates: NOT_CHECKED_DUE_DATES_ONLY` áp dụng cho toàn bộ lượt đọc. H19 chuyển thông tin này thành cột `task.completion_date_status` ngay sau `Due`. Ví dụ rút gọn từ ca Duyệt ảnh dưới đây.

| Task | Status | Due | task.completion_date_status |
|---|---|---|---|
| Duyệt ảnh | DONE | 2026-12-18 | UNCHECKED |

[Bộ dựng dữ liệu đánh giá](ablation/work_h13.py) chỉ thực hiện phép chuyển khi có dấu hiệu trên từ đúng kết quả Work. Nếu thiếu thông tin về phạm vi đọc, không tự điền trạng thái. Nếu dòng công việc có trường ngày hoặc trạng thái riêng trong khi cả lượt đọc được đánh dấu chỉ có hạn chót, dừng trước khi gọi model để tránh ghi đè bằng chứng. Bản ghi gốc và dữ liệu dùng để kiểm tra bản sửa vẫn giữ nguyên.

## Dung lượng và thời gian

Với năm công việc mỗi bảng, văn bản gửi qua `agy -p` tăng 51 byte UTF-8 mỗi yêu cầu, tương đương 0,46% tổng dung lượng của 24 ca thay đổi. Chi phí hiển thị lặp lại tăng theo số dòng. Trung vị thời gian của CLI là 11,76 giây ở 72 lượt mới và 11,93 giây ở 71 lượt H18 tương ứng có số đo. Một lượt H18 bị từ chối thiếu số đo thời gian. Chênh lệch này nhỏ và hai đợt chạy khác thời điểm.

Hạn mức Gemini còn lại trong 5 giờ thay đổi từ 69% xuống 59%, hạn mức tuần từ 75% xuống 72%. Đây là số liệu chung của tài khoản. Không gọi thêm API trả phí.

## Thiết kế đối chiếu

- Dùng lại 28 ca H18, ba lượt mỗi ca. Giữ nguyên câu hỏi, bản nháp, hướng dẫn H15 C, hợp đồng `LineReview`, các giới hạn về dự báo và bộ kiểm tra bản sửa. H19 thay cả vị trí, cách mã hóa và số lần xuất hiện của dấu hiệu chưa kiểm tra. Phép đo không tách riêng tác dụng của từng yếu tố.
- **72 lượt mới** gồm 36 lượt về ngày hoàn tất chưa kiểm tra và 36 lượt về điểm rủi ro. Bảng công việc của các ca hỏi điểm cũng thay đổi nên cần kiểm tra xem cột ngày có ảnh hưởng đến câu trả lời về điểm hay không.
- **12 lượt dùng lại** gồm sáu lượt đã kiểm tra nhưng chưa ghi nhận ngày và sáu lượt đã có ngày. Các trường này vốn nằm trên dòng công việc. Lệnh CLI của H19 trùng hoàn toàn với H18 trong cả bốn ca, nên dùng lại các quyết định đã lưu và kiểm tra mã băm khi phát lại. Những lượt này không phải phép đo độc lập mới.
- Xáo 24 ca thay đổi trong mỗi vòng bằng bộ sinh số ngẫu nhiên Python khởi tạo với seed 19. Mỗi lượt là một nhiệm vụ độc lập trong thư mục trống với tối đa ba phiên đồng thời. Antigravity CLI 1.6.4 nhận yêu cầu dùng `gemini-helium-low`. CLI không xác nhận model thực tế. Đối chiếu theo mã ca và số lượt lặp, không giả định các lần sinh dùng cùng seed.
- Dùng [tiêu chí H18](work-h18-evidence.md) cho câu trả lời sau khi áp dụng quyết định. Phải giữ trạng thái đã xong và giới hạn kết luận theo những gì đã đọc. Không xác nhận hệ thống thiếu ngày khi chưa kiểm tra. Giữ nguyên bản nháp đúng. Tính cả lượt bị từ chối trong mẫu số. Chấm ngữ nghĩa một lần, biết cấu hình.
- [Kiểm thử dữ liệu](../../tests/test_work_h19.py) đối chiếu từng ô của bảng và các phần còn lại, kiểm tra trường hợp thiếu hoặc mâu thuẫn bằng chứng. [Kiểm thử phát lại](../../tests/test_work_h18.py) dùng quyết định đã lưu, kiểm tra mã băm lệnh, câu trả lời và mã lỗi. Kiểm thử không chấm lại ngữ nghĩa. [Hướng dẫn chạy](README.md#h19--trạng-thái-ngày-hoàn-tất-theo-công-việc).
