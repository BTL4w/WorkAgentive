# H26 — Giữ số việc đã xong khi chưa xác minh được ngày hoàn tất

## Vấn đề

Trong [H24](work-h24-flow.md), cả năm lượt chính của ca `date` đều đọc được danh sách việc ngay ở nhóm công cụ đầu tiên. Ba lượt hết thời gian, một lượt dừng vì không tiến triển, một lượt giao lại đến khi chạm giới hạn lịch sử. Không lượt nào trả lời đủ. Khi nâng thời hạn từ 30 lên 90 giây, chỉ 1/3 lượt bổ sung đạt yêu cầu.

Trong dự án giả lập Sao Mai Checkout, 3/10 việc có trạng thái `DONE`. Việc “Chốt quy tắc ghi nhận giao dịch” có hạn chót 08/12/2026. Các công cụ Work hiện có không cung cấp ngày chuyển sang trạng thái hoàn tất. Câu trả lời cần giữ số đếm và nói rõ chưa kiểm tra được ngày hoàn tất thực tế. Bằng chứng này cũng không đủ để kết luận hệ thống không lưu ngày đó.

## Cách xử lý

Orchestrator v21 có thể đặt `work_request.project_completion_only=true` khi người dùng cần số việc đã xong trên toàn dự án, có thể kèm ngày hoàn tất thực tế. Mặc định cờ này tắt. Khi có thêm mục tiêu khác, [hợp đồng](../../src/work_management_ai/tools/delegation/contracts.py) giữ luồng điều tra thông thường. Model phân biệt yêu cầu có bộ lọc, dự báo và phân tích bổ sung. Runtime không phân tích câu hỏi bằng từ khóa.

[Work 1.7](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) chỉ dùng luồng đọc trực tiếp khi nhận đúng một tham chiếu dự án, có công cụ đọc danh sách và không có tập bằng chứng lịch sử. Work đọc theo trang 20 việc, kiểm tra quyền, phiên bản, trạng thái, phạm vi dự án và việc trùng. Work kiểm tra lại các tham chiếu trước khi chuyển giao. Luồng này không cần lượt suy luận của chuyên gia để tiếp tục tìm ngày. Các giới hạn thời gian, số lượt đọc, 64 bản ghi và 32.768 byte vẫn áp dụng. Lệnh hủy từ bên gọi vẫn có hiệu lực.

[Phần tổng hợp](../../src/work_management_ai/agents/orchestrator/work_projection.py) có thể đếm trạng thái ngay cả khi thiếu hạn chót. Khi phải thu gọn lịch sử, `complete_project_status` chỉ được tạo từ danh sách đầy đủ, không lọc, không lược bản ghi và có trạng thái hợp lệ. Số đếm trên phần hiển thị hoặc trên trang đã đọc chỉ áp dụng cho phần đó. Nếu hết thời gian ngay trong lần đọc cần thiết hoặc mất quyền truy cập, Work không công bố số đếm chưa xác minh.

## Kiểm thử có kiểm soát

[Kiểm thử H26](../../tests/test_work_h26.py) phát lại bước tìm dự án và bước giao việc đầu tiên của tám bản ghi `date` trong H24. Tại bước giao việc, kiểm thử đặt yêu cầu có cấu trúc mới. Bản nháp và quyết định giữ nguyên bản nháp được cố định. Cả 8/8 lượt chuyển đủ 10 việc với 3 việc đã xong và cờ chưa kiểm tra ngày. Mỗi lượt gọi đúng một lần đọc danh sách. [Kiểm thử H24](../../tests/test_work_h24.py) vẫn phát lại riêng các quyết định gốc.

Các ca bổ sung kiểm tra dự án trống, 24 và 60 việc, dữ liệu dài, thiếu hạn chót, giảm xuống 12 dòng, hết lượt đọc giữa hai trang, trùng việc, sai dự án, trạng thái không hợp lệ, thu hồi quyền, hết thời gian và hủy yêu cầu.

## Đánh giá độc lập bằng Gemini Helium Low

[Chương trình đánh giá](ablation/work_h26.py) dùng CLI Antigravity trên dữ liệu giả lập. Mỗi ca chạy ba lần. Chỉ lấy quyết định có cấu trúc cuối cùng và kiểm tra bằng schema cục bộ. Với bản nháp, dùng ngày 29/12/2026, mã lần chạy cố định và bằng chứng do Work trả về. Áp dụng bản sửa bằng mã ứng dụng rồi đối chiếu thủ công nội dung.

| Phép đo | Kết quả |
|---|---|
| Chỉ hỏi số việc đã hoàn tất hoặc hỏi kèm ngày thực tế | Chọn luồng đọc trực tiếp 6/6 |
| Lọc theo người và tuần, dự báo, hỏi kèm nguyên nhân hoặc hỏi phân công | Giữ luồng thông thường 12/12 |
| Bản nháp đúng | Giữ nguyên 3/3 |
| Nhầm hạn chót với ngày hoàn tất | Sửa đúng 3/3 |
| Khẳng định hệ thống không ghi nhận ngày | Sửa đúng 3/3 |

Ở [đợt đối chứng](work-h26-control.jsonl), Reviewer giữ nguyên 3/3 bản đúng. Chỉ 2/6 bản sửa áp dụng được. Bốn bản còn lại dùng mã lần chạy hoặc mã tài nguyên thay cho mã lời gọi nên bị từ chối với `WORK_REVIEW_UNBOUND_EDIT`. [Reviewer](../../src/work_management_ai/agents/orchestrator/work_review.py) hiện nhận danh sách mã lời gọi hợp lệ cho yêu cầu này. Quy tắc kiểm tra liên kết vẫn giữ nguyên. [Đợt sau](work-h26-reviews.jsonl) lưu 18 quyết định về phạm vi và 9 quyết định rà soát trong bảng.

Phép đo phạm vi chỉ đưa hướng dẫn liên quan và schema vào CLI. Kết quả tích hợp dùng quyết định dựng sẵn. Chưa đo lại xác suất thành công hay độ trễ của một lượt tự động từ đầu đến cuối bằng model của ứng dụng. Cấu hình model ứng dụng giữ nguyên, không dùng API trả phí cho H26.

## Tái hiện

Từ thư mục `ai`, phát lại ngoại tuyến bằng lệnh sau.

```bash
.venv/bin/python -m pytest -q tests/test_work_h24.py tests/test_work_h25.py tests/test_work_h26.py tests/runtime/test_evidence_sets.py
```

Để dùng hạn mức CLI cho một lượt mới, chạy một trong hai lệnh sau. Ca `date` đánh giá phạm vi và ca `deadline` rà soát bản nháp nhầm hạn chót.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h26 --live date
.venv/bin/python -m evaluations.skills.ablation.work_h26 --live deadline
```
