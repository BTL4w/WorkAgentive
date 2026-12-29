# T15 · Đối chứng lại các cặp đang thử nghiệm

Giữ mặc định tuần tự và giới hạn hai nhánh. Không cặp nào đạt mức giảm 20% trung vị thời gian worker. T14 chưa đủ điều kiện thử ba nhánh. Chưa đưa Retrieve, Assignment, Planning, Reporting hoặc Daily Update vào nhóm.

Ngày 29/12/2026, dùng [quy trình T5](parallel-agent-t5.md#cách-đo-lại) với PostgreSQL 16.2 riêng ở migration 0065. Bốn tiến trình nạp mã tại `36302e6` với các thay đổi T13 trong thư mục làm việc, trước H29. Mỗi kịch bản chạy 20 cặp, đổi thứ tự bật và tắt sau mỗi cặp. Máy cũng chạy kiểm thử khác nên không quy chênh lệch giữa các đợt cho một thay đổi mã cụ thể.

| Kịch bản | Trung vị tắt → bật (ms) | Giảm | p95 tắt → bật (ms) | Bật nhanh hơn | Tổng token tắt → bật |
|---|---:|---:|---:|---:|---:|
| Work + Work | 6296 → 5989 | 4,9% | 7385 → 7181 | 15/20 | 69600 → 58000 |
| Risk + Risk | 8327 → 7997 | 4,0% | 10524 → 9171 | 13/20 | 92800 → 81200 |
| Work + Risk | 8799 → 8589 | 2,4% | 11234 → 9792 | 13/20 | 92800 → 81200 |
| Phụ thuộc | 5894 → 5912 | −0,3% | 7193 → 7161 | 11/20 | 69600 → 69600 |

[160 biên nhận](parallel-agent-t15.jsonl) có 400 nhánh đúng nguồn và 1060 lượt gọi model mô phỏng. Đối chiếu PostgreSQL theo run và invocation xác nhận mỗi job hoàn tất sau một lần chạy. Cả 60 nhóm độc lập khi bật đều có thời gian thực thi chồng nhau. 60 lượt tương ứng khi tắt và 40 lượt phụ thuộc đều giữ thứ tự. Không có lần thử lại hoặc sửa quyết định. p95 là mẫu thứ 19 sau khi xếp tăng dần.

Phí mô phỏng bằng 0. Chưa đo chất lượng quyết định trực tiếp, HTTP 400 từ nhà cung cấp, chi phí thực và thời gian toàn hội thoại. Không dùng số token cố định của model mô phỏng để ước lượng chi phí thực. Chạy lại hai kiểm thử ngoại tuyến trong T5 để kiểm tra biên nhận.
