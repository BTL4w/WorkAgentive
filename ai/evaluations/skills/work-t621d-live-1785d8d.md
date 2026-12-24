# Sao Mai Checkout · T6.2.1d · 24/12/2026

**12/12 lượt trả lời, nhưng chỉ 11 lượt nhận được bằng chứng Work.** Trong ca 5, một lượt kết thúc với thông báo thiếu dữ liệu sau ba lần giao Work thất bại. Đây là giới hạn của chỉ số ANSWERED.

## Thiết lập và kết quả

Chạy trên main tại `1785d8d` cùng các thay đổi log T6.2.1d chưa commit. Giữ cấu hình của [T6.2.1b](work-t621b-live-d40acff.md), cùng ngày và cùng dấu vân tay dữ liệu dự án. API ASGI và worker chạy Work 1.7, `work-investigation-v4`, OpenRouter `deepseek/deepseek-v4.1-flash-1017` qua `sail-research/fp4`. Giới hạn 8 lượt model gốc, 24 lượt model chung và 24 lượt tool. Chạy ca 5 ba lần song song rồi ba nhóm ca 3, 8, 7. Ca 7 dùng mốc lịch sử cũ. Các ca khác mở hội thoại mới.

| Chỉ số | T6.2 | T6.2.1b | T6.2.1d |
|---|---:|---:|---:|
| ANSWERED | 10/12 | 12/12 | 12/12 |
| Ca 8 trả lời | 1/3 | 3/3 | 3/3 |
| Trung vị thời gian job, giây | 81 | 64 | 64,5 |
| Lượt model | 111 | 105 | 97 |
| Lượt tool gồm bàn giao | 146 | 80 | 102 |
| Work đọc qua work.* | 65 | 52 | 50 |
| Lượt đọc trùng giữa các lần giao Work | 14 | 1 | 2 |
| Task phân biệt đọc Risk thành công ở ca 5 | 7, 7, 9 | 1, 1, 2 | 0, 3, 9 |
| Token vào theo HTTP | 1.295.747 | 1.104.168 | 1.150.290 |
| Token ra theo HTTP | 114.595 | 125.454 | 134.856 |
| Chi phí ghi nhận, USD | 0,08037075480 | 0,08704393800 | 0,08600880480 |

Mỗi lượt đọc trùng có cùng tool và đối số JSON với một lần giao Work trước đó trong run. Không tính Risk hoặc lặp trong cùng lần giao. Mỗi ca có ba mẫu, cách chọn công cụ khác nhau. Chưa thể quy thay đổi cho riêng T6.2.1c.

| Ca | Run | Giây | Model gốc/tổng | Tool | Bàn giao | Nguồn Work hợp lệ |
|---|---|---:|---:|---:|---:|---:|
| 3 | 77feedaf | 57 | 3/6 | 4 | 1 | 23 |
| 3 | e74c1d51 | 35 | 3/5 | 3 | 1 | 21 |
| 3 | 25c87084 | 64 | 3/8 | 9 | 1 | 23 |
| 5 | 48441fdb | 102 | 6/16 | 9 | 3 | 0 |
| 5 | 57fe0f1e | 87 | 5/12 | 10 | 3 | 24 |
| 5 | 6659b202 | 90 | 3/9 | 23 | 1 | 33 |
| 7 | bdcca564 | 65 | 2/5 | 3 | 1 | 23 |
| 7 | 7ba747bd | 47 | 2/4 | 3 | 1 | 23 |
| 7 | b496e978 | 62 | 2/6 | 4 | 1 | 23 |
| 8 | 1ebe1d63 | 129 | 5/11 | 18 | 2 | 29 |
| 8 | 5e615368 | 70 | 4/9 | 7 | 2 | 24 |
| 8 | 26d48131 | 61 | 3/6 | 9 | 1 | 26 |

## Ca 5 · Độ phủ Risk

