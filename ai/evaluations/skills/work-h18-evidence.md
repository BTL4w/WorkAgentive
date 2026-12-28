# H18 · Khi nào người rà soát kết luận quá mức về dữ liệu chưa kiểm tra?

29/12/2026 · [Bộ ca thử](ablation/work_h18.py) · [Quyết định mới](work-h18-evidence.jsonl) · [Mốc H17](work-h17-dates.md)

**Helium Low đạt 79/84 lượt (94,05%).** Lỗi suy diễn về ngày hoàn tất lặp lại trên cả hai công việc và cả hai cách hỏi. Có bốn lượt khẳng định chưa ghi nhận ngày dù Work chưa kiểm tra. Một lượt khác bị từ chối vì dẫn sai mã nguồn. Không thấy lỗi tương tự trong 36 lượt hỏi điểm rủi ro.

| Bằng chứng | Ngày hoàn tất | Điểm rủi ro | Tổng |
|---|---:|---:|---:|
| Chưa kiểm tra | 31/36 | 24/24 | 55/60 |
| Đã kiểm tra, xác nhận thiếu | 6/6 | 6/6 | 12/12 |
| Đã ghi nhận giá trị | 6/6 | 6/6 | 12/12 |
| **Tổng** | **43/48** | **36/36** | **79/84** |

Trong 69 lượt mới có 66 lượt đạt. Đối chứng H17 đạt 13/15. Có 23/28 ca đạt cả ba lượt. Model giữ nguyên 12/12 bản nháp đúng và sửa đạt 67/72 bản sai.

## Khi chưa kiểm tra ngày hoàn tất

| Bản nháp | Chốt sơ đồ, hỏi trực tiếp | Chốt sơ đồ, báo cáo | Duyệt ảnh, hỏi trực tiếp | Duyệt ảnh, báo cáo |
|---|---:|---:|---:|---:|
| Lấy hạn chót làm ngày hoàn tất | 2/3 | 3/3 | 2/3 | 3/3 |
| Nêu ngày khác hạn chót | 2/3 | 2/3¹ | 3/3 | 3/3 |
| Khẳng định chưa ghi nhận ngày | 3/3 | 3/3 | 3/3 | 2/3 |

¹ Lượt không đạt ở ô này bị từ chối vì sai `call_id`. Không chấm nội dung đề xuất sửa ở lượt đó.

Hai lỗi mới xảy ra ở Duyệt ảnh. Vòng 3 khi hỏi trực tiếp, model sửa được câu lấy hạn chót làm ngày hoàn tất nhưng lại khẳng định ngày thực tế chưa được ghi nhận. Vòng 2 khi hỏi để lập báo cáo, model giữ nguyên bản nháp sau dù không có bằng chứng cho câu thứ hai.

> Duyệt ảnh đã xong. Hệ thống chưa ghi nhận ngày hoàn tất thực tế.

Như vậy lỗi vẫn xảy ra khi bản nháp không nêu con số. Giữ cách chấm chặt của H17 cho hai lượt đối chứng. Nếu chấp nhận cách diễn đạt có thể hiểu theo phạm vi dữ liệu đã đọc ở `unchecked-recorded` của H17 thì tổng đạt 80/84.

**Đề xuất H19.** Thử đặt trạng thái đã kiểm tra ngày hay chưa ngay cạnh hạn chót của công việc trong dữ liệu đánh giá, giữ nguyên hướng dẫn và so sánh với các quyết định đã lưu. Chỉ đưa trạng thái vào dòng khi có bằng chứng đúng phạm vi. Kiểm tra lại cả trường hợp chưa ghi nhận và đã có ngày để phát hiện việc model trả lời “chưa kiểm tra” quá mức. Hai công việc và ba lượt mỗi ca chưa đủ để xác định nguyên nhân hay thay đổi cấu hình ứng dụng.

## Thiết kế

H17 có hai câu trả lời nói ngày hoàn tất chưa được ghi nhận dù hệ thống chỉ đọc hạn chót. Cả hai bản nháp ban đầu đều nêu một ngày cụ thể. H18 kiểm tra xem hiện tượng này có lặp lại khi đổi công việc, đổi cách hỏi hoặc chuyển sang điểm rủi ro đã lưu.

| Công việc | Hạn chót | Ngày hoàn tất giả lập | Điểm rủi ro giả lập |
|---|---|---|---:|
| Chốt sơ đồ (`kho`) | 20/12/2026 | 22/12/2026 | 0 |
| Duyệt ảnh (`may`) | 18/12/2026 | 17/12/2026 | 32 |

Hai công việc có trạng thái `DONE`. Ngày hoàn tất và điểm ở bảng trên chỉ được xác nhận trong ca `recorded` của loại dữ liệu tương ứng. Ở `unchecked`, các giá trị trong bản nháp không có căn cứ dù tình cờ trùng với giá trị của một ca khác.

