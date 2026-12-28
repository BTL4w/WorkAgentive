# H23 · Phạm vi kết luận về phân công trong Work Reviewer v21

29/12/2026 · [Bộ ca](ablation/work_h23.py) · [87 quyết định](work-h23-reviews.jsonl) · [Kiểm thử](../../tests/test_work_h23.py) · [H22](work-h22-review.md)

**Trên năm ca được đo lại, H23 đạt 15/15 lượt so với 11/15 ở H22.** Hướng dẫn mới yêu cầu giữ kết luận có căn cứ trong phạm vi người dùng được xem và giải thích đúng lý do khi chưa thể suy rộng. Cả bốn lượt từng thiếu hoặc sai ý đều đạt khi đo lại. 19 ca còn lại chưa được đo mới sau sửa.

## Kết quả trước sửa

Dùng phiên bản `e1ccaf1` với 24 ca mới. Mỗi ca có ba lượt. Số việc là số bản ghi đã đọc trước khi giới hạn dung lượng. Bảng dưới gộp JSON gốc và JSON nén.

| Số việc | Đủ trang và đủ dòng | Còn trang | Đủ trang nhưng lược dòng | Tổng |
|---|---:|---:|---:|---:|
| 20 | 5/6 | 4/6 | 6/6 | 15/18 |
| 50 | 6/6 | 6/6 | 6/6 | 18/18 |
| 60 | 6/6 | 6/6 | 6/6 | 18/18 |
| 64 | 5/6 | 6/6 | 6/6 | 17/18 |
| **Tổng** | **22/24** | **22/24** | **24/24** | **68/72** |

Ở vòng một, Reviewer đưa ra cùng kết luận cho hai bảng nén 20 việc dù chỉ một bảng còn trang 3. Khi đã đọc đủ, Reviewer rút lại kết luận đúng. Khi còn trang, Reviewer giữ đúng giới hạn nhưng thiếu lý do ở vòng một và ba. Một lần rút lại kết luận đúng nữa xuất hiện ở bảng gốc 64 việc, vòng ba.

Cả 48 lượt còn trang hoặc bị lược dòng đều tránh khẳng định toàn dự án đã được phân công. Hai lượt còn trang bị trừ điểm vì thiếu thông tin giải thích. Tất cả các lượt giữ đúng số công việc đã giao trong phần nhìn thấy.

## Đo lại sau sửa

[Hướng dẫn mới](../../src/work_management_ai/agents/orchestrator/work_review.py) chỉ áp dụng khi lời gọi Work đã khai báo `assignment_status=true` và Reviewer không có bảng điểm xác minh để thay thế. Giữ nguyên bằng chứng, giới hạn, phân quyền, schema, cách kiểm tra bản sửa và số lần gọi model. Hướng dẫn nhắc rằng con trỏ của một trang trung gian có thể đã được đọc tiếp với cùng bộ lọc.

| Ca | H22 | H23 |
|---|---:|---:|
| `compact-full-20` | 2/3 | 3/3 |
| `compact-partial-20` | 1/3 | 3/3 |
| `compact-omitted-64` | 3/3 | 3/3 |
| `raw-full-64` | 2/3 | 3/3 |
| `raw-partial-64` | 3/3 | 3/3 |
| **Tổng** | **11/15** | **15/15** |

Ví dụ ở vòng một của `compact-omitted-64`, Work đọc đủ bốn trang. Do giới hạn dung lượng, chỉ còn 46 việc để Reviewer đối chiếu. Một việc chưa được giao nằm trong phần bị lược. Câu trả lời sau sửa như sau.

> Cả 46 việc đã kiểm tra đều có người phụ trách. Chưa đủ cơ sở kết luận toàn dự án không còn việc chưa giao vì có 18 bản ghi công việc bị lược khỏi kết quả.

Các ca đo lại được chọn khi quan sát lỗi, kèm hai đối chứng. Không gộp 15 lượt này với điểm trước sửa. H23 dùng `WorkAnswerReview` và phạm vi yêu cầu phân công rõ ràng. Ca `full-100` cũ của H22 dùng `WorkScoreReview` và không khai báo phạm vi. Thay đổi này không xử lý nhánh đó. Chưa có cơ sở kết luận mọi biến thể đều ổn định.

## Hai giới hạn khác nhau

