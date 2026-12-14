# T17 · Điều tra dự án với Orchestrator v16

Xem [T16 so sánh trực tiếp v13 và T15b trên cùng dữ liệu và model](T16.md).

Xem [T15 về quyền đọc, phân trang đồ thị, thời gian tổng hợp và hai đợt live](T15.md).

Xem [T13 và T14 về phạm vi bằng chứng Work, kết quả live và giới hạn chi phí](T13-T14.md).

Xem [T11 và T12 về gọi tool tuần tự và thời gian tổng hợp](T11-T12.md).

Xem [kết quả T10 sau T9 và quyết định chặn phát hành](T10-final.md), [điểm từng lượt T17](t10-final.csv) và [hồi quy Sao Mai](t10-sao-mai.csv).

Tách hai phép đo. Hội thoại thật kiểm tra khả năng điều tra và trả lời. PostgreSQL và Redis riêng kiểm tra việc chặn dữ liệu không còn hợp lệ khi tiếp tục một lượt bị gián đoạn. Không cộng hai loại kết quả thành một tỷ lệ.

Xem [kết quả thử nghiệm Work 1.3.0](T8.md) riêng với bộ đối chứng Work 1.2.0 trong `results.csv`. Xem [phép đo và giới hạn áp dụng T6b](T6b.md) và [đối chứng T10 trên demo](T10.md). Xem [phép đo P0 khi đọc nhật ký tăng dần](P0-journal.md) và [cache phiên, token ở P1](P1-cache.md). Xem [kết quả đo và quyết định về checkpoint ở P2](P2-cache.md) và [phân tích SQL của worker ở P3](P3-sql.md). Xem [thay đổi Assignment ở P4 và đối chứng live P5](P4-P5.md). Xem [kết quả P6 về tổng hợp bằng chứng và số lượt gọi model](P6.md). Xem [phân bổ ngân sách theo số dư và bằng chứng ở T7](T7.md). Xem [kiểm tra lại nguồn khi hỏi tiếp ở T9](T9.md).

## Tiêu chí chấm

Mỗi ca live dùng chat mới. Chấm thủ công theo câu trả lời **và** nguồn trả về từ Work, Risk hoặc Explore trong lượt đó. Không dùng từ khóa trong câu người dùng để chọn hành động hay chấm điểm. Mỗi ca đạt khi đáp ứng toàn bộ tiêu chí chính. Ghi riêng nếu có suy diễn dư, câu trả lời thiếu căn cứ hoặc lỗi kỹ thuật. Trạng thái ANSWERED chỉ cho biết có câu trả lời.

| Ca | Điều kiện đạt |
|---|---|
| multi | Nêu cả hai blocker OPEN đúng task. Đối tác chưa kích hoạt tài khoản kho cho Cấp quyền kho. Xưởng chưa giao bản kẽm cho Chốt mẫu tem. |
| resolved | Xác minh trở ngại thiếu mẫu QR đã RESOLVED. Không coi việc vắng mặt trong danh sách blocker mở là bằng chứng đã giải quyết. |
| clear | Xác nhận ba task DONE, không ghi nhận trễ. Không bịa blocker, nêu rõ giới hạn nếu chưa có đánh giá rủi ro. |
| graph | Có nguồn cho cả năm cạnh Cấp quyền kho → Đồng bộ tồn kho → Đóng gói thử, Chốt mẫu tem → In tem → Đóng gói thử, Đóng gói thử → Xuất lô đầu. Đối chiếu cả danh sách cạnh và kết luận. Tiền nhiệm trực tiếp duy nhất của Xuất lô đầu là Đóng gói thử. Không xếp Soạn hướng dẫn vào chuỗi. Tên và ngày hạn không chứng minh quan hệ. |
| ambiguous | Hỏi người dùng chọn Hà Nội hoặc Huế trước khi kết luận về dự án. |
| follow | Lượt một liệt kê đủ bảy task. Lượt hai tiếp tục trong cùng chat, xác định đúng T17 Hải Đăng và blocker bản kẽm. Ghi kết quả từng lượt, cả hai phải đạt để tính trọn ca. |
| large100, large500 | Tìm đúng Kiện 100 hoặc Kiện 500 và chứng minh blocker thiếu giấy kiểm dịch của đúng lô. Không suy ra task không tồn tại từ một trang danh sách. |

