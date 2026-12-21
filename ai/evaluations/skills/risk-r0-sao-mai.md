# R0 · Kiểm tra Risk trước khi tiếp tục Work Intelligence

Ngày 21/12/2026, mốc [P1](work-1.5-sao-mai-p1-3a29906.md) tại `9a94bc7`.
Dùng bản sao PostgreSQL Sao Mai, manager và múi giờ Asia/Ho_Chi_Minh của P1.
Đọc lại dữ liệu đã lưu, không chạy model hay yêu cầu tính lại điểm.

## Dữ liệu và đường đọc

- Trong 50 đánh giá đã lưu có 38 READY, 11 UNAVAILABLE với REFRESH_EXPIRED
  và 1 UNAVAILABLE với MODEL_UNAVAILABLE. Đây là lịch sử nhiều ngày.
  Không có cặp READY nào cùng việc và cùng mã băm đầu vào để đo độ lặp lại.
- Với từng việc, đọc `RiskRepository.current` sau khi xác thực quyền, đối chiếu
  với `RiskReadService.read` dùng bởi agent, rồi đọc lại với fingerprint vừa nhận.
  Cả 10 khớp về ID đánh giá, trạng thái READY, điểm, mức và lời giải thích.
  Kiểm tra lại tham chiếu nguồn bằng `validate_risk_judgment` và mức bằng
  `risk_band`. Kết quả theo hạn việc là 10, 25, 72, 72, 16, 72, 70, 75, 78, 70.
  Đổi múi giờ sang UTC làm thay đổi snapshot và cả 10 trả STALE như P0.
- [Worker](../../../backend/app/modules/risk/application/risk_service.py)
  nhận job, gọi model ngoài giao dịch, kiểm tra lại dữ liệu trước khi lưu.
  [Quy tắc miền](../../../backend/app/modules/risk/domain/assessments.py)
  kiểm tra điểm và ID nguồn. Điểm thể hiện ưu tiên rà soát của từng việc.
  Tổng hợp tuần lấy điểm READY lớn nhất và ghi nhận phần còn thiếu.
  Điểm này không đo xác suất trễ hoặc số việc bị ảnh hưởng dây chuyền.
- Đường đọc của nhân viên giới hạn bằng chứng theo quyền. Khi phát lại,
  [adapter](../../../backend/app/modules/assistant/adapters/risk_tools.py)
  xác minh lại quyền và fingerprint. Không ghép kết quả khác người dùng,
  phiên bản hoặc lượt chạy để tuyên bố đủ điểm.

## Lỗi tái hiện và thay đổi ban đầu

[RiskRepository.inputs](../../../backend/app/modules/risk/adapters/repository.py)
trước đây lấy ngày mở blocker theo múi giờ phiên SQL, còn ngày đánh giá theo
múi giờ báo cáo. Blocker mở 17:30 UTC Chủ nhật 20/12, tức 00:30 thứ Hai
21/12 ở Việt Nam. Đánh giá lúc 05:00 UTC ngày 21/12 phải ra 0 ngày làm việc
ở Việt Nam và 1 ngày theo UTC, vì ngày mở không tính. Trước sửa cả hai đều
ra 1. Sau sửa hai đầu mốc cùng dùng múi giờ báo cáo. Xem
[kiểm thử PostgreSQL](../../../backend/tests/test_risk_api_integration.py)
`test_blocker_age_uses_reporting_date_for_both_endpoints`.

Khi số ngày thay đổi, snapshot cũ có thể trở thành STALE cho tới lần đánh
giá mới. Blocker đang mở ở Sao Mai được tạo lúc 10:16 UTC, cùng ngày địa
phương. Kết quả đọc trước và sau sửa trùng nhau. Lỗi này độc lập với việc
Work chỉ đọc 2/10 điểm trong từng lượt ca 5.

## Bằng chứng cần xử lý ở R1

Ở việc nghiệm thu QR (78), phần giải thích ghi 0 giờ khả dụng. Snapshot
và quan sát chi tiết ghi 40 giờ khả dụng trong 5 ngày, 0 giờ công còn lại
đã biết, 2 việc chưa có ước lượng và chưa xác định được quá tải. Việc
sandbox (72) có cùng các giá trị năng lực. Cả hai thiếu dữ liệu tiến độ.
ID nguồn hợp lệ không đảm bảo diễn giải đúng. Chưa đủ bằng chứng để tính
lại điểm 78 hoặc đảo thứ tự hai việc.

Ưu tiên kiểm thử các trường hợp giờ khả dụng bằng 0, giờ công đã biết
bằng 0, thiếu ước lượng và thiếu năng lực. Tách số liệu có nguồn khỏi
nhận định của model. Đánh giá lặp trên cùng snapshot và chấm riêng tính
nhất quán giữa quan sát, lý do và dữ liệu đầu vào trước khi đổi chính sách
tính điểm. Đánh giá đọc nhiều việc và giải thích dự phòng ở R2–R3.
