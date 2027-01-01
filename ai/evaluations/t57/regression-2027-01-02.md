# T57.10.5 · Kiểm thử lại cân bằng tải ngày 02/01/2027

Chạy Playwright với giao diện tiếng Việt, tài khoản quản lý và dữ liệu
Hải Đăng Logistics trên bản sao PostgreSQL riêng. Dùng `gpt-6-luna` qua
`codex-proxy`. [T57.9](results-2027-01-02.md) dùng DeepSeek qua OpenRouter,
nên chỉ đối chiếu kết quả nghiệp vụ giữa hai đợt. Không có số tiền thực tế
từ proxy để so sánh chi phí.

## Dời tuần với hạn 27/01

So sánh hai lượt trước và hai lượt sau thay đổi T57.10.4 trên cùng model.
Trong cả bốn lượt, hạn 27/01 nằm trong tuần 25–31/01 và cần kiểm tra
ngày hoàn thành. Dời “Đồng bộ tồn kho” giảm tải tuần 4 từ 64 xuống 56/40
giờ và tăng tải tuần 5 từ 28 lên 36/40 giờ. Bảng không cho soạn yêu cầu
duyệt với hạn này.

| Phiên bản | Mã | Giây | Gọi model | Token vào | Token ra |
| --- | --- | ---: | ---: | ---: | ---: |
| Trước | 3bbbc9 | 49,98 | 6 | 27.538 | 899 |
| Trước | fda6e7 | 27,49 | 6 | 26.113 | 696 |
| Sau | b2f7fd | 32,87 | 5 | 23.414 | 580 |
| Sau | e0834a | 28,21 | 5 | 23.875 | 695 |

Thời gian trung vị giảm từ 38,74 xuống 30,54 giây. Tổng token trung
bình mỗi lượt giảm từ 27.623 xuống 24.282. Mẫu nhỏ và cả ba chỉ số
vẫn vượt mục tiêu đề xuất 12 giây, 4 lần gọi và 22.000 token.

## Chạy lại sau commit 16b3508

