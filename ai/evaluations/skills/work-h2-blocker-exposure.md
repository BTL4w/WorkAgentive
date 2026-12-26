# H2 · Điều kiện hoàn thành và rủi ro từ blocker

Trong [đợt đánh giá v18](v18-synthesis.md), ca 7 gán sandbox cho mọi đường tới triển khai. Ca 8 suy rộng nguyên nhân chờ ngân hàng sang các việc phía sau. Bộ đếm đường đi đã tính đúng, nhưng khi lịch sử chuyển sang dạng bảng, Orchestrator có thể chỉ còn các cạnh để tự suy ra kết quả.

## Dữ liệu gửi cho Orchestrator

[WorkEvidenceProjection](../../src/work_management_ai/agents/orchestrator/work_projection.py) dùng lại thứ tự tô pô và bộ đếm đường qua từng tổ tiên. Khi chạy v18, `work_coverage.blocker_exposure` nhóm các việc chưa hoàn thành theo việc có blocker đang mở. Mỗi nhóm ghi riêng trạng thái công việc và trạng thái các blocker `OPEN` hoặc `ACKNOWLEDGED` chưa lưu trữ. Chỉ ghép bằng ID trong cùng kết quả Work và cùng tổ chức. Tên việc dùng để hiển thị.

- `ALL_PREDECESSORS_REQUIRED` cho biết mọi đầu vào đều cần cho việc hoàn thành. Một đầu vào có thể chỉ xuất hiện trên một số đường từ gốc tới đích.
- `downstream_risk_only` ghi trạng thái từng việc phụ thuộc, số đường qua việc có blocker, tổng số đường và cờ `on_every_path`. Quan hệ phụ thuộc chỉ cho thấy rủi ro. Muốn kết luận một việc đã dừng hoặc chậm vì nguyên nhân cụ thể, cần bằng chứng riêng cho việc đó.
- Trong Sao Mai Checkout, sandbox và callback đều là `IN_PROGRESS`. Blocker mở gắn với sandbox. Có sáu việc phía sau có thể chịu ảnh hưởng. Sandbox nằm trên 1/1 đường tới callback và 2/3 đường tới từng đích nghiệm thu, triển khai.

Đồ thị phải đủ trang, thuộc một dự án, có đầu mút rõ ràng, tên phân biệt và không có chu trình. Các bản dùng chung bộ đếm đều bỏ tóm tắt đồ thị khi trùng cạnh. H2 còn yêu cầu phiên bản nguồn rõ ràng và đủ trạng thái trên đồ thị. Bảng vượt 1.024 byte khi mã hóa JSON được bỏ toàn bộ. Việc thiếu bảng không chứng minh dự án hết blocker.

## Kiểm tra ngoại tuyến

[Kiểm thử đồ thị](../../src/work_management_ai/agents/orchestrator/tests/test_work_projection.py) đối chiếu từng cặp nguồn và đích với phép liệt kê đường đi trên cả 63 tập cạnh khác rỗng theo một thứ tự bốn đỉnh. [T9](../../tests/test_work_t9.py) kiểm tra ca 7 và 8 tại đầu vào model. [Replay](../../tests/test_context_replay.py) giải mã các bảng và so các trường với từng tham chiếu gốc.

| Replay v18 | Trần lịch sử (byte) | Trước → sau (byte) | Việc / cạnh / blocker còn lại | Bảng H2 |
|---|---:|---:|---:|---|
| board23 | 24.573 | 36.074 → 23.163 | 10 / 11 / 2 | Có |
| board24 | 24.573 | 37.460 → 24.485 | 10 / 11 / 2 | Có |
| board24 | 24.000 | 37.460 → 23.802 | 10 / 11 / 2 | Bỏ trước khi cắt dữ liệu |
| board24 | 22.000 | 37.460 → 21.935 | 5 / 3 / 2 | Phạm vi một phần |

[Runtime](../../src/work_management_ai/runtime/session_history.py) thử thêm một lần mã hóa bỏ bảng H2 khi cần giữ đủ bằng chứng. Giữ nguyên ngân sách, prompt và số lần gọi công cụ, model trong replay. Số byte lịch sử không đo số token hay chất lượng văn bản cuối. [Đối chứng live ca 7 và 8](v19-live.md) ghi nhận báo cáo đúng số đường đi nhưng vẫn quy toàn bộ chậm trễ cho ngân hàng. Giữ v18 tắt mặc định.

Chạy lại từ thư mục `ai` với lệnh sau.

```bash
.venv/bin/python -m pytest -q -m 'not live_provider' tests/test_work_live.py tests/test_work_t9.py tests/test_context_replay.py tests/test_checkout_history.py src/work_management_ai/agents/orchestrator/tests tests/runtime/test_tool_loop_history.py
```