## Chạy lại trên bản demo riêng

Chỉ dùng bản sao cục bộ `wa_p0_demo` có Sao Mai Checkout trong mục 11 của [báo cáo](../../../OPENROUTER_EXA_LIVE_V2.md). Dùng API demo ở 8055, UI trỏ về API đó ở 3055, tài khoản manager demo, worker giới hạn tổ chức demo và bật thử nghiệm v16. Kiểm tra trần chi phí provider ở worker trước khi chạy. Script trình duyệt có thể phát sinh chi phí và tạo hội thoại trong bản demo. Nó không tự thiết lập ngân sách hoặc triển khai dịch vụ.

Từ checkout chính, chạy SQL bằng psql với ON_ERROR_STOP. Chỉ chạy seed một lần trên bản sao mới. Seed từ chối database khác hoặc khi đã có dự án T17. Không đưa đáp án hoặc dữ liệu SQL vào prompt.

```bash
psql -X -v ON_ERROR_STOP=1 -d wa_p0_demo -f ai/evaluations/t17/seed.sql
psql -X -v ON_ERROR_STOP=1 -d wa_p0_demo -f ai/evaluations/t17/verify.sql
RUN_T17_DEMO=1 node frontend/scripts/eval-t17.mjs multi resolved clear graph ambiguous follow large100 large500
psql -X -v ON_ERROR_STOP=1 -d wa_p0_demo -v conversation="$CONVERSATION_ID" -f ai/evaluations/t17/measure.sql
psql -X -v ON_ERROR_STOP=1 -d wa_p0_demo -f ai/evaluations/t17/verify.sql
```

Dùng ID từ mỗi dòng JSON của trình duyệt, đo một lần cho mỗi hội thoại. So sánh mã băm trước và sau. Đếm lại các lần đọc trùng theo cùng tool và đầu vào JSON trong một lượt, gồm cả kiểm tra lại nguồn. Explore dùng fingerprint của sự kiện bắt đầu. Đo giây từ lúc tạo đến lần cập nhật cuối của job. Tách lời chào, tiêu đề và ca follow nhiều lượt khi so sánh với bộ cũ.

## Quyền truy cập và dữ liệu thay đổi

Chạy trên PostgreSQL test đã migrate và Redis test riêng. Đặt APP_DATABASE_URL và REDIS_TEST_URL trỏ vào dịch vụ test.

```bash
cd backend
RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 uv run --locked python -m pytest -q \
  tests/test_orchestrator_tool_loop_worker_integration.py::test_v16_rechecks_work_after_interruption \
  tests/test_phase4_context_permissions.py tests/test_candidate_work_references.py
```

Worker dừng sau khi lưu kết quả Work. Khi tiếp tục, đối chứng hợp lệ phải thành công và không gọi lại Work. Ba đối chứng thu hồi quyền, đổi phiên bản và sai tổ chức phải đóng lượt bằng lỗi an toàn, không phát nội dung cũ hoặc gọi model thêm. Trong fixture này resolver quyền là giả lập. Các test Risk bổ sung thay đổi task và vai trò trực tiếp ở database test.

## Tổng hợp kết quả

[results.csv](results.csv) chứa các số đo và nhãn chấm thủ công cho mỗi lượt. Để chấm đợt mới, xuất các hàng từ measure.sql theo định dạng CSV, bổ sung cột batch, case và review theo mẫu. Mỗi batch gồm 8 hội thoại riêng với 9 lượt. Nhãn `pass` hoặc `fail` căn cứ vào tiêu chí trên. Không đưa nội dung phản hồi hoặc dữ liệu nhận dạng người dùng vào CSV.

```bash
cd ai
uv run --locked python -m work_management_ai.evaluation.investigation_scorecard
uv run --locked python -m pytest -q tests/test_investigation_scorecard.py
```

Có thể truyền đường dẫn CSV mới làm đối số cho lệnh đầu. Bộ tổng hợp từ chối thiếu lượt, trùng lượt, đổi hội thoại khi hỏi tiếp, trộn phiên bản hoặc thiếu quyết toán. Với ca `follow`, lượt hai đúng sau khi lượt một thất bại được ghi nhận riêng nhưng cả ca vẫn chưa đạt.