Dùng [quy trình T57.9](README.md#t579--đánh-giá-từ-chat-đến-dữ-liệu-đã-ghi)
và [metrics.sql](metrics.sql). Mã là sáu ký tự đầu của mã hội thoại.
Thời gian từ lúc tạo đến khi kết thúc lượt có gồm chờ worker, đặc biệt
khi chạy chồng ca chia việc và chọn phương án. Các lượt trong bảng đều
có đủ bản ghi quyết toán MODEL. Kiểm tra riêng kết quả nghiệp vụ kể cả
khi trạng thái lượt là `COMPLETED`.

| Ca | Mã | Giây | Gọi model | Token vào | Token ra | Kết quả |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Đổi người | 3c5d98 | 45,12 | 8 | 31.980 | 1.089 | Cả ba phương án chuyển 30 giờ, mỗi người còn 6 giờ dự phòng. |
| Chọn số 2 | 3c5d98 | 56,10 | 2 | 11.709 | 295 | Không đạt. Trợ lý báo không xác minh được ngữ cảnh dự án. Thiếu thẻ chờ duyệt. |
| Chia ba miền | 8e08ec | 74,57 | 6 | 21.935 | 798 | Bảng đúng 6/4/4 giờ, tải 40/40 và 36/36. Câu kết chỉ nhắc một người chạm công suất dù cả hai đều đầy tải. |
| Chặn hạn | 7f3fd5 | 40,94 | 5 | 20.595 | 600 | Chặn đúng cả 8 việc hạn 24/01 trước tuần bắt đầu 25/01. |
| Kết hợp, hạn 27/01 | eafa18 | 35,13 | 6 | 22.077 | 895 | Tải tuần 4 còn 29 và 27 giờ. Cảnh báo kiểm tra lịch ngày có trong chi tiết, phần chữ bỏ sót lưu ý này. |
| Dời, hạn 31/01 | c09acf | 35,75 | 5 | 23.804 | 859 | Đúng 8 giờ dời, còn quá tải 16 giờ. Có thể soạn yêu cầu duyệt cho tuần 5. |
| Kết hợp, hạn 31/01 | b0d51e | 30,93 | 6 | 22.219 | 889 | Chuyển 23 giờ, dời 8 giờ và chia 4 + 4 giờ. Tuần 4 hết quá tải. |
| Đổi người lần 2 | ec2d11 | 25,12 | 5 | 21.703 | 725 | Đúng ba phương án và tải sau chuyển. |
| Chọn số 2 lần 2 | ec2d11 | 18,79 | 2 | 11.772 | 408 | Không đạt. Trợ lý hỏi lại chi tiết đã có ở bảng. |

## Đối chiếu phê duyệt

Cả hai lượt chọn bằng tin nhắn đều chỉ có Orchestrator trong `agent_runs`
và không tạo thẻ. Không thể dựa vào lời giải thích của model để kết luận
dự án thiếu quyền hay phương án không tồn tại.

Trên bản sao, chọn trực tiếp hàng 2 trong bảng `ec2d11`, mở xem trước
và kiểm tra thẻ `PENDING` ở 375 px. Sau khi duyệt, thẻ giữ cùng mã,
chuyển sang `APPLIED` và mất nút duyệt sau tải lại. Đối chiếu PostgreSQL
cho thấy chỉ Đồng bộ tồn kho, Đối chiếu phí giao hàng, Kiểm tra dữ liệu
GPS và Đối soát đơn hoàn đổi người và tăng phiên bản một lần. Cả tám
việc giữ nguyên tuần, hạn và giờ. Không duyệt lại phương án kết hợp
trên giao diện trong đợt này. Bộ kiểm thử backend của phiên trước ghi
nhận 116 ca qua, gồm các ca phê duyệt với PostgreSQL.

## Lượt ngoài bảng

Lượt dời `0d1286` hết số lần thử. Lượt đổi người `dc3627` hỏi lại tên
dự án. Năm lượt `326ef4`, `5ea314`, `7e0d4c`, `59de08`, `7f6d30`
bị `MODEL_UNAVAILABLE` khi proxy trả HTTP 401. Không dùng các lượt này
để đo thay đổi hiệu năng. Chưa đủ điều kiện đóng T57.

## Kiểm tra lại lựa chọn bằng số

Trong `runtime/delegation.py`, Assignment cần tham chiếu dự án do runtime
cấp ở lượt hiện tại. Các tham chiếu đọc giữ lại cho Work và Risk không
cấp quyền này. Orchestrator nay được hướng dẫn tra lại dự án khi cần
và chuyển số phương án cho Assignment. Dịch vụ vẫn xác minh người dùng,
dự án và kết quả ngay trước tin nhắn chọn. Không mở rộng quyền hay yêu
cầu model dựng lại danh sách công việc.

Chạy hai lần `node ../ai/evaluations/t57/live.cjs team` trong hai hội
thoại mới với dữ liệu ở bước 1. Mỗi lần kiểm tra ba dòng, chọn số 2
bằng tin nhắn và so sánh toàn bộ thay đổi trên thẻ với hàng 2. Chỉ
kiểm tra nút duyệt, không bấm.

| Ca | Mã | Giây | Gọi model | Token vào | Token ra |
| --- | --- | ---: | ---: | ---: | ---: |
| Đổi người | 0b2614 | 36,82 | 5 | 21.615 | 829 |
| Chọn số 2 | 0b2614 | 30,93 | 5 | 21.528 | 462 |
| Đổi người | 6306df | 33,02 | 5 | 21.761 | 927 |
| Chọn số 2 | 6306df | 26,41 | 5 | 21.926 | 432 |

Cả hai lượt chọn đều tạo đúng thẻ `PENDING` cho bốn việc ở hàng 2.
Trước sửa, không lượt nào trong hai hội thoại tạo được thẻ bằng tin
nhắn. Lượt thành công cần 5 lần gọi model so với 2 lần khi dừng sớm.
Mẫu này chưa đủ để kết luận về độ ổn định ở các dự án khác.
