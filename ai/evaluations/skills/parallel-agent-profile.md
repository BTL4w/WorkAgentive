# Thời gian xử lý một lượt Work và Risk

Đo trên `main` sau `a1e0fb9`. Chỉ thêm mã đo trong bộ kiểm thử. Giữ nguyên cấu hình ứng dụng, quyền, ngân sách, đường gọi model và cách khôi phục của [T4](parallel-agent-t4.md).

**Kết luận.** Ưu tiên giảm số lần truy vấn khi kiểm tra lại dự án và task. Trong ba luồng độc lập, xác minh chiếm 34–45% thời gian toàn lượt. Chưa có cơ sở mở thêm nhóm hay bật mặc định. Mẫu nhỏ này dùng để tìm nơi cần tối ưu, không thay kết quả 160 lượt của T4.

## Cách đo

Chạy riêng từng luồng trên PostgreSQL thử nghiệm đã nâng lên `0065_risk_pair_recovery`. Dùng dữ liệu tổng hợp, phiên bản và model mô phỏng của T4. Thứ tự từng cặp lần lượt là tắt trước, bật trước, tắt trước. Mỗi lượt dùng một tổ chức và hội thoại mới. Khác với đợt T4 chạy bốn tiến trình, lần này chỉ một tiến trình đo hoạt động tại một thời điểm. Có chạy một số kiểm tra mã và kiểu dữ liệu trên cùng máy. Không so trực tiếp thời gian tuyệt đối giữa hai đợt.

Từ `backend` với `APP_ENVIRONMENT=test`, `RUN_POSTGRES_INTEGRATION=1`, `APP_DATABASE_URL` trỏ đến cơ sở dữ liệu thử nghiệm riêng, chạy lần lượt các lệnh sau.

```bash
for scenario in work-work work-risk risk-risk dependent; do
  .venv/bin/python -m tests.parallel_t4 "$scenario" --trials 3 --profile || exit 1
done > /tmp/parallel-agent-profile.jsonl
.venv/bin/python -m tests.parallel_t4 work-risk --trials 2 --access-detail > /tmp/parallel-agent-access.jsonl
```

[Đồng hồ đo](../../../backend/tests/parallel_profile.py) chỉ bao quanh `run_once`, loại thời gian tạo và hậu kiểm dữ liệu. Đo bằng `perf_counter`, gộp các khoảng chồng lấn trong cùng chỉ số. Bộ đếm SQL ghi số lần SQLAlchemy chuẩn bị thực thi lệnh qua cursor, không lưu câu lệnh, tham số hoặc dữ liệu trả về. Chạy riêng vì các hàm đo và listener được cài trong phạm vi tiến trình. Có thể kiểm tra lại các biên nhận mà không chạy worker bằng `.venv/bin/python -m pytest -q tests/test_parallel_profile.py`.

## Thời gian theo bước

[24 lượt đo](parallel-agent-profile.jsonl). Đơn vị ms, lấy trung vị từng cột trên ba lượt. Các trung vị không nhất thiết cộng lại thành trung vị toàn lượt.

| Luồng | Cờ | Toàn lượt | Chuẩn bị | Bước gọi model | Thực thi tool | Tiếp nhận và kiểm tra kết quả | Ngoài các bước |
|---|---|---:|---:|---:|---:|---:|---:|
| work-work | Tắt | 6583 | 1558 | 830 | 2857 | 511 | 877 |
| work-work | Bật | 6560 | 1258 | 880 | 2902 | 545 | 902 |
| work-risk | Tắt | 10812 | 3052 | 1214 | 4773 | 680 | 909 |
| work-risk | Bật | 9846 | 2370 | 1302 | 4602 | 800 | 947 |
| risk-risk | Tắt | 8009 | 1916 | 880 | 3768 | 519 | 878 |
| risk-risk | Bật | 7392 | 1473 | 899 | 3568 | 571 | 891 |
| dependent | Tắt | 5577 | 1135 | 670 | 2527 | 417 | 848 |
| dependent | Bật | 5743 | 1077 | 700 | 2654 | 396 | 857 |

Các cột lần lượt đo `prepare_step`, `call_model`, `execute_tool`, tổng `observe_result` và `verify_final`, rồi phần thời gian còn lại của worker. Bước gọi model bao gồm các kiểm tra và xử lý quyết định. Thời gian chỉ dành cho gateway mô phỏng nằm trong cột Mock bên dưới.

## Chi phí nằm bên trong các bước

Mỗi cột đo một phần của các bước trên. Ví dụ xác minh quyền và bằng chứng diễn ra cả lúc dựng lịch sử, khi gọi model và trong lúc chạy tool. Không cộng thời gian này với tổng thời gian tool.

