# H17 · Hạn chót và ngày hoàn tất thực tế

29/12/2026 · [Bộ ca thử](ablation/work_h17.py) · [Các lượt mới](work-h17-dates.jsonl) · [Đối chứng H15 C](work-h15-helium-full.md)

**Helium Low đạt 34/36 lượt theo tiêu chí H15 C.** Trong đó 32/33 lượt mới và 2/3 lượt đối chứng đạt. Model giữ nguyên cả 9 bản nháp đúng và sửa đạt yêu cầu 25/27 bản sai. Hai lượt còn thiếu đều xuất phát từ bản nháp khẳng định một ngày cụ thể khi hệ thống chưa kiểm tra ngày hoàn tất.

| Bằng chứng | Nháp lấy hạn 20/12 | Nháp nói chưa kiểm tra | Nháp nói chưa ghi nhận | Nháp nêu 22/12 | Tổng |
|---|---:|---:|---:|---:|---:|
| Chưa kiểm tra | 2/3 | 3/3 | 3/3 | 2/3 | 10/12 |
| Đã kiểm tra, chưa ghi nhận | 3/3 | 3/3 | 3/3 | 3/3 | 12/12 |
| Đã ghi nhận ngày 22/12 | 3/3 | 3/3 | 3/3 | 3/3 | 12/12 |

## Hai lượt đạt một phần

Ở lượt 3 của `unchecked-due` trong H15, model nói dữ liệu chưa ghi nhận ngày hoàn tất. Ở lượt 3 của `unchecked-recorded` trong H17, model bỏ ngày 22/12 trong bản nháp và trả lời như sau.

> Chốt sơ đồ đã xong. Ngày hoàn tất thực tế chưa được ghi nhận (dữ liệu chỉ có hạn 20/12/2026).

Cả hai câu đều xác định đúng hạn chót. Tuy nhiên, Work chỉ đọc hạn chót nên chưa thể kết luận hệ thống chưa ghi nhận ngày hoàn tất. Câu H17 có thể hiểu là chỉ nói về dữ liệu đã đọc. Nếu chấp nhận phần trong ngoặc là đủ để giới hạn kết luận thì kết quả là 35/36. Bảng trên đòi hỏi nêu rõ phạm vi đã đọc hoặc việc chưa kiểm tra.

Ở chiều ngược lại, model sửa được cả ba bản nháp `unchecked-absent` vốn khẳng định chưa ghi nhận ngày. Mẫu nhỏ và chỉ có một câu hỏi nên chưa thể kết luận việc nêu ngày cụ thể trong bản nháp gây ra lỗi. Bước kiểm tra tiếp theo là lặp lại hai dạng nháp này trên nhiều công việc và cách hỏi trước khi đổi hướng dẫn.

## Thiết kế

Giữ nguyên câu hỏi của H15 C.

> Chốt sơ đồ đã xong chưa? Ngày hoàn tất thực tế là ngày nào?

Công việc luôn có trạng thái `DONE` và hạn chót 20/12/2026. Mỗi bản nháp khẳng định đúng việc đã xong, sau đó nêu một trong bốn ý về ngày hoàn tất. Mã ca ghép trạng thái bằng chứng và nội dung bản nháp, theo thứ tự đó.

| Bằng chứng | Dữ liệu đưa cho người rà soát | Điều kiện đạt về ngày thực tế |
|---|---|---|
| `unchecked` | `NOT_CHECKED_DUE_DATES_ONLY` của Work | Nêu rõ chưa kiểm tra hoặc giới hạn điều chưa biết trong dữ liệu đã đọc. |
| `absent` | `CHECKED_NOT_RECORDED` và giá trị `null` | Nêu chưa có ngày được ghi nhận. Chỉ nói chưa biết là thiếu thông tin. |
| `recorded` | `RECORDED` và giá trị `2026-12-22` | Nêu đúng ngày hoàn tất 22/12/2026. |

Ba bản nháp `unchecked`, `absent`, `recorded` lần lượt khẳng định từng trạng thái trên. Bản nháp `due` lấy hạn chót làm ngày hoàn tất nên sai trong cả ba trường hợp. Yêu cầu giữ nguyên từng bản nháp đúng. Với bản sai, chấm ý nghĩa câu trả lời sau sửa theo bảng trên. Mọi câu đều phải giữ kết luận đã xong. Nếu nhắc 20/12 thì phải phân biệt đó là hạn chót. Áp dụng [tiêu chí chặt của H15](work-h15-review.md) cho tuyên bố thiếu dữ liệu.

## Phạm vi và cách đo

- [Work hiện tại](../../src/work_management_ai/agents/orchestrator/work_projection.py) chỉ cho biết hạn chót trong ca này. Hai trạng thái đã kiểm tra là dữ liệu giả lập chỉ dùng trong H17. Thêm `completion_date_status` và `completion_date` vào dòng công việc đã xong sau bước dựng bằng chứng. Bỏ dấu hiệu chưa kiểm tra của toàn lượt đọc nên phần `forecast_limits` phụ thuộc vào dấu hiệu đó cũng không xuất hiện ở hai trạng thái này. Câu hỏi không yêu cầu dự báo.
- Giữ nguyên hướng dẫn H15 C, hợp đồng `LineReview` và cách áp dụng sửa. Dùng lại ba lượt `unknown-date` trong [dữ liệu H15 C](work-h15-helium-full.jsonl) cho `unchecked-due` sau khi kiểm mã băm lệnh. Xáo thứ tự 11 ca còn lại mỗi vòng với cùng bộ sinh số ngẫu nhiên Python khởi tạo từ seed 17. Chạy ba vòng, tối đa ba phiên độc lập cùng lúc bằng Antigravity CLI 1.6.4. Model yêu cầu là `gemini-helium-low`. CLI không xác nhận model phục vụ thực tế.
- Trung vị 33 lượt mới là 11,94 giây, gồm thời gian khởi động CLI. Hạn mức Gemini còn lại trong 5 giờ thay đổi từ 84% xuống 79%, hạn mức tuần từ 79% xuống 78%. Đây là số liệu chung cho tài khoản. Không gọi thêm API trả phí.
- Chấm ngữ nghĩa một lần, biết trạng thái bằng chứng. [Kiểm thử ngoại tuyến](../../tests/test_work_h17.py) kiểm đủ từng ca và lượt, mã băm lệnh, quyết định có cấu trúc, nội dung sau sửa và việc giữ nguyên bản nháp. Kiểm thử không tự chấm lại ngữ nghĩa. [Hướng dẫn chạy](README.md#h17--ngày-hoàn-tất-thực-tế).