Số task đọc thành công được tính theo `task_id` phân biệt trong kết quả `risk.read` của cả Work và Risk. Số task bàn giao lấy từ `RISK_CONTEXT` của Work và kết quả Risk đã hoàn thành. Một lượt đọc có thể chỉ phục vụ xác minh. Cả ba câu trả lời đều thiếu một phần dữ liệu được hỏi.

| Run | Lượt đọc thành công | Task đã đọc | Task bàn giao | Kết quả |
|---|---:|---:|---:|---|
| 48441fdb | 0 | 0 | 0 | Ba lần giao Work đều dừng ở WORK_SOURCE_INVALID. Câu trả lời chỉ nêu thiếu dữ liệu. |
| 57fe0f1e | 5 | 3 | 2 | Hai lần giao Risk trả về hai task có đánh giá STALE. |
| 6659b202 | 18 | 9 | 9 | Work trả 9 đánh giá STALE qua WORK_VERIFIED_EVIDENCE_ONLY với TOOL_OUTPUT_LIMIT. |

Run `48441fdb` cho thấy lỗi xảy ra trước khi gọi Risk. Lần giao Work đầu đã đọc 23 nguồn. Sau khi một truy vấn blocker bị chặn vì đã đọc đủ phạm vi, model tiếp tục dùng ADVANCED rồi gửi hai truy vấn Risk với START. Lần giao thứ hai đã đọc 22 nguồn, nhưng model trộn ADVANCED với START cho các truy vấn Risk trong cùng nhóm. Khi đã có lượt đọc thành công, START không còn hợp lệ. Runtime từ chối cả nhóm. Không lần nào trong ba lần giao Work tạo được tập để dùng lại. Nhánh T6.2.1b chỉ xử lý NO_PROGRESS.

Ưu tiên kiểm thử việc chuyển giữa các tool sau một nhóm đã đọc thành công và sau một nhóm bị từ chối. Đo riêng số task được yêu cầu, được đọc và được bàn giao. Chưa có cơ sở để nới kiểm tra nguồn hay kết luận tăng ngân sách sẽ giải quyết lỗi.

## Chẩn đoán và giới hạn

- Kiểm tra fingerprint payload và liên kết nguồn bằng `verified_work` cho thấy 11 tập hợp lệ từ 14 lần giao Work. Không có lần giao lại cho Work sau một tập hợp lệ. Không có cơ hội đo sửa ID của T6.2.1a hoặc tái sử dụng tập. T6.2.1b không kích hoạt.
- Log ghi 8 nhóm bị từ chối với WORK_SOURCE_INVALID trước thực thi. Có 4 lệnh vượt trang cuối, 4 lệnh trùng phạm vi đã đọc và 1 lệnh Risk bị từ chối khi thực thi. Các số này đếm sự kiện, không phải số run lỗi.
- Run `1ebe1d63` chạm giới hạn 8.192 token đầu ra ở bước gốc 3. Gateway chặn đầu ra bị cắt. Orchestrator cho sửa khi vẫn có công cụ, giao thêm cho Risk rồi trả lời ở bước 5. Không run nào vượt bước gốc 6. Chưa kiểm chứng được lượt sửa cuối do T6.2.1c dành riêng trên live.
- Ba lượt ca 3 đều tìm ra nhánh qua bộ kiểm thử giả lập tránh callback. Ca 7 ở hai lượt sau nhận ra sandbox nằm trên 2/3 đường. Cả ba lượt ca 8 ghi nhận mốc triển khai 22/12 đã trượt. Chưa chấm độc lập toàn bộ khuyến nghị điều hành.
- 97/97 phản hồi HTTP có mã 200. Không còn job chờ hoặc khoản MODEL, HANDOFF, TOOL chưa quyết toán. Dấu vân tay dự án, 10 task, 11 quan hệ, 2 blocker và 50 đánh giá Risk khớp trước và sau. Đã tắt tiếp nhận v4 trên bản sao rồi dừng PostgreSQL và Redis thử nghiệm.
