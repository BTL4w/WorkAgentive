# P0 · Kết quả ngày 19/12/2026

**Live A/B/C — NOT_RUN.** Chưa có xác nhận hạn mức, số dư mới, khoản đang giữ và chi phí tối đa của mỗi request cho đợt này. Không gọi provider thật. Chưa có điểm chất lượng, chi phí hay độ trễ live. Giữ cấu hình hiện hành và chưa mở D.

[Lịch offline seed 17](p0-dry-run.json) gồm 23 bộ ba. Không đưa lời chào vào điểm điều tra. Không chạy job tiêu đề.

| Mẫu | Hội thoại | Lượt gửi | Lượt chấm |
|---|---:|---:|---:|
| T17 mỗi nhánh | 8 | 9 | 9 |
| Sao Mai mỗi nhánh | 15 | 20 | 15 |
| Tổng A/B/C | 69 | 87 | 72 |

Replay T04 đã qua cả 8 kịch bản. Trong lần kiểm tra riêng với PostgreSQL tạm và provider giả lập, ba job có giao việc cho Work đã hoàn tất. B và C gửi cùng payload Work, chỉ C có biên nhận nạp gói. Kiểm tra này không đo chất lượng model. Chưa chạy trọn luồng trình duyệt trên demo.

Xem [cách chạy, chấm ẩn nhánh và quy tắc quyết định](README.md).
