# T23 · Có nên chạy đồng thời sau khi đã gộp quyết định?

**Giữ mặc định tuần tự và chưa mở thêm cặp.** PostgreSQL xác nhận 720 job đã chạy đều hoàn tất trong một lần nhận. Có 1.800 nhánh đúng nguồn mẫu. 180 lượt C độc lập có hai nhánh cuối chồng thời gian. A, B và ca phụ thuộc giữ đúng thứ tự. B và C dùng cùng lịch gọi model, cùng lượng token mô phỏng và tổng cộng 1.500 lần gọi mỗi cấu hình, so với 1.680 ở A. Hai lần không nhận được job trước khi chạy được ghi ở cuối tài liệu.

- **Work + Work**. Ở 1.500 ms, gộp quyết định tiết kiệm 2.026 ms theo trung vị, chạy đồng thời thêm 5 ms. Ở 500 ms, B tốt hơn C về trung vị nhưng p95 kém hơn. Chưa có lý do chọn C mặc định cho thao tác đếm việc.
- **Work + Risk**. Ở 0 ms, B giảm 7,7% so với A. Chạy C chậm hơn B 4,5% theo trung vị, mỗi chế độ thắng 10/20 cặp. Khi độ trễ tăng, C nhanh hơn B 0,7–1,8%. Không đủ ổn định để chọn theo tải.
- **Risk + Risk**. C nhanh hơn B ở 52/60 cặp. Tại 1.500 ms, giảm từ 20.932 xuống 18.694 rồi 17.001 ms. Gộp quyết định giúp giảm 2.238 ms và chồng thời gian giúp giảm thêm 1.693 ms theo chênh lệch trung vị. Tổng giảm 18,8%, dưới ngưỡng 20%.
- **Phụ thuộc**. Tất cả 180 lượt giữ thứ tự. Chênh lệch trung vị ngay cả khi chạy cùng trình tự cho thấy cần thận trọng với mức chênh lệch nhỏ ở các cặp khác.

## Cách đọc

A là hai quyết định riêng, B là một quyết định giao cả cặp chạy lần lượt và C là cùng quyết định đó chạy đồng thời. Ca phụ thuộc luôn yêu cầu biết kết quả bước trước. Hai cờ B/C ở ca này chỉ thay đổi cấu hình, không cho phép gộp.

Mỗi ô gồm 20 bộ A/B/C ở một mức trễ mô phỏng, dùng cùng build sau [T18–T22](parallel-agent-t18-t22.md). Các cột giảm thời gian dùng tỷ lệ giữa hai trung vị. Giá trị âm là chậm hơn. Cột cuối so trực tiếp từng bộ. p95 lấy mẫu thứ 19 sau khi sắp tăng. Mẫu là thời gian bên trong run_once, không gồm seed, gửi tin hay hậu kiểm.

| Trễ ms | Ca | p50 A / B / C, ms | p95 A / B / C, ms | A → B | B → C | A → C | C nhanh hơn B |
|---:|---|---:|---:|---:|---:|---:|---:|
| 0 | Work + Work | 6389 / 6192 / 6009 | 8018 / 7435 / 7106 | 3.1% | 3.0% | 5.9% | 11/20 |
| 0 | Risk + Risk | 8492 / 8090 / 7767 | 11367 / 9674 / 9164 | 4.7% | 4.0% | 8.5% | 15/20 |
| 0 | Work + Risk | 8976 / 8281 / 8654 | 10004 / 10091 / 9819 | 7.7% | -4.5% | 3.6% | 10/20 |
| 0 | Phụ thuộc | 6403 / 6324 / 6154 | 7157 / 7303 / 7614 | 1.2% | 2.7% | 3.9% | 11/20 |
| 500 | Work + Work | 9828 / 8783 / 9074 | 10558 / 10178 / 9886 | 10.6% | -3.3% | 7.7% | 10/20 |
| 500 | Risk + Risk | 12915 / 11828 / 11162 | 14512 / 13403 / 12048 | 8.4% | 5.6% | 13.6% | 18/20 |
| 500 | Work + Risk | 13319 / 12380 / 12163 | 14623 / 14092 / 13329 | 7.0% | 1.8% | 8.7% | 14/20 |
| 500 | Phụ thuộc | 9412 / 9461 / 9506 | 10200 / 10678 / 10299 | -0.5% | -0.5% | -1.0% | 11/20 |
| 1500 | Work + Work | 15942 / 13916 / 13911 | 17397 / 15549 / 14867 | 12.7% | 0.0% | 12.7% | 12/20 |
| 1500 | Risk + Risk | 20932 / 18694 / 17001 | 22516 / 20249 / 18672 | 10.7% | 9.1% | 18.8% | 19/20 |
| 1500 | Work + Risk | 21243 / 19350 / 19212 | 22114 / 20264 / 20552 | 8.9% | 0.7% | 9.6% | 12/20 |
| 1500 | Phụ thuộc | 15480 / 15320 / 15492 | 16479 / 16256 / 16029 | 1.0% | -1.1% | -0.1% | 8/20 |