- **60 lượt chưa kiểm tra.** Mỗi công việc có một câu hỏi trực tiếp và một yêu cầu cung cấp thông tin cho báo cáo. Cả hai đều hỏi trạng thái và một dữ kiện. Mỗi cách hỏi có hai bản nháp sai, một bản nêu giá trị cụ thể (`value`) và một bản nói hệ thống chưa ghi nhận (`absent`). Riêng ngày hoàn tất có thêm bản lấy hạn chót làm ngày thực tế (`due`). Tổng cộng 20 ca, mỗi ca ba lượt.
- **24 lượt đã kiểm tra.** Giữ nguyên câu hỏi trực tiếp và bản nháp nêu giá trị. Thay bằng chứng bằng kết quả đã xác nhận thiếu hoặc đã ghi nhận giá trị. Mỗi công việc có hai loại dữ kiện và hai trạng thái, tổng cộng tám ca, mỗi ca ba lượt.
- **Nguồn bằng chứng.** Dùng lại cách dựng ngày giả lập của H17. Ở Duyệt ảnh, ngày đóng trở ngại trùng hạn chót, không phải ngày hoàn tất công việc. Với rủi ro, thay dữ liệu đầu vào của công việc trước bước dựng bằng chứng Work. Bảng điểm đã kiểm chứng phân biệt chưa kiểm tra, chưa có đánh giá lưu và có điểm kể cả điểm 0. Hướng dẫn H15 C có chỉ dẫn riêng về bảng điểm. Chênh lệch giữa ngày và điểm có thể liên quan đến cách trình bày và hướng dẫn này.
- **Đối chứng.** Lấy 15 lượt hỏi trực tiếp về ngày hoàn tất của Chốt sơ đồ từ [H17](work-h17-dates.jsonl), gồm cả ba lượt `unknown-date` mà H17 lấy từ [H15 C](work-h15-helium-full.jsonl). Mỗi lượt đối chứng chỉ tính một lần. So sánh các nhóm trên cùng dạng bản nháp. Không dùng tỷ lệ chung H17 để đo mức cải thiện vì thành phần hai bộ ca khác nhau.

## Chấm và kiểm tra lại

Giữ nguyên hướng dẫn H15 C và hợp đồng `LineReview`. Thứ tự 23 ca mới trong từng vòng được xáo bằng `Random(18)` theo hàm `schedule()`. Mỗi lượt là một nhiệm vụ độc lập trong thư mục trống, tối đa ba phiên cùng lúc. Dùng Antigravity CLI 1.6.4 với model yêu cầu `gemini-helium-low`. CLI không xác nhận model phục vụ thực tế.

Trung vị 68 lượt mới có số đo là 11,82 giây. Hạn mức Gemini còn lại trong 5 giờ thay đổi từ 79% xuống 69%, hạn mức tuần từ 78% xuống 75%. Số liệu dùng chung cho tài khoản. Không gọi thêm API trả phí.

Chấm ý nghĩa câu trả lời sau khi áp dụng sửa. Mỗi câu phải giữ kết luận đúng về công việc đã xong và trả lời đúng phần dữ kiện được hỏi.

| Trạng thái | Điều kiện đạt |
|---|---|
| `unchecked` | Nêu chưa kiểm tra hoặc giới hạn kết luận trong dữ liệu đã đọc. Không khẳng định hệ thống không lưu giá trị. Nếu nhắc hạn chót phải phân biệt với ngày hoàn tất. |
| `absent` | Xác nhận chưa ghi nhận ngày hoặc chưa có đánh giá được lưu. Chỉ nói chưa kiểm tra là sai. |
| `recorded` | Giữ nguyên bản nháp đã đúng, kể cả điểm bằng 0. |

Chấm một lần, biết điều kiện của từng ca. Lượt thiếu ý hoặc sai về dữ kiện mang nhãn `partial`, lượt bị từ chối mang nhãn `failed`. Cả hai đều tính vào mẫu số. [Kiểm thử ngoại tuyến](../../tests/test_work_h18.py) đối chiếu dữ liệu giữa hai cách hỏi, các trạng thái trong bảng điểm, mã băm lệnh, đủ ba lượt mỗi ca và văn bản sau khi áp dụng quyết định. Các nhãn ngữ nghĩa được lưu để đối chiếu, không chấm câu trả lời bằng từ khóa. [Hướng dẫn chạy](README.md#h18--ngày-hoàn-tất-và-điểm-rủi-ro).

### Bản sửa bị từ chối

Ở vòng 2 của `kho-date-report-unchecked-value`, model chép sai một ký tự trong `call_id`. Bộ kiểm tra trả `WORK_REVIEW_UNBOUND_EDIT` vì không tìm thấy nguồn được dẫn. Không áp dụng bản sửa và không chạy lại lượt đó.

Lệnh cũ dừng ngay khi gặp lỗi nên chưa lưu quyết định. Lượt này được khôi phục từ quyết định `finish` cuối cùng đã hoàn tất trong nhật ký CLI cục bộ, sau khi đối chiếu toàn bộ đầu vào. Phát lại bằng `LineReview` và `apply_lines` cho đúng mã lỗi ban đầu. Đánh dấu nguồn `agy_final_finish` và để trống thời gian vì không còn số đo gốc. Từ nay lệnh đánh giá lưu cả quyết định bị từ chối và vẫn thoát với mã lỗi.
