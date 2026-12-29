# T16 · Ảnh hưởng của độ trễ model đến việc chạy hai nhánh

**Giữ mặc định tuần tự và giới hạn hai nhánh.** Không tổ hợp độc lập nào giảm được 20% trung vị thời gian worker. Kết quả tốt nhất là Risk + Risk ở mức trễ 1.500 ms mỗi lần gọi. Khi bật, trung vị giảm 3.842 ms (18,3%). Cả 20 cặp đều nhanh hơn, trong đó 7 cặp giảm ít nhất 20%. Ca phụ thuộc vẫn chạy tuần tự ở cả hai chế độ và trung vị dao động từ chậm hơn 3,2% đến nhanh hơn 0,9%.

## Thời gian worker

Mỗi dòng gồm 20 cặp tắt và bật trên cùng kịch bản. Đơn vị thời gian là ms. Mức giảm bằng 1 trừ trung vị bật chia cho trung vị tắt. p95 là mẫu thứ 19 theo thứ tự tăng dần. Hai cột cuối đếm số cặp có thời gian bật thấp hơn thời gian tắt và số cặp giảm ít nhất 20%.

| Trễ mỗi lần gọi | Kịch bản | Trung vị tắt → bật | Giảm | p95 tắt → bật | Bật nhanh hơn | Giảm ≥20% |
|---:|---|---:|---:|---:|---:|---:|
| 0 | Work + Work | 6632 → 6107 | 7.9% | 9208 → 7788 | 18/20 | 2/20 |
| 0 | Risk + Risk | 8846 → 8669 | 2.0% | 12740 → 9983 | 14/20 | 2/20 |
| 0 | Work + Risk | 9082 → 9068 | 0.2% | 10541 → 10970 | 13/20 | 0/20 |
| 0 | Phụ thuộc | 6235 → 6315 | -1.3% | 8038 → 7608 | 11/20 | 1/20 |
| 500 | Work + Work | 9298 → 8505 | 8.5% | 10788 → 9918 | 19/20 | 0/20 |
| 500 | Risk + Risk | 12424 → 11111 | 10.6% | 14642 → 12653 | 19/20 | 3/20 |
| 500 | Work + Risk | 13340 → 11899 | 10.8% | 16103 → 14413 | 20/20 | 0/20 |
| 500 | Phụ thuộc | 9512 → 9430 | 0.9% | 11011 → 10367 | 11/20 | 1/20 |
| 1500 | Work + Work | 16059 → 14226 | 11.4% | 17349 → 15565 | 19/20 | 1/20 |
| 1500 | Risk + Risk | 20958 → 17116 | 18.3% | 23310 → 18332 | 20/20 | 7/20 |
| 1500 | Work + Risk | 21166 → 18934 | 10.5% | 23204 → 20177 | 20/20 | 0/20 |
| 1500 | Phụ thuộc | 15204 → 15691 | -3.2% | 16489 → 17258 | 9/20 | 0/20 |

**Điều gì giúp giảm thời gian chờ model?** Cả ba kịch bản độc lập đều gộp hai yêu cầu giao việc trong một quyết định của Orchestrator, tiết kiệm một lần gọi. Chỉ Risk + Risk còn có hai lần gọi model bên trong hai nhánh cùng hoạt động. Ở mức 1.500 ms, riêng phần chồng nhau này trung bình là 1.423 ms. Cộng với một lần gọi được bỏ qua, hai cơ chế giải thích gần hết mức giảm trung bình 2.939 ms của phần model. Số này đo riêng model, còn 3.842 ms ở trên là chênh lệch trung vị toàn worker.

Trong kịch bản đếm việc, Work đọc dữ liệu trực tiếp. Work + Work không có lần gọi model ở hai nhánh. Work + Risk có một lần gọi ở nhánh Risk. Vì vậy ở mức trễ 1.500 ms, phần model của hai kịch bản này giảm trung bình lần lượt 1.511 và 1.514 ms.

## Tách thời gian chờ và xử lý

Mỗi ô là thời gian trung bình tắt → bật, làm tròn đến ms. Bảy cột từ model đến ngoài vòng lặp cộng lại thành thời gian worker trung bình trước khi làm tròn. Cột cuối đo riêng số ms hai lần gọi model trùng nhau khi bật, đã được trừ khi tính cột model.