## Chi phí thực thi

Trung bình mỗi lượt, theo thứ tự A / B / C. Thời gian SQL là hợp khoảng cursor sau khi trừ phần trùng model như T16. Tổng chờ khóa job theo log máy chủ có thể trùng các bước khác, không cộng vào thời gian SQL.

| Trễ ms | Ca | Lệnh SQL | SQL ms | Chờ khóa job ms | Lần gọi model |
|---:|---|---:|---:|---:|---:|
| 0 | Work + Work | 2983 / 2873 / 2848 | 3046 / 2947 / 3670 | 0 / 0 / 482 | 6 / 5 / 5 |
| 0 | Risk + Risk | 4305 / 4003 / 3886 | 4076 / 3823 / 4615 | 0 / 0 / 458 | 8 / 7 / 7 |
| 0 | Work + Risk | 4306 / 4159 / 4167 | 3962 / 3941 / 4807 | 0 / 0 / 419 | 8 / 7 / 7 |
| 0 | Phụ thuộc | 2768 / 2768 / 2768 | 2938 / 3003 / 2962 | 0 / 0 / 0 | 6 / 6 / 6 |
| 500 | Work + Work | 2983 / 2873 / 2848 | 3093 / 3008 / 3762 | 0 / 0 / 479 | 6 / 5 / 5 |
| 500 | Risk + Risk | 4305 / 4003 / 3889 | 4058 / 3921 / 4640 | 0 / 0 / 406 | 8 / 7 / 7 |
| 500 | Work + Risk | 4306 / 4159 / 4158 | 4097 / 4025 / 4552 | 0 / 0 / 341 | 8 / 7 / 7 |
| 500 | Phụ thuộc | 2768 / 2768 / 2768 | 2990 / 3063 / 2988 | 0 / 0 / 0 | 6 / 6 / 6 |
| 1500 | Work + Work | 2983 / 2873 / 2848 | 3179 / 3072 / 3841 | 0 / 0 / 503 | 6 / 5 / 5 |
| 1500 | Risk + Risk | 4311 / 4004 / 3890 | 4118 / 3871 / 4650 | 0 / 0 / 397 | 8 / 7 / 7 |
| 1500 | Work + Risk | 4314 / 4159 / 4159 | 4158 / 3936 / 4697 | 3 / 0 / 344 | 8 / 7 / 7 |
| 1500 | Phụ thuộc | 2768 / 2768 / 2768 | 3081 / 2972 / 3010 | 0 / 0 / 0 | 6 / 6 / 6 |

## T24–T26 · Quyết định sau đối chứng

- **T24**. PostgreSQL ghi chờ khóa job ở 180/180 lượt C độc lập, 0/180 lượt B độc lập. Ở C, trung bình mỗi lượt chờ 488 ms với Work + Work, 420 ms với Risk + Risk và 368 ms với Work + Risk. [T17](parallel-agent-t17.md) cũng ghi nhận chờ khi chỉ có một worker. T23 không đo nhiều run cùng tenant hoặc hàng đợi bão hòa. Chưa có căn cứ triển khai hạn mức liên worker hay kết luận về công bằng giữa tenant.
- **T25**. Kiểm tra độ ổn định bằng cách tách trial lẻ và chẵn trong từng ô, 10 bộ mỗi nửa. Ở Risk + Risk, C có trung vị tốt hơn B trong cả sáu nửa. Ở Work + Work tại 1.500 ms, thứ tự B/C đổi chiều (13.917/13.995 ms ở lượt lẻ và 13.897/13.800 ms ở lượt chẵn). Ở Work + Risk, thứ tự đổi theo mức trễ. Đây là phân tích hậu kiểm, chưa có tín hiệu tải tại thời điểm nhận job chứng minh bộ chọn động tốt hơn chính sách cố định. Giữ cấu hình hiện có.
- **T26**. Không có cặp mới đủ điều kiện. Không mở Assignment, Retrieve hoặc ba nhánh. Giữ các kiểm thử từ chối ngoài phạm vi.

## T27 · Phục hồi

- [Giao dịch nhóm](../../../backend/tests/test_parallel_t2_integration.py) ngắt kết nối của chính giao dịch thử sau lần ghi hạn mức thứ hai. Đọc lại từ kết nối khác xác nhận sổ và nhật ký không đổi. Hai bên tranh chấp sau đó nhận cùng hạn mức và chỉ một bên tạo mới. Có kiểm thử riêng mất xác nhận sau commit và thu hồi quyền sau một quyết toán.
- [Worker Work](../../../backend/tests/test_parallel_t3_worker.py) kiểm tra cả B và C, bao gồm tiếp quản sau khi đã lưu kết quả nhánh đầu. [Dừng nhóm](../../../backend/tests/test_parallel_t3_stops.py) kiểm tra từ chối, hủy và timeout. B không bắt đầu nhánh thứ hai khi phải dừng, chỉ từ chối khoản chưa bắt đầu và giữ kết quả chưa rõ để đối soát.
- [Worker Risk](../../../backend/tests/test_parallel_t4_worker.py) kiểm tra tắt cờ giữa lượt, mất worker và thay đổi nguồn. Giữ nguyên quyền hiện tại khi tiếp tục nhóm đã được chấp nhận.

