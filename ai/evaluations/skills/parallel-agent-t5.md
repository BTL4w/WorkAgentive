# T5 · Đánh giá chạy song song sau xác minh theo lô

**Giữ mặc định tuần tự.** Work + Work cải thiện nhiều nhất, giảm 12,2% thời gian trung vị. Cả ba nhóm độc lập đều có p95 thấp hơn khi bật, nhưng chưa nhóm nào đạt [mục tiêu giảm trung vị 20%](parallel-agent-delegation-implementation-plan.md). Chưa mở rộng phạm vi tổ chức.

## Thời gian worker

[160 lượt đo](parallel-agent-t5.jsonl), mỗi ca có 20 cặp. Mũi tên chỉ từ tắt sang bật. Mỗi cột thời gian tính riêng cho từng chế độ, theo ms. p95 là giá trị thứ 19 trong 20 số tăng dần. Tỷ lệ tính trước khi làm tròn. Cột cuối đếm các cặp cùng số thứ tự mà lượt bật nhanh hơn lượt tắt.

| Luồng | Trung vị | Giảm trung vị | p95 | Thay đổi p95 | Bật nhanh hơn |
|---|---:|---:|---:|---:|---:|
| Work + Work | 7119 → 6250 | 12,2% | 7679 → 6897 | −10,2% | 19/20 |
| Risk + Risk | 8912 → 8393 | 5,8% | 9704 → 9487 | −2,2% | 18/20 |
| Work + Risk | 9343 → 9021 | 3,4% | 10387 → 9535 | −8,2% | 17/20 |
| Phụ thuộc | 6431 → 6540 | −1,7% | 7159 → 7099 | −0,8% | 7/20 |

## SQL và thời gian xác minh

Trung vị mỗi lượt. SQL xác minh nằm trong SQL tổng. Thời gian nhánh tính hợp các khoảng thực thi, kể cả bước Work lấy đích. Thời gian trùng là phần hai nhánh cùng hoạt động. Xác minh có thể diễn ra bên trong nhánh nên không cộng các cột thời gian.

