# R2 · Đọc và kiểm tra lại nhiều công việc

Ngày 21/12/2026. Mốc trước sửa `d3973fb`. **Giữ `read_many` nội bộ** để
kiểm tra lại các nguồn trước khi trả kết quả. Chưa mở thêm công cụ cho
agent. Mười ngữ cảnh đầy đủ của Sao Mai chiếm 51.512 byte UTF-8 khi cộng
kích thước từng đối tượng JSON. Việc nạp cả nhóm vào model cần được so sánh
với bản tóm tắt có nguồn trong bài đánh giá độ phủ Work. Chưa có bằng chứng
rằng tăng số ngữ cảnh giúp model trả lời tốt hơn.

## Vòng đời và phân quyền

[RiskReadService](../../../backend/app/modules/risk/application/read_service.py)
nhận 1–20 ID khác nhau trong một giao dịch. Khi yêu cầu kiểm tra lại,
[adapter](../../../backend/app/modules/assistant/adapters/risk_tools.py) truyền
fingerprint của việc chính và các việc tiền nhiệm. Công cụ `risk.read` vẫn
chỉ đọc một việc. Đọc theo nhóm không tạo job hay gọi model.

- Kiểm tra trường hợp chưa có điểm, đang chờ, có điểm và dữ liệu đã thay
  đổi. Bản ghi STALE không trả điểm, mức, lý do hoặc khuyến nghị cũ.
  Fingerprint từ lần chờ không còn hợp lệ khi có điểm. Sau khi tăng phiên
  bản việc thứ hai, cả yêu cầu dùng fingerprint cũ bị từ chối.
- Với cùng một việc, quản lý đọc được điểm, nhân viên phụ trách chỉ thấy
  nguồn cho phép. Fingerprint của quản lý không dùng được cho nhân viên.
  Nếu việc đầu được phép nhưng việc sau thuộc người khác hoặc tổ chức
  khác, dịch vụ từ chối cả nhóm. Kiểm tra lại sau khi hạ vai trò và vô
  hiệu hóa thành viên, dù đối tượng actor vẫn mang vai trò ban đầu.
- [Repository](../../../backend/app/modules/risk/adapters/repository.py)
  dùng ngay công việc và quyền quản lý đã xác minh cho chính lần dựng
  ngữ cảnh đó. Không giữ bộ nhớ đệm qua các việc hay giao dịch. Mỗi việc
  vẫn kiểm tra thành viên đang hoạt động và quyền từ PostgreSQL. Một
  giao dịch không đảm bảo mọi câu lệnh ở READ COMMITTED cùng nhìn thấy
  một thời điểm. Chưa đo trường hợp ghi đồng thời giữa hai lượt đọc.

## Chi phí trên dữ liệu Sao Mai

Dùng quản lý của dự án và múi giờ Asia/Ho_Chi_Minh với cùng 10 việc theo
thứ tự hạn ở [R0](risk-r0-sao-mai.md). Đọc khởi động để lấy fingerprint,
sau đó chạy ba lần mỗi cấu hình, đếm sự kiện SQLAlchemy
`before_cursor_execute` và đo thời gian toàn bộ lượt đọc trên máy cục bộ.
Mỗi lần đối chiếu toàn bộ ngữ cảnh với lần khởi động của cùng cấu hình.
Cả trước và sau sửa, 10/10 READY và điểm khớp R0. Không ghi lại đánh giá.

| Cách đọc | SQL trước | SQL sau | Trung vị trước (ms) | Trung vị sau (ms) |
|---|---:|---:|---:|---:|
| Việc đầu tiên | 20 | 17 | 41,2 | 44,2 |
| Nhóm 10 việc | 215 | 185 | 252,5 | 234,6 |
| 10 lần đọc riêng | 233 | 203 | 252,7 | 392,0 |

Nhóm 10 giảm 30 câu lệnh (14%). Thời gian sau sửa của nhóm là 230,6,
237,2 và 234,6 ms. Mười lần đọc riêng dao động từ 243,5 đến 564,5 ms.
Ba mẫu chỉ đủ mô tả lần đo này. Chưa thể kết luận độ trễ ổn định dưới tải.

## Kiểm thử PostgreSQL có thể chạy lại

[Ba bài test_batch](../../../backend/tests/test_risk_api_integration.py)
dùng dữ liệu tổng hợp trong giao dịch được hoàn tác. Dữ liệu đo chi phí
gồm 20 việc cùng người phụ trách, chưa có tuần hay tiền nhiệm. Số câu lệnh
gồm cả savepoint và thiết lập phạm vi tổ chức. Các ngưỡng này chỉ áp dụng
cho bộ dữ liệu thử. Việc có nhiều tiền nhiệm còn phát sinh truy vấn riêng.

| Vai trò | 1 việc trước → sau | 10 việc trước → sau | 20 việc trước → sau |
|---|---:|---:|---:|
| Quản lý | 20 → 17 | 164 → 134 | 324 → 264 |
| Nhân viên | 12 → 11 | 84 → 74 | 164 → 144 |

Trong thư mục backend với APP_DATABASE_URL trỏ tới PostgreSQL thử nghiệm
đã chạy migration, dùng lệnh sau.

```sh
RUN_POSTGRES_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_risk_api_integration.py -k batch
```