Đã chạy 274 ca khác nhau trong các bộ kiểm thử liên quan, gồm 157 ca ngoại tuyến và 117 ca tích hợp. PostgreSQL và Redis chạy riêng. Ruff và Pyright đạt trên các file Python thay đổi. Không chạy toàn bộ test của repo.

## T28 · Đối chiếu với T16

Mức giảm A → C tốt nhất ở T16 là 18,3%, T23 là 18,8%. Cả hai cùng ở Risk + Risk 1.500 ms. Ở Work + Risk 0 ms, C từ khoảng 4.195 lệnh và 5.027 ms SQL tại T16 xuống 4.167 lệnh và 4.807 ms ở T23. Chưa đạt mục tiêu giảm 30%. Tại T17, C sáu tiến trình cùng kịch bản có tổng chờ job trung bình 359 ms so với 419 ms ở T23, chưa đạt mục tiêu giảm 50%. Khác đợt đo, mức truy vết và tải máy nên không quy những chênh lệch này cho riêng thay đổi mã.

Đối chứng cùng build là căn cứ chính cho quyết định. Hai chế độ B/C đều chưa đạt ngưỡng ở worker mô phỏng. Dừng trước bước chi ngân sách cho hội thoại thật. Chưa có số liệu chất lượng đầu cuối, chi phí thực hoặc lỗi HTTP của provider. Không mở thêm tổ chức. Nếu cần dừng thử nghiệm cũ, thực hiện [quy trình T4](parallel-agent-t4.md) để ngừng nhận cặp mới và tiếp tục đối soát cặp đã lưu.

## Phạm vi và cách chạy

[Bộ đo](../../../backend/tests/parallel_t23.py) phân 12 tổ hợp cho sáu tiến trình. Mỗi chế độ ở vị trí đầu, giữa hoặc cuối 6–7 lần mỗi tổ hợp. Mỗi lượt có tổ chức và hội thoại mới. Dùng PostgreSQL 16.2 riêng với cấu hình log [T17](parallel-agent-t17.md) và model mô phỏng [T16](parallel-agent-t16.md). Không gọi provider, không dùng chi phí 0 USD để kết luận về giá thật.

**Hai lượt không nhận được job ngay ở lần thăm dò đầu.** Có 722 fixture cho 720 lượt thực thi. Hai lần run_once trả False trên đường B trước khi có agent nào chạy. Đối chiếu PostgreSQL cho thấy cả hai còn QUEUED với attempt_count bằng 0 và không có agent run. Chưa xác định được nguyên nhân.

| Tiến trình | Kịch bản | Trial | Run chưa được nhận |
|---|---|---:|---|
| 5 | Work + Risk 0 ms | 2 | 41e9a65f-8ebc-48b1-a76e-dc8145056d96 |
| 3 | Work + Risk 500 ms | 20 | d156d668-5de1-4959-8adb-93c21c8c9247 |

Hai tiến trình tiếp tục từ đúng tổ hợp chưa được nhận với fixture mới, giữ nguyên 6 và 116 lượt đã đo tương ứng. Bộ đo sau khi khởi động lại chỉ thăm dò thêm tối đa ba lần nếu chưa lấy được job, tính cả thời gian chờ. Các tiến trình không khởi động lại vẫn dùng bản thăm dò một lần. Không chạy lại job đã nhận. Tải đồng thời có dao động khi khởi động lại. Bảng thời gian chỉ gồm lượt đã bắt đầu thực thi.

Từ backend trên cụm thử riêng, đặt PG_LOG và các biến môi trường như T17.

```bash
set -e
out=$(mktemp -d)
pids=()
for n in {0..5}; do
  .venv/bin/python -u -m tests.parallel_t23 "$n" "$PG_LOG" > "$out/$n" &
  pids+=("$!")
done
for pid in "${pids[@]}"; do wait "$pid"; done
cat "$out"/[0-5] > "$out/all.jsonl"
.venv/bin/python -m tests.parallel_t23_report "$out/all.jsonl" --verify-db
```

Tính lại ngoại tuyến từ [dữ liệu đã lưu](parallel-agent-t23.jsonl) bằng `.venv/bin/python -m tests.parallel_t23_report`. Kiểm tra lịch, các phép đo từng bước và bảng bằng `.venv/bin/python -m pytest -q tests/test_parallel_t23.py`.