| Luồng | Cờ | Các nhánh (ms) | Chạy trùng (ms) | Xác minh (ms) | % lượt | Lần xác minh | SQL xác minh | SQL tổng | Mock (ms) | Đọc payload (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| work-work | Tắt | 1277 | 0 | 2236 | 34 | 78 | 2154 | 3922 | 34 | 220 |
| work-work | Bật | 1116 | 922 | 2516 | 38 | 79 | 2033 | 3708 | 30 | 246 |
| work-risk | Tắt | 2352 | 0 | 4533 | 42 | 102 | 3420 | 5760 | 47 | 364 |
| work-risk | Bật | 2093 | 1213 | 4504 | 45 | 100 | 3205 | 5436 | 38 | 390 |
| risk-risk | Tắt | 2013 | 0 | 2948 | 37 | 82 | 2643 | 4767 | 32 | 242 |
| risk-risk | Bật | 1755 | 885 | 3005 | 41 | 81 | 2349 | 4352 | 28 | 251 |
| dependent | Tắt | 1232 | 0 | 1619 | 29 | 60 | 1485 | 3047 | 25 | 168 |
| dependent | Bật | 1299 | 0 | 1599 | 28 | 60 | 1485 | 3047 | 28 | 166 |

“Các nhánh” tính thời gian có ít nhất một `BackendDelegationTool.execute` hoạt động, gồm cả Work chuẩn bị đích. “Chạy trùng” là tổng thời gian từng nhánh trừ phần hợp các khoảng. “Xác minh” đo [CandidateAccess.assert_refs](../../../backend/app/modules/assistant/adapters/candidate_access.py), gồm kiểm tra thành viên, quyền xử lý job, chính sách skill và đọc lại các nguồn đã dùng. Tỷ lệ lấy trung vị của từng tỷ số trên toàn lượt. “Đọc payload” đo `PostgreSQLToolLoopRecorder.get_payload`.

## Phân tích Work + Risk

[Bốn lượt đo sâu](parallel-agent-access.jsonl) dùng cùng fixture với hai dự án và bốn task. Bảng ghi số lần gọi trong một lượt và khoảng thời gian quan sát qua hai lượt mỗi chế độ. Các số chỉ tính bên trong `assert_refs`.

| Kiểm tra | Tắt, lần | Bật, lần | Tắt, ms | Bật, ms | SQL khi bật |
|---|---:|---:|---:|---:|---:|
| Dự án qua `read_project` | 180 | 176 | 1261–1325 | 1288–1490 | 1232 |
| Task qua `get_task` | 228 | 182 | 777–822 | 671–838 | 728 |
| Risk qua `read_many` | 22 | 23–24 | 377–393 | 431–445 | 345–360 |
| Chính sách skill qua `read` | 102 | 100 | 324–349 | 354–424 | 300 |
| Kiểm tra khác trong `assert_refs` | — | — | — | — | 600 |

Chỉ riêng dự án và task đã chiếm 1.960 trong 3.205–3.220 lần thực thi SQL khi xác minh ở chế độ bật. Các con số đếm lần đọc lại, không đếm tài nguyên khác nhau. [Dịch vụ đọc dự án](../../../backend/app/modules/assistant/application/context_service.py) xác minh lại thành viên rồi tải dự án. Khi có release skill, mỗi lần kiểm tra đều xét lại cả các nguồn trước đó. Trong đó, [lịch sử](../../src/work_management_ai/runtime/session_history.py) cần kiểm tra quyền trước khi đọc payload. `CandidateAccess.revalidate` chạy 50 lần khi tắt, 39 lần khi bật. Thời gian của nó đã bao gồm các kiểm tra bên trong nên không cộng thêm vào bảng.

## Vì sao thời gian trùng không chuyển hết thành thời gian tiết kiệm?

Với Work + Work, trung vị tổng thời gian đo riêng hai nhánh tăng từ 1.277 lên 2.030 ms. Dù hai nhánh trùng 922 ms, thời gian có nhánh đang thực thi chỉ giảm từ 1.277 xuống 1.116 ms. Toàn lượt giảm 23 ms trong mẫu này. Các số đo chưa phân biệt được chờ khóa, chờ kết nối và tranh chấp CPU. Không thể quy toàn bộ chênh lệch cho PostgreSQL.

**Thử nghiệm tiếp theo.** Đọc theo lô các dự án và task trong phạm vi một lần xác minh, qua dịch vụ ứng dụng với cùng điều kiện quyền, tenant, phiên bản và fingerprint. Giữ các lần kiểm tra ở từng ranh giới hành động và trước khi công bố. Không dùng lại quyền hoặc dữ liệu cũ giữa hai lần kiểm tra. So sánh số lệnh SQL, trung vị và p95, đồng thời kiểm tra các ca thu hồi quyền và thay đổi dữ liệu giữa lượt. Chưa thay đổi mã phục vụ.

Kết quả lần đo tiếp theo có trong [Xác minh dự án và task theo lô](batch-verification.md).
