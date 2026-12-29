# T9 · Đo lại 160 lượt sau tối ưu ngân sách và phạm vi Work

**Giữ cấu hình tuần tự mặc định.** Trên `5f29447`, các cặp độc lập giảm 4,0–6,7% trung vị thời gian worker khi bật song song, dưới [ngưỡng 20%](parallel-agent-delegation-implementation-plan.md). Không cặp nào trong 60 cặp đối chứng độc lập giảm đủ 20%. Không tăng kích thước pool hoặc nới kiểm tra quyền.

## So sánh tắt → bật trong cùng phiên bản

[160 lượt T9](parallel-agent-t9.jsonl), mỗi kịch bản 20 cặp, đảo thứ tự ở mỗi cặp. Thời gian tính bằng ms. p95 lấy giá trị thứ 19 trong 20 lượt xếp tăng dần. Tỷ lệ tính trên số chưa làm tròn.

| Luồng | Trung vị | Giảm trung vị | p95 | Thay đổi p95 | Bật nhanh hơn |
|---|---:|---:|---:|---:|---:|
| Work + Work | 6521 → 6108 | 6,3% | 7179 → 6451 | −10,1% | 19/20 |
| Risk + Risk | 8540 → 7970 | 6,7% | 9225 → 8495 | −7,9% | 18/20 |
| Work + Risk | 8841 → 8490 | 4,0% | 9575 → 9041 | −5,6% | 16/20 |
| Phụ thuộc | 6098 → 6175 | −1,3% | 6794 → 6935 | +2,1% | 6/20 |

Đối chiếu từng run với PostgreSQL xác nhận 160 job đều hoàn tất với đúng một lần thực thi, 400 nhánh đúng nguồn. Theo thứ tự sự kiện của từng invocation, cả 60 nhóm độc lập khi bật đều chạy chồng thời gian. Khi tắt, 60 lượt tương ứng chạy tuần tự. Cả 40 lượt phụ thuộc đều hoàn thành Work trước khi chạy Risk. Không có kết quả một phần, retry hoặc sửa quyết định.

## SQL trước và sau thay đổi

Trung vị số lệnh mỗi lượt, mũi tên theo thứ tự [T5](parallel-agent-t5.md) → T9. Số lệnh toàn bộ 160 lượt giảm từ 589.435 xuống 565.810 (4,0%), phần xác minh giảm từ 284.135 xuống 264.450 (6,9%). Số lần đọc lại Risk có thể thay đổi theo thứ tự hoàn tất của hai nhánh.

| Luồng | Tổng khi tắt | Tổng khi bật | Xác minh khi tắt | Xác minh khi bật |
|---|---:|---:|---:|---:|
| Work + Work | 3143 → 3005 | 2994 → 2870 | 1375 → 1260 | 1319 → 1221 |
| Risk + Risk | 4527 → 4367 | 4101 → 3944 | 2403 → 2268 | 2098 → 1965 |
| Work + Risk | 4525 → 4333 | 4376 → 4185 | 2185 → 2022 | 2145 → 1986 |
| Phụ thuộc | 2895 → 2785 | 2895 → 2785 | 1333 → 1242 | 1333 → 1242 |

Cả hai đợt đều dùng 1.060 lượt gọi model mô phỏng. Số tool, handoff, token, chuỗi loại quyết định, prompt và nguồn đã kiểm tra khớp từng cặp theo kịch bản, chế độ và số thứ tự. Chi phí mô phỏng bằng 0. Chưa đo phí nhà cung cấp, HTTP 400, chất lượng quyết định thực hoặc hội thoại Sao Mai đầy đủ. Không suy ra tỷ lệ giảm thời gian do riêng [T7](parallel-agent-t7.md) hay [T8](parallel-agent-t8.md) từ hai đợt chạy khác thời điểm.

Ngày 29/12/2026, chạy lại [quy trình T5](parallel-agent-t5.md#cách-đo-lại) trên cùng máy chủ PostgreSQL 16.2 với database mới và migration 0065. Chạy bốn tiến trình sau khi bộ kiểm thử kết thúc. Dùng tên `parallel-agent-t9.jsonl` khi lưu kết quả. Hai lệnh kiểm thử ngoại tuyến trong T5 cũng kiểm tra T9.