| Luồng | SQL tổng | SQL xác minh | Nhánh (ms) | Trùng (ms) | Xác minh (ms) | Đọc payload (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Work + Work | 3143 → 2994 | 1375 → 1319 | 1448 → 1112 | 0 → 1011 | 1957 → 2079 | 264 → 255 |
| Risk + Risk | 4527 → 4101 | 2403 → 2098 | 2284 → 1976 | 0 → 1004 | 3402 → 3347 | 268 → 253 |
| Work + Risk | 4525 → 4376 | 2185 → 2145 | 2103 → 1946 | 0 → 977 | 2991 → 3465 | 357 → 358 |
| Phụ thuộc | 2895 → 2895 | 1333 → 1333 | 1498 → 1493 | 0 → 0 | 1970 → 1966 | 188 → 190 |

Work + Risk có 977 ms chạy trùng nhưng thời gian có nhánh hoạt động chỉ giảm 157 ms. Thời gian xác minh tăng 474 ms dù giảm 40 lệnh SQL. Khi bật, trung vị tỷ lệ thời gian xác minh trên toàn lượt đạt 38,7% với Work + Risk và 40,1% với Risk + Risk. **Ưu tiên đo tiếp** thời gian chờ kết nối, chờ khóa và thực thi truy vấn khi xác minh Risk ở cả hai chế độ. Dữ liệu hiện tại chưa phân biệt các nguyên nhân này. Giữ nguyên các lần kiểm tra quyền và độ mới.

## Kiểm tra kết quả và ngân sách

| Luồng | Gọi model tắt → bật | Tool | Handoff | Token vào/ra tắt → bật |
|---|---:|---:|---:|---:|
| Work + Work | 6 → 5 | 6 | 2 | 3000/480 → 2500/400 |
| Risk + Risk | 8 → 7 | 9 | 3 | 4000/640 → 3500/560 |
| Work + Risk | 8 → 7 | 9 | 3 | 4000/640 → 3500/560 |
| Phụ thuộc | 6 → 6 | 6 | 2 | 3000/480 → 3000/480 |

Mỗi lần gọi mô phỏng ghi 500 token vào, 80 token ra và 0 USD. Ba nhóm độc lập tiết kiệm một lần gọi Orchestrator. Số tool tính cả handoff. Chưa đo được mức thay đổi chi phí thực so với trần tăng 10%, lỗi HTTP 400, chất lượng quyết định của model thật hoặc toàn bộ hội thoại Sao Mai. Ca phụ thuộc dùng Pilot A.

Cả 160 run đều kết thúc với `ANSWERED`, mỗi job thực thi đúng một lần. [Hậu kiểm](../../../backend/tests/parallel_t0.py) xác nhận 400 nhánh đúng nguồn theo dữ liệu mẫu và các khoản giữ ngân sách đã đóng. Không có retry, sửa quyết định hoặc kết quả một phần. Đối chiếu `tool.started` và `tool.completed` trong PostgreSQL theo run ID, invocation ID và thứ tự sự kiện cho thấy cả 60 cặp độc lập bật cờ có hai nhánh cùng hoạt động. 60 lượt đối chứng chạy tuần tự. Cả 40 lượt phụ thuộc đều hoàn thành Work trước khi bắt đầu Risk.

**Một lần không nhận được job.** Ở cặp 14 của ca phụ thuộc, cờ bật, `run_once` trả về `False` và tiến trình đo dừng. PostgreSQL ghi run `0cbf5680-7f1d-431f-a11c-40e9998c9e39` ở `QUEUED`, job có `attempt_count=0`. Chưa xác định được nguyên nhân. Dùng mã tạm để nạp lại ID của dữ liệu thử và phiên bản đã ghim, bỏ qua tạo dữ liệu và gửi tin nhắn, rồi cho worker nhận chính job đó qua đường xử lý cũ. Các lượt còn lại dùng hàm đo gốc. Giữ lượt này trong mẫu. Từ lúc tạo run đến lúc bắt đầu là 37,10 giây, đến khi hoàn tất là 43,70 giây, gồm thời gian khôi phục bộ đo. Bảng tính 6.804 ms của lần worker nhận và xử lý job, theo cùng phạm vi đo với các lượt khác. Bộ đếm retry của model không bao gồm lần thăm dò hàng đợi này.

## Cách đo lại

Ngày 29/12/2026 trên `main` tại `286a442`. [Bộ đo T4](../../../backend/tests/parallel_t4.py) dùng worker thật, [dữ liệu Pilot A và B](parallel-agent-t0.md) và model mô phỏng. Cả hai chế độ đều xác minh theo lô. Mỗi lượt tạo mới tổ chức, hội thoại và run. Cờ tắt dùng v21. Cờ bật dùng v22 cho Work + Work, v23 cho Risk + Risk và v24 cho hai ca còn lại. Trong 20 cặp mỗi ca, lượt tắt chạy trước ở cặp lẻ, lượt bật chạy trước ở cặp chẵn.

Từ `backend`, đặt `APP_ENVIRONMENT=test`, `RUN_POSTGRES_INTEGRATION=1`, `APP_DATABASE_URL` trỏ đến PostgreSQL 16.2 thử nghiệm riêng ở migration `0065_risk_pair_recovery`. Bốn tiến trình dùng chung máy và cơ sở dữ liệu.

```bash
out=$(mktemp -d)
for scenario in work-work risk-risk work-risk dependent; do
  .venv/bin/python -m tests.parallel_t4 "$scenario" --trials 20 --profile > "$out/$scenario.jsonl" &
done
wait
wc -l "$out"/*.jsonl
cat "$out"/{work-work,risk-risk,work-risk,dependent}.jsonl > "$out/parallel-agent-t5.jsonl"
```

[Đồng hồ và bộ đếm SQL](../../../backend/tests/parallel_profile.py) chỉ bao quanh `run_once`, loại thời gian tạo dữ liệu và hậu kiểm. Tải máy thay đổi khi các tiến trình kết thúc. [T4](parallel-agent-t4.md) chạy không có bộ đo chi tiết. Vì vậy, dùng chênh lệch bật/tắt trong T5 để đánh giá việc chạy song song. Xem [đối chứng trước và sau xác minh theo lô](batch-verification.md) để đánh giá riêng thay đổi cách đọc dữ liệu.

Kiểm tra lại biên nhận đã lưu từ gốc repo, không cần PostgreSQL hoặc nhà cung cấp model.

```bash
(cd ai && .venv/bin/python -m pytest -q tests/test_parallel_t4.py)
(cd backend && .venv/bin/python -m pytest -q tests/test_parallel_profile.py)
```

Xem [T6 · Thời gian chờ khi Work và Risk chạy song song](parallel-agent-t6.md) để đối chiếu thời gian lấy kết nối, chờ khóa và thực thi SQL.

Kết quả đo lại sau [tối ưu ngân sách](parallel-agent-t7.md) và [thiết lập quyền Work](parallel-agent-t8.md) có trong [T9](parallel-agent-t9.md).