| Trễ | Kịch bản | Model | SQL xác minh | SQL khác | Xác minh còn lại | Chuyên gia còn lại | Điều phối còn lại | Ngoài vòng lặp | Trùng model khi bật |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | Work + Work | 42 → 33 | 657 → 1059 | 2474 → 2702 | 1228 → 940 | 515 → 19 | 1537 → 1182 | 600 → 478 | 0 |
| 0 | Risk + Risk | 40 → 31 | 1231 → 1512 | 2844 → 3265 | 2261 → 1609 | 823 → 287 | 1606 → 1250 | 528 → 603 | 0 |
| 0 | Work + Risk | 49 → 39 | 1118 → 1589 | 2973 → 3438 | 1968 → 1671 | 796 → 287 | 1877 → 1666 | 462 → 457 | 0 |
| 0 | Phụ thuộc | 34 → 32 | 699 → 675 | 2301 → 2273 | 1265 → 1173 | 548 → 524 | 1185 → 1163 | 476 → 525 | 0 |
| 500 | Work + Work | 3048 → 2538 | 630 → 1029 | 2327 → 2628 | 1177 → 923 | 530 → 19 | 1485 → 1210 | 437 → 484 | 0 |
| 500 | Risk + Risk | 4047 → 3143 | 1189 → 1419 | 2757 → 3034 | 2120 → 1546 | 789 → 285 | 1512 → 1276 | 518 → 499 | 420 |
| 500 | Work + Risk | 4058 → 3569 | 1134 → 1360 | 3073 → 3224 | 1990 → 1668 | 823 → 366 | 1928 → 1622 | 565 → 530 | 0 |
| 500 | Phụ thuộc | 3063 → 3039 | 713 → 687 | 2375 → 2244 | 1276 → 1226 | 562 → 533 | 1250 → 1169 | 487 → 517 | 0 |
| 1500 | Work + Work | 9055 → 7544 | 682 → 1129 | 2528 → 2887 | 1281 → 979 | 516 → 20 | 1568 → 1262 | 488 → 535 | 0 |
| 1500 | Risk + Risk | 12059 → 9120 | 1222 → 1444 | 2882 → 3065 | 2149 → 1560 | 807 → 286 | 1598 → 1351 | 499 → 440 | 1423 |
| 1500 | Work + Risk | 12065 → 10551 | 1107 → 1310 | 3018 → 3200 | 1970 → 1641 | 786 → 367 | 1912 → 1588 | 483 → 535 | 0 |
| 1500 | Phụ thuộc | 9065 → 9046 | 689 → 718 | 2303 → 2363 | 1202 → 1310 | 536 → 571 | 1165 → 1282 | 515 → 506 | 0 |

**SQL vẫn chiếm nhiều thời gian.** Ở mức trễ 0 ms, khi bật Work + Risk, số lệnh SQL trung bình giảm từ 4.333 xuống khoảng 4.195, trong khi tổng thời gian tính cho SQL tăng từ 4.092 lên 5.027 ms. Phần tăng này bù gần hết thời gian tiết kiệm ở các bước khác. p95 của worker ở ca này tăng 429 ms. Phép đo chưa xác định nguyên nhân tổng thời gian SQL tăng.

[Bộ đo](../../../backend/tests/parallel_profile.py) lấy hợp các khoảng thời gian thực bên trong `run_once`. Khi nhiều hoạt động trùng nhau, mỗi thời điểm được tính một lần theo thứ tự cột từ trái sang phải. Model gồm cả thời gian chờ, xử lý mô phỏng và thời gian chờ được lập lịch lại. SQL đo từ trước đến sau khi thực thi lệnh qua con trỏ. SQL xác minh là phần nằm trong `CandidateAccess.assert_refs`. Xác minh còn lại gồm cả chờ kết nối và xử lý của hàm này. Điều phối bao gồm năm pha của vòng lặp Orchestrator sau khi trừ các cột trước. Phần còn lại của worker nằm ngoài các pha đã đo.

Do cách chia này, truy vấn chạy trong lúc nhánh khác chờ model có thể biến mất khỏi cột SQL. Cột SQL nhỏ hơn chưa đủ để kết luận đã giảm số truy vấn hay thời gian CPU. Biên nhận giữ cả số lệnh và các khoảng thời gian tính gộp theo từng loại hoạt động để đối chiếu.

## Đối chiếu kết quả