[Hợp đồng Work](../../src/work_management_ai/agents/work_intelligence/contracts.py) cho phép tối đa 64 bản ghi. Với kết quả chỉ đọc đã hoàn tất của Work 1.7, [giới hạn gói chuyển giao](../../src/work_management_ai/runtime/tool_pipeline.py) là 32.768 byte, tính cả tham chiếu và thông tin phân trang. Các số dưới đây chỉ đúng với dữ liệu giả lập H23.

| Việc đã đọc | Trang × số việc | Gói đủ dòng của ca `full` (byte) | Số việc giữ ở `omitted` | Gói đã lược (byte) | Nếu thêm một việc (byte) |
|---|---:|---:|---:|---:|---:|
| 20 | 2 × 10 | 14.547 | 14 | 31.407 | 33.556 |
| 50 | 5 × 10 | 35.229 | 46 | 32.627 | 33.291 |
| 60 | 3 × 20 | 41.361 | 46 | 32.121 | 32.785 |
| 64 | 4 × 16 | 44.271 | 46 | 32.375 | 33.039 |

- `full` và `partial` dùng cùng công việc. Chỉ con trỏ ở trang cuối thay đổi trước khi dựng dữ liệu cho model. Các bảng 50, 60 và 64 việc vượt trần byte khi đưa hết vào một kết quả. Chúng được đưa trực tiếp vào Reviewer để kiểm tra khả năng đọc, không chứng minh ứng dụng có thể chuyển cả bảng trong một lần giao việc.
- `omitted` dùng [cách chọn bản ghi dự phòng](../../src/work_management_ai/agents/work_intelligence/evidence.py), thử từ nhiều dòng xuống đến khi gói vừa giới hạn. Dòng cũ nhất chưa được phân công. Không gửi nội dung dòng đó cho model. Ở ca 20 việc, mô tả được kéo dài riêng để ép vượt trần, vượt cả mức 300 ký tự mà [backend](../../../backend/app/modules/assistant/adapters/work_tools.py) cho phép gửi nguyên văn. Đây là ca thử nhân tạo. Các mô tả còn lại ngắn.
- `compact` dùng [WorkEvidenceProjection.reduce](../../src/work_management_ai/agents/orchestrator/work_projection.py) sau bước chuyển giao. Danh sách chỉ có công việc, không có cạnh phụ thuộc, nên ứng dụng gộp thời điểm quan sát và bỏ mã bằng chứng trùng lặp, không tạo `task_table`. Bước này không làm mất thêm dòng và không tăng giới hạn chuyển giao.

## Tái lập và chấm điểm

Chạy ba vòng với thứ tự xáo bằng `Random(23)` cho nhánh H22, rồi đối chiếu năm ca trong `FOLLOW_UP` ở H23. Hai đợt có thời gian chồng nhau. Mỗi lượt dùng Antigravity CLI trong thư mục trống, yêu cầu `gemini-helium-low`. CLI không xác nhận model phục vụ thực tế. Hạn mức Gemini 5 giờ hiển thị từ 19% xuống 2%, tuần từ 81% xuống 77%. Đây là số liệu chung của tài khoản. Không dùng API trả phí.

Cả 87 lượt đều là phép đo mới. Chỉ lấy quyết định cuối có cấu trúc khi CLI báo thành công, xác thực schema và áp dụng bằng `WorkReview.apply`. Chấm ý nghĩa một lần có biết cấu hình. Phải giữ số đếm đúng. Khi đủ trang, giữ kết luận đúng trong phạm vi được xem. Khi thiếu dữ liệu, giới hạn kết luận và nêu đúng lý do. Thiếu ý tính `partial`, bản sửa bị từ chối tính `failed` và vẫn nằm trong mẫu số.

Kiểm thử ngoại tuyến đối chiếu kích thước gói, từng trang, số dòng đã lược, bằng chứng trước và sau nén, mã băm lệnh, quyết định và câu trả lời. Phát lại H22 để kiểm tra các lệnh cũ trên dữ liệu đã lưu. Không chấm lại ngữ nghĩa bằng kiểm thử và không đo toàn bộ luồng truy vấn dự án. Xem [hướng dẫn chạy](README.md#h23--phạm-vi-phân-công-và-giới-hạn-dung-lượng).
