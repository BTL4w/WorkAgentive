# Generic UI · 02/01/2027

## GUI.0

[T57.11](t57-11.md) đạt 8/8 với ranked, visual, table, timeline. Hội thoại
47d4b4 giữ bố cục cũ. Trước đợt này, bản demo chỉ có 83 câu trả lời văn bản,
5 câu hỏi, 13 lỗi và 2 khối hoạt động. Không có lần chạy Work Intelligence,
nên chưa có mẫu danh sách Work có thể dùng làm đối chứng.

Chạy luân phiên `TEST_DUE=2027-01-31 node ../ai/evaluations/t57/live.cjs combined`
và cùng lệnh với `TEST_LAYOUT=visual` từ frontend trên cùng demo, gpt-6-luna,
proxy cục bộ và worker T57. Đọc TOOL_ARGUMENTS và [metrics.sql](metrics.sql).
Cờ trống nghĩa là không gửi simulation_only. Không bấm duyệt.

| Phiên | Visual | Cờ | Giây | Gọi | Vào | Ra |
|---|---|---|---:|---:|---:|---:|
|986376|–|–|37.24|6|19084|1254|
|92d311|Có|–|35.25|6|19208|1188|
|e920e8|–|–|25.76|6|18977|955|
|b32db3|Có|–|29.35|6|19137|1114|
|f567d7|–|–|27.25|6|19054|1043|
|6c588d|Có|–|18.10|5|20340|522|

6c588d chỉ có văn bản, 5 ca còn lại hiển thị phương án. Không có bằng chứng
định dạng là nguyên nhân duy nhất. Sau khi làm rõ một mô phỏng kết hợp vẫn là
một mục tiêu trong prompt và mô tả trường, lặp lại cùng thứ tự.

| Phiên | Visual | Cờ | Giây | Gọi | Vào | Ra |
|---|---|---|---:|---:|---:|---:|
|5ad845|–|true|22.50|4|13006|485|
|4e6e16|Có|true|16.21|4|13084|502|
|151dbc|–|true|23.45|4|12966|501|
|908ec1|Có|true|19.90|4|13055|503|
|523c45|–|true|23.41|4|13039|575|
|eb0667|Có|true|18.38|4|13082|574|

6/6 hiển thị phương án, 3/3 visual đúng thứ tự. Hai lượt không yêu cầu
định dạng vẫn có đề xuất bố cục. Mẫu nhỏ, không suy rộng cho model khác.
Worker có cảnh báo outbox riêng, không có lỗi HTTP model trong 12 lượt.

## GUI.1

Thử Next 16.2.12 production webpack độc lập, cùng React và Zod hiện có,
tải động hai component dùng chung bảng và chỉ số. Mỗi nguồn 16 hàng,
hai cột ngoài tên. Đo mount đồng bộ bằng flushSync trong Chromium,
10 lượt làm nóng rồi 30 lượt mỗi nguồn. Đo gzip từng chunk JS tải sau khi
trang đã sẵn sàng. Không dùng số này để dự đoán thời gian mạng hay vẽ khung hình.

| Cách dựng | Byte gzip | p95 Work (ms) | p95 tải (ms) |
|---|---:|---:|---:|
|React trực tiếp|380|1.0|0.6|
|json-render 0.24.0|40888|0.6|0.4|

Cả hai dùng cùng dữ liệu hàng và cột. Thêm ngày hạn chỉ đổi fixture nguồn
Work, không đổi component. json-render cần thêm catalog, registry, spec và
kiểm tra spec. Chênh lệch 40508 byte vượt 30 KiB. Giữ React trực tiếp.
Đây là bản thử nhỏ độc lập, khác với phép đo esbuild trong nghiên cứu ban đầu.
