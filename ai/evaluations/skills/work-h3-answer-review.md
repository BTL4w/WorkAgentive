# H3 · Đối chiếu câu trả lời với bằng chứng Work

[H6](work-h6-answer-review.md) tách cấu hình reasoning của bước kiểm tra khỏi cấu hình dùng khi gọi công cụ. Hợp đồng sửa và điều kiện công bố dưới đây vẫn áp dụng.

[Ca 5, 7 và 8 của v18](v18-synthesis.md) từng có kết luận vượt phạm vi điểm đã đọc, nhầm điều kiện bắt buộc với đường đi chung và quy nguyên nhân chờ cho các việc vẫn đang thực hiện. [H1](work-h1-risk-coverage.md) và [H2](work-h2-blocker-exposure.md) cải thiện dữ liệu đầu vào. Bước kiểm tra trích dẫn hiện có chỉ xác nhận danh tính nguồn. Muốn phát hiện mâu thuẫn trong câu văn còn cần đọc nghĩa của bản nháp.

## Bản thử nghiệm v19

[Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py) giữ prompt tổng hợp và cách trình bày bằng chứng của v18. Khi có kết quả Work hoàn tất với ít nhất hai việc và câu trả lời là một khối Markdown thông thường, Orchestrator yêu cầu cùng model kiểm tra thêm một lần. Câu hỏi làm rõ, kết quả chứa trích dẫn có cấu trúc và trạng thái thao tác được giữ ngoài bước sửa này.

1. Runtime xác minh quyền, độ mới và hợp đồng đầu ra. Bước kiểm tra nhận câu hỏi hiện tại, bản nháp và những kết quả Work, Risk hoàn tất có trong ngữ cảnh tổng hợp. Bản nén được giữ nguyên. Bước này không thể gọi công cụ, đọc thêm dữ liệu hoặc giao việc.
2. [Hợp đồng kiểm tra](../../src/work_management_ai/agents/orchestrator/work_review.py) yêu cầu model xem lại phạm vi dữ liệu, đường phụ thuộc, trạng thái, quan hệ nhân quả và nhận định thiếu căn cứ. Danh sách trống giữ nguyên bản nháp. Mỗi đề nghị sửa phải nêu loại lỗi, mã lượt đọc, đoạn trích và nội dung thay thế. Giới hạn tám đề nghị, mỗi đoạn tối đa 1.000 ký tự.
3. Runtime kiểm tra mã nguồn nằm trong dữ liệu đã gửi và đoạn trích xuất hiện đúng một lần. Các đoạn phải tách biệt. Mọi vị trí đều tính trên bản gốc. Hệ thống áp dụng từ cuối lên đầu để giữ nguyên các đoạn còn lại, rồi kiểm tra lại quyền, độ mới, định dạng và giới hạn trước khi ghi câu trả lời.

Một lượt kiểm tra dùng chung ngân sách số lần gọi, thời gian và đầu vào với lượt điều phối. Hợp đồng có cấu trúc dùng giới hạn byte dự phòng vì bộ đếm dành cho Markdown chưa được hiệu chuẩn cho hợp đồng này. Nếu thiếu ngân sách, hết thời gian, mất quyền hoặc đề nghị sửa sai cấu trúc, lượt dừng với lỗi an toàn. Không công bố bản nháp chưa kiểm tra và không tự chạy lại Work.

## Kết quả và giới hạn

- [Kiểm thử AI](../../tests/test_work_review.py) dùng phản hồi mô phỏng để đối chiếu bản nháp và kết quả đã lưu, gồm cả trường hợp giữ nguyên, sửa hoặc xóa một đoạn, nguồn sai, trích dẫn mơ hồ, đoạn chồng lấn, mất quyền và hết ngân sách. Với cùng dữ liệu, ca nhiều việc dùng ba lượt model ở v18 và bốn lượt ở v19. Cả hai gọi công cụ hai lần.
- [Kiểm thử worker PostgreSQL](../../../backend/tests/test_orchestrator_tool_loop_worker_integration.py) khởi động lại sau khi Work đã trả kết quả, tắt cờ thử nghiệm, rồi chạy tiếp theo phiên bản đã lưu. Ca v19 ghi đúng câu trả lời đã sửa, chỉ gọi Work một lần và đóng các khoản ngân sách. Thu hồi quyền ngăn xuất bản.
- Kiểm tra mã lượt đọc và vị trí đoạn trích không chứng minh nội dung thay thế đúng. Cùng model có thể bỏ sót mâu thuẫn hoặc sửa sai một nhận định đúng. [Đối chứng live](v19-live.md) ghi nhận các lần sửa đúng về đường đi và phạm vi dữ liệu, đồng thời cho thấy bước kiểm tra có thể hết token trước khi trả kết quả. Giữ v19 tắt mặc định.

## Bật thử và quay lui

Mặc định `APP_ORCHESTRATOR_REVIEW_ORGANIZATIONS=[]`. Khi chạy thử, API và worker cần hỗ trợ v19 và dùng cùng danh sách UUID tổ chức. Chỉ áp dụng cho lượt mới đủ điều kiện điều phối điều tra và chính sách Work 1.7. Thứ tự ưu tiên là v19, v18, v17 rồi v16. Xóa tổ chức khỏi danh sách v19 để ngừng nhận lượt mới theo bản này. Tiếp tục phục vụ lượt đã ghim phiên bản cho đến khi hoàn tất.

Chạy từ checkout chính với `APP_DATABASE_URL` trỏ tới PostgreSQL kiểm thử riêng đã áp dụng migration.

```bash
(cd ai && .venv/bin/python -m pytest -q tests/test_work_review.py)
(cd backend && RUN_POSTGRES_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_orchestrator_driver_admission.py tests/test_orchestrator_tool_loop_worker_integration.py::test_work_release_recovery_across_rollback)
```
