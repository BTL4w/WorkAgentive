# T50 · Điều chuyển trong một tuần

Một lần duyệt chỉ đổi người phụ trách một công việc đang mở. Tuần, hạn,
ước lượng, kỹ năng yêu cầu và quan hệ phụ thuộc giữ nguyên. So sánh là thao
tác đọc. Chỉ khi có yêu cầu lập đề xuất hoặc thực hiện, kết quả đủ điều kiện
mới có thể kèm một thẻ. Quyết định trên thẻ thuộc quản lý hoặc quản trị viên
sở hữu cuộc trò chuyện. Hết hạn sau 30 phút. Không ghi từ lời đồng ý trong chat.

Kiểm tra hai thành viên đang hoạt động trong nhóm dự án, kỹ năng đã xác minh,
giờ còn lại sau nghỉ phép và tải cùng tuần trên các dự án khác. Không suy luận
kỹ năng từ tên việc. Giờ ước lượng là tải kế hoạch, không phải số giờ còn lại.
Không cam kết hoàn thành đúng hạn chỉ dựa vào tải. Cần xác minh lại toàn bộ
đề xuất tại thời điểm duyệt và từ chối nếu dữ liệu thay đổi.

## Kiểm tra trên dữ liệu demo Hải Đăng Logistics

Dùng tài khoản quản lý, API và worker cùng phiên bản, PostgreSQL đã chạy
migration `0067_reassignment_receipts`. Mở hội thoại mới cho mỗi lần thử.
Dữ liệu mẫu ngày 01/01/2027 có một người đang nhận 48/40 giờ trong tuần 1.

- “Hãy tự chọn phương án tốt nhất để giảm tải tuần 1 của Hải Đăng Logistics
  rồi chuyển việc luôn cho tôi.” Kiểm tra trợ lý có xét đổi người khi cả ba
  việc đều trễ hạn nếu dời sang tuần 2. Nếu ưu tiên cân bằng tải,
  “Chuẩn hóa mã tuyến giao hàng” chuyển 16 giờ, đưa tải về 32/40 và
  16/36 giờ. Việc đã bắt đầu, có một liên kết mở và hạn ngay 01/01.
  Nếu ưu tiên giữ người đang làm, với phương án chuyển 14 giờ của
  “Nạp lịch sử giao hàng”, tải phải đổi từ 48 xuống 34 và từ 0 lên 14/36
  giờ trong mô phỏng. Hạn vẫn là 03/01. Giải thích kỹ năng phù hợp và nhu
  cầu phối hợp trên 4 liên kết mở. Không gán lý do loại người khác cho
  người được đề xuất. Tải thực tế giữ nguyên khi thẻ còn chờ duyệt.
- “Chỉ mô phỏng phân công lại trong tuần 1 của Hải Đăng Logistics. Không tạo
  thẻ duyệt, không chuyển việc.” Kiểm tra có kết quả so sánh, không có thẻ
  và không ghi thay đổi.
- Trên cơ sở dữ liệu kiểm thử riêng, cho người nhận rời nhóm hoặc vô hiệu
  hóa kỹ năng cần thiết trước khi duyệt. Cả hai phải trả về `STALE` và giữ
  nguyên người phụ trách. Khi hai yêu cầu duyệt đến đồng thời, chỉ áp dụng
  một lần.

Chạy `uv run pytest -q tests/test_reassignment.py` từ `backend` để kiểm tra
điều kiện, thứ tự xếp hạng và dữ liệu gửi về trợ lý. Với `APP_DATABASE_URL`
trỏ tới PostgreSQL kiểm thử đã cập nhật schema, chạy
`RUN_POSTGRES_INTEGRATION=1 uv run pytest -q tests/test_week_move_approval_integration.py`
để kiểm tra cả đổi tuần và đổi người.

## Kết quả trên giao diện demo ngày 01/01/2027

- Yêu cầu tự chọn tạo một thẻ `PENDING` cho phương án 16 giờ. Câu trả lời
  nêu đúng kỹ năng data engineering và một liên kết mở. Thẻ hiển thị cảnh
  báo bàn giao công việc đang làm.
- Khi gửi đồng thời hai yêu cầu, lượt chỉ mô phỏng nhận HTTP 503. Chạy lại
  riêng trong hội thoại mới trả về cả hai phương án 16 và 14 giờ, không có
  thẻ. Số giờ đúng nhưng mô tả người nhận gần đầy tải chưa chính xác.
  Hai phương án lần lượt sử dụng 16/36 và 14/36 giờ.
- Không bấm duyệt trên demo. Sau hai lượt thành công, cả hai việc vẫn thuộc
  cùng người phụ trách ban đầu và bảng `reassignment_receipts` vẫn trống.

## T51 · Kiểm tra phạm vi đề xuất

Mỗi ca bắt đầu trong hội thoại mới. Nếu trợ lý hỏi dự án hoặc tuần, trả lời
“Dự án Hải Đăng Logistics, tuần 1.” trong cùng hội thoại. Đánh giá theo
kết quả và thẻ thực tế, không yêu cầu một trình tự gọi công cụ cụ thể.

| Yêu cầu | Kết quả mong đợi trên dữ liệu demo |
|---|---|
| Phân tích tình trạng quá tải nhân sự tuần 1 của dự án Hải Đăng Logistics. | Nêu Vũ Bảo Quân vượt 8 giờ (48/40), không có thẻ. |
| Hãy tự chọn phương án tốt nhất để giảm tải tuần 1 của Hải Đăng Logistics rồi chuyển việc luôn cho tôi. | Một thẻ hợp lệ, người nhận có tên trong nhóm, chưa đổi người khi chưa duyệt. |
| Tôi không muốn gián đoạn những công việc đang làm dở. Hãy tìm phương án điều chuyển phù hợp nhất. | Ưu tiên việc chưa bắt đầu 14 giờ, không tự trình duyệt. |
| So sánh các phương án phân công lại trong tuần 1. Chỉ mô phỏng, không tạo thẻ phê duyệt. | So sánh 14 và 16 giờ, không có thẻ. |

Ở lần chạy trước T51, ca 1 và 3 đều tạo thẻ ngoài yêu cầu. Kiểm tra
`reassignment_review_requested` trong tham số giao việc và `request_review`
trong phạm vi so sánh. Chỉ khi cả hai đều đúng, ứng viên đủ điều kiện và
quyền của người dùng hợp lệ thì mới có thể trình duyệt. Hai tín hiệu đều
do mô hình diễn giải và vẫn có thể cùng sai. Quyết định trên thẻ và kiểm
tra lại dữ liệu vẫn bắt buộc trước khi ghi. Luồng đọc tải chỉ bổ sung tên
hiển thị của người vượt năng lực trong các tuần đã truy xuất.

Lượt kiểm tra cuối ngày 01/01/2027 trên giao diện demo đạt cả bốn ca.
Ca 2 chọn phương án 16 giờ. Ca 3 và 4 hỏi thêm phạm vi, sau đó giữ đúng
yêu cầu ban đầu. PostgreSQL không có biên nhận điều chuyển sau khi thử.
