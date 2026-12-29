# T7 · Giảm dữ liệu đọc khi quyết toán ngân sách

**Giảm 31,5–37,6% số dòng sổ ngân sách trả về và 20–21 lệnh SQL mỗi lượt.** Chưa có bằng chứng thời gian toàn lượt giảm ổn định. Giữ mặc định tuần tự.

## Kết quả

[36 lượt](parallel-agent-t7.jsonl), trung vị ba lượt mỗi ô, từ mã gốc (`baseline`) đến mã cuối (`bound`). Số dòng cộng dồn các lần gọi `usage_entries`, kể cả đọc lại cùng một khoản. SQL ngoài xác minh loại trừ các truy vấn trong `assert_refs` vì số lần kiểm tra Risk thay đổi theo thứ tự kết thúc nhánh. Thời gian đọc và ghi đo riêng trong kho dữ liệu, không bao gồm toàn bộ giao dịch.

| Luồng | Cờ | Dòng đọc | SQL ngoài xác minh | Đọc (ms) | Ghi quyết toán (ms) | Worker (ms) |
|---|---|---:|---:|---:|---:|---:|
| Risk + Risk | Tắt | 961 → 653 | 2124 → 2103 | 158 → 149 | 226 → 163 | 7670 → 8114 |
| Risk + Risk | Bật | 932 → 582 | 2003 → 1983 | 183 → 196 | 302 → 231 | 7326 → 7146 |
| Work + Risk | Tắt | 953 → 653 | 2340 → 2319 | 147 → 155 | 216 → 182 | 7617 → 8125 |
| Work + Risk | Bật | 906 → 572 | 2231 → 2211 | 189 → 203 | 309 → 268 | 7868 → 8123 |

Bản trung gian (`dynamic`) dựng lại truy vấn theo từng lần đọc, với trung vị lần lượt 187, 229, 184 và 218 ms theo thứ tự bảng. Dùng lại cấu trúc truy vấn giảm thời gian đọc so với bản trung gian ở cả bốn nhóm. So với mã gốc, ba nhóm vẫn đọc chậm hơn và ba nhóm mất nhiều thời gian toàn lượt hơn. Giữ thay đổi vì giảm lượng dữ liệu, lượt truy vấn và thời gian ghi ở cả bốn nhóm. Chưa suy ra hiệu quả với nhà cung cấp thật.

Khi bật, trung vị tổng thời gian chờ khóa job theo nhật ký PostgreSQL giảm từ 447 xuống 375 ms ở Risk + Risk và từ 424 xuống 413 ms ở Work + Risk. Không gán thời gian chờ khóa cho bản trung gian vì có kiểm thử đồng thời trên cùng cụm. Cả 36 lượt trả đúng ba nguồn, không retry hay sửa quyết định. Số lần kiểm tra quyền, gọi model, tool, handoff và token khớp từng cặp trước và sau.

## Thay đổi và phạm vi an toàn

Sau [T6](parallel-agent-t6.md), đo thử sáu lượt song song, ba lượt mỗi ca. Trong các nhánh chuyên gia, trung vị tổng thời gian từ khi lần kiểm tra khóa job đầu tiên của giao dịch trả về đến khi giao dịch kết thúc là 361 ms cho đặt trước ngân sách và 202 ms cho quyết toán. Đây là số đo gần đúng, gồm cả thời gian chạy xen kẽ của nhánh khác. Phép đo dùng móc tạm trên `lock_job_expiry`, `assert_job_claim` và sự kiện kết thúc giao dịch ngoài cùng của SQLAlchemy.

Trước đây, [dịch vụ ngân sách](../../../backend/app/modules/assistant/application/session_usage_service.py) tải mọi khoản của run khi quyết toán một thao tác. [Kho dữ liệu](../../../backend/app/modules/assistant/adapters/session_usage_repository.py) còn đọc lại khoản đó ngay trước khi ghi.

- Khi quyết toán, lấy đúng khoản theo tổ chức, run và thao tác, kể cả khoản đã đóng để xử lý yêu cầu lặp. Lấy cả các khoản chưa đóng trỏ đến khoảng thời gian này để chặn kết thúc sớm.
- Đọc trực tiếp các trường của `UsageEntry`. Dùng lại cấu trúc truy vấn với tham số mới ở mỗi lần đọc. Không lưu kết quả giữa các lần kiểm tra. Đặt trước và tính số dư vẫn đọc đầy đủ sổ.
- Ghi quyết toán bằng `UPDATE … RETURNING` trong giao dịch đã khóa. Giữ kiểm tra quyền, hạn dùng, chủ sở hữu job, tính bất biến của biên nhận và giới hạn ngân sách. Không đổi migration, đường gọi model hoặc cấu hình song song.

## Đo lại

Dùng thiết lập [T6](parallel-agent-t6.md) với PostgreSQL 16.2 riêng, worker thật và model mô phỏng. Từ `backend`, chạy từng ca trên cùng máy, ba cặp đảo thứ tự. Để đo bản gốc tại `9eb66ba`, áp dụng riêng phần đếm dòng từ [bộ đo](../../../backend/tests/parallel_profile.py). Mỗi phiên bản chạy trong tiến trình mới. Thứ tự đo là bản gốc, bản dựng truy vấn mỗi lần, rồi bản dùng tham số. Có chạy kiểm thử và kiểm tra kiểu trong một phần thời gian đo. Thứ tự phiên bản, tải máy và thứ tự hoàn tất của hai nhánh có thể ảnh hưởng số liệu.

```bash
.venv/bin/python - <<'PY'
import asyncio
from tests.parallel_t4 import compare

async def run():
    for case in ("risk-risk", "work-risk"):
        await compare(case, 3, access_detail=True)

asyncio.run(run())
PY
```

Chạy `.venv/bin/python -m pytest -q tests/test_parallel_profile.py` để đối chiếu biên nhận ngoại tuyến. Chạy `.venv/bin/python -m pytest -q tests/test_orchestrator_usage_integration.py` trên PostgreSQL thử nghiệm để kiểm tra ngân sách, quyền, lặp yêu cầu, hết hạn, giao dịch đồng thời và khôi phục.

Xem [T8 · Thiết lập quyền trên dự án và task](parallel-agent-t8.md) để đối chiếu chi phí đọc dữ liệu Work.