[Hậu kiểm worker](../../../backend/tests/parallel_t0.py) xác nhận 480/480 lượt kết thúc với `ANSWERED`, 1.200 nhánh đúng nguồn dữ liệu mẫu và 9.660 khoản ghi nhận sử dụng ngoài `POOL` đều đã đóng. Không có lần thử lại, sửa quyết định hay kết quả một phần. [Đối chiếu PostgreSQL](../../../backend/tests/parallel_t16_report.py) theo run ID và invocation ID xác nhận mỗi job hoàn tất sau một lần chạy. Trong 180 lượt độc lập bật cờ, hai nhánh cuối đều có thời gian thực thi chồng nhau. 180 lượt đối chứng và 120 lượt phụ thuộc đều giữ thứ tự.

| Kịch bản | Lần gọi model tắt → bật mỗi lượt | Tool | Bàn giao | Tổng token tắt → bật trên 60 cặp |
|---|---:|---:|---:|---:|
| Work + Work | 6 → 5 | 6 | 2 | 208800 → 174000 |
| Risk + Risk | 8 → 7 | 9 | 3 | 278400 → 243600 |
| Work + Risk | 8 → 7 | 9 | 3 | 278400 → 243600 |
| Phụ thuộc | 6 → 6 | 6 | 2 | 208800 → 208800 |

Có 3.180 lần gọi mô phỏng, mỗi lần ghi 500 token vào, 80 token ra và 0 USD. Tool đã bao gồm bàn giao. Ca phụ thuộc dùng Pilot A. Chưa đo toàn bộ hội thoại Sao Mai, chất lượng quyết định trực tiếp, chi phí thực, biến động mạng hay HTTP 400 của nhà cung cấp. Kết quả chưa đủ để [mở rộng thử nghiệm](parallel-agent-delegation-implementation-plan.md#kiểm-thử-và-phát-hành).

## Cách đo lại

Ngày 29/12/2026, trên `main` tại `cd7541c` với bộ đo T16. Dùng [dữ liệu và cấu hình T5](parallel-agent-t5.md#cách-đo-lại), PostgreSQL 16.2 riêng ở migration `0065_risk_pair_recovery`. Mỗi lượt tạo tổ chức, hội thoại và run mới. Worker chạy thật. Trước mỗi lần gọi `Script.generate_step`, bộ đo chờ bất đồng bộ 0, 500 hoặc 1.500 ms theo cấu hình của lượt đó. Ở mức 0, bỏ qua lệnh chờ. Kịch bản cố định cả quyết định và số token mỗi lần gọi. Không gọi nhà cung cấp hoặc CLI.

[Lịch chạy](../../../backend/tests/parallel_t16.py) phân 12 tổ hợp cho sáu tiến trình dùng chung máy và cơ sở dữ liệu. Mỗi tiến trình luân phiên kịch bản và mức trễ. Cặp lẻ chạy tắt trước, cặp chẵn chạy bật trước. Tạo dữ liệu, gửi tin nhắn và hậu kiểm nằm ngoài đồng hồ. Một lượt kiểm tra bộ đo trước khi bắt đầu nằm ngoài 480 lượt đã định. Có 43 lượt vượt 20 giây và có thể phát sinh truy vấn gia hạn quyền xử lý job. Tải máy thay đổi theo thời điểm và có chạy kiểm thử khác. [T15](parallel-agent-t15.md) dùng bốn tiến trình. Chỉ so sánh bật với tắt trong cùng kịch bản và mức trễ ở T16.

Để chạy mới từ `backend`, đặt `APP_ENVIRONMENT=test`, `RUN_POSTGRES_INTEGRATION=1` và `APP_DATABASE_URL` trỏ tới PostgreSQL thử nghiệm riêng đã di trú. Giữ nguyên cơ sở dữ liệu đến khi đối chiếu xong.

```bash
out=$(mktemp -d)
pids=()
for n in {0..5}; do
  .venv/bin/python -u -m tests.parallel_t16 "$n" > "$out/$n.jsonl" &
  pids+=("$!")
done
for pid in "${pids[@]}"; do wait "$pid" || exit 1; done
cat "$out"/{0..5}.jsonl > "$out/parallel-agent-t16.jsonl"
.venv/bin/python -m tests.parallel_t16_report "$out/parallel-agent-t16.jsonl" --verify-db
```

Để tính lại hai bảng và kiểm tra [480 biên nhận đã lưu](parallel-agent-t16.jsonl) từ gốc repo, có thể chạy ngoại tuyến.

```bash
(cd backend && .venv/bin/python -m tests.parallel_t16_report)
(cd backend && .venv/bin/python -m pytest -q tests/test_parallel_profile.py tests/test_parallel_t16.py)
(cd ai && .venv/bin/python -m pytest -q tests/test_parallel_t4.py)
```
