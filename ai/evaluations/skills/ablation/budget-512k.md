# Thử ngân sách tổng 512.000 token cho Work 1.4 · 14/12/2026

## Thiết lập

Lặp lại [60 lượt Orchid](README.md) với 508.000 token đầu vào và 4.000
token đầu ra cộng dồn theo từng lượt điều tra. Trước đó là 24.000 và 4.000.
Hai phần có trần riêng. Không thay cửa sổ ngữ cảnh của model, giới hạn
đầu ra từng request, trần 3 lần gọi tool, 5 lần gọi model hay thời hạn 60 giây.

Trong bản sao tạm của gói Python, tăng giới hạn kiểm tra đầu vào của
AgentBudget và manifest lên 508.000, khai báo ngân sách ở agent.v1_4.yaml
và truyền cùng mức vào handoff. Giữ nguyên PolicyGuard. Trước khi đồng bộ
manifest, bước kiểm tra ban đầu chặn yêu cầu trước khi gọi model. Các lượt
này không tính vào kết quả. Đã kiểm tra cấu hình thử nghiệm từ chối 508.001
token đầu vào, 4.001 token đầu ra và lần thử thứ sáu. Cấu hình phát hành
giữ nguyên.

## Vòng sàng lọc tiếng Việt

| Nhóm | 28K | 512K |
|---|---:|---:|
| A · Không Skill | 4/5 | 4/5 |
| B · Bản VI rút gọn | 1/5 | 4/5 |
| C · Bỏ hai câu về dừng | 0/5 | 4/5 |
| D · Làm rõ hướng | 1/5 | 4/5 |
| E · Tìm cạnh còn thiếu | 1/5 | 4/5 |
| F · Viết lại | 0/5 | 4/5 |
| Tổng | 7/30 | 24/30 |

Tiêu chí chung yêu cầu 8 việc, 7 cạnh và truy vấn đúng mốc theo hướng
UPSTREAM. Khi kiểm tra thêm mã dự án, vòng mới còn 23/30. Vòng sàng lọc
cũ không ghi mã dự án nên không có điểm đối chứng theo tiêu chí chặt hơn.

## Vòng kiểm chứng

Điểm bên dưới yêu cầu đúng cả mã dự án. Mỗi nhóm có 3 lượt cho mỗi ngôn ngữ.
Hậu tố _en chỉ bản hướng dẫn tiếng Anh.

| Nhóm | Câu Việt 28K → 512K | Câu Anh 28K → 512K |
|---|---:|---:|
| A | 2 → 3 | 2 → 3 |
| B | 0 → 3 | 0 → 1 |
| B_en | 0 → 2 | 2 → 2 |
| E | 0 → 3 | 0 → 2 |
| E_en | 0 → 2 | 3 → 1 |
| Tổng | 2/15 → 13/15 | 7/15 → 9/15 |

## Tổng hợp hai vòng

Theo tiêu chí chung của cả 60 lượt, kết quả tăng từ 19/60 lên 48/60.
Trong lần chạy mới, ba lượt đạt nhưng sai mã dự án, còn 45/60 nếu trừ đi.
Có 39/60 lượt cũ và 0/60 lượt mới mất tool ở bước còn lượt đọc trước khi
sửa và trước bước cuối bắt buộc. Vẫn có lỗi tham số, mã dự án sai và
yêu cầu nhiều tool hơn số lượt còn lại. Số lần gọi model giảm 205 → 181.
Phí theo request giảm 0,0163000448 → 0,0081025243 USD. Trung vị thời gian
tăng 5,65 → 6,16 giây. Các lượt chạy đồng thời nên thời gian chỉ để tham khảo.

Tổng token runtime ghi nhận là 803.991 đầu vào và 23.032 đầu ra. Trung vị
mỗi lượt là 13.982, cao nhất 21.990. Ước lượng bảo thủ để giữ các tool đọc
trước khi thêm Skill, cộng cả đầu vào đã dùng, lên tới 33.958. Vì thế giới
hạn cũ có thể chặn đọc dù tiêu thụ thực tế thấp hơn 28K. Thử nghiệm không
xác định mức tối thiểu. Cả sáu nhóm đều đạt 4/5 trong vòng sàng lọc mới.
Chưa đủ căn cứ chọn một Skill hoặc triển khai 512K mặc định.

[Xem dữ liệu 512K](trials-512k.jsonl). Từ thư mục ai, chạy lệnh sau để kiểm
tra cặp lượt, hash yêu cầu đầu, giới hạn và thống kê đã lưu mà không gọi API.

```bash
uv run --locked --group dev python evaluations/skills/ablation/compare_budgets.py
```
