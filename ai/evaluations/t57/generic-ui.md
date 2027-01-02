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

## GUI.2–6 · Xem trước trên máy tính

Ảnh từ Chromium ở chiều rộng 1440 px với dữ liệu demo.

| Bố cục | Toàn màn hình | Chi tiết |
|---|---|---|
| Danh sách công việc và biểu đồ trạng thái | [Desktop](screenshots/gui-tasks-desktop.png) | [Bảng](screenshots/gui-tasks1440.png) |
| Xếp hạng theo tải | [Desktop](screenshots/gui-ranked-desktop.png) | [Xếp hạng](screenshots/gui-ranked1440.png) |
| Mô phỏng tải công việc | [Desktop](screenshots/gui-workload-desktop.png) | [Mô phỏng](screenshots/gui-workload1440.png) |

Hai nguồn dùng chung component React. Model đề xuất bố cục khi tổng hợp
câu trả lời. API kiểm tra phạm vi, phiên bản, quyền và bằng chứng trước khi
trả hàng dữ liệu. Khi thiếu dữ liệu hợp lệ hoặc lỗi dựng giao diện, người
dùng vẫn đọc được câu trả lời gốc. Biểu đồ chỉ đếm hàng đang hiển thị.

Mặc định tắt. Khi thử nội bộ, build frontend với
`NEXT_PUBLIC_GENERATIVE_UI_WORKLOAD=true` cho tải và
`NEXT_PUBLIC_GENERATIVE_UI_WORK=true` cho Work. Với Work, đặt
`APP_GENERATIVE_UI_WORK_ORGANIZATIONS='["<uuid>"]'` trên cả worker và API,
thay bằng UUID tổ chức thử nghiệm. Đặt lại `[]` trên cả hai để ngừng cấp
bố cục và dữ liệu. Giữ luồng Markdown khi cấu hình yêu cầu review hoặc
bộ đếm ngân sách chỉ hỗ trợ Markdown.

## GUI.7 · Đối chiếu trên demo

Chạy trong frontend với gpt-6-luna qua proxy cục bộ, prompt v16, cùng dữ liệu.
Đổi danh sách tổ chức trên worker giữa hai đợt, giữ API và frontend bật.
Dùng `node ../ai/evaluations/t57/live.cjs tasks plain ambiguous review`,
thêm `TEST_TASK_BASELINE=1` khi worker tắt tính năng. Dùng
`--replay tasks <uuid> ...` hoặc `--replay plain <uuid> ...` để kiểm tra lại
snapshot và DOM. Không bấm duyệt.

- Cả ba lượt yêu cầu định dạng có đúng thứ tự cột rồi đến biểu đồ.
  Cả ba lượt không yêu cầu bố cục cũng có bảng. Sáu bảng khớp 11 hàng
  bằng chứng mỗi lượt. Demo chỉ có một trạng thái nên biểu đồ có một thanh.
- Ba lượt thiếu tên dự án đều hỏi lại. Ba lượt chuẩn bị duyệt đều có
  thẻ duyệt. Cả sáu lượt đều không có bảng Work.
- Ngoài mẫu, hai yêu cầu việc cá nhân thiếu bằng chứng nên không có bảng.
  Một lượt định dạng bị ngắt khi dừng worker và hết ngân sách sau 510,84 s.
  Tính cả lượt này có 3/4 lượt định dạng thành công. Một lần trình duyệt
  hết thời gian trước khi gửi yêu cầu duyệt được chạy bù riêng.

Mỗi nhóm có ba lượt hoàn tất ở mỗi cấu hình. Bảng ghi trung bình số lần
gọi model, trung bình tổng token vào và ra, trung vị số giây xử lý của
orchestration run. Mũi tên đi từ tắt sang bật.

|Nhóm|Gọi|Token|Thay đổi|Giây|
|---|---:|---:|---:|---:|
|tasks|5.00 → 5.33|27370 → 30501|+11.4%|24.17 → 40.34|
|plain|5.00 → 5.33|27063 → 30421|+12.4%|23.08 → 38.43|
|ambiguous|2.00 → 2.00|8789 → 9163|+4.3%|5.29 → 5.68|
|review|4.00 → 4.00|18014 → 18384|+2.1%|20.83 → 21.46|

|Nhóm|Worker|Phiên|Giây|Gọi|Vào|Ra|
|---|---|---|---:|---:|---:|---:|
|tasks|Tắt|0951a8|24.25|5|26588|764|
|tasks|Tắt|efa193|24.06|5|26580|771|
|tasks|Tắt|f5a966|24.17|5|26590|816|
|tasks|Bật|f70dd7|41.71|6|31470|1568|
|tasks|Bật|22b9cd|40.34|5|27768|1569|
|tasks|Bật|085156|39.55|5|27623|1506|
|plain|Tắt|ddab76|21.99|5|26353|722|
|plain|Tắt|689403|23.08|5|26424|602|
|plain|Tắt|238fdf|24.17|5|26364|725|
|plain|Bật|48bcad|37.92|5|27700|1458|
|plain|Bật|cee452|38.43|5|27542|1476|
|plain|Bật|4fb50e|44.28|6|31512|1574|
|ambiguous|Tắt|92cea6|5.22|2|8716|83|
|ambiguous|Tắt|96273d|5.61|2|8716|71|
|ambiguous|Tắt|bdb562|5.29|2|8712|68|
|ambiguous|Bật|6bd6f2|9.86|2|9090|74|
|ambiguous|Bật|09fdeb|5.68|2|9080|79|
|ambiguous|Bật|8b2b97|5.37|2|9090|76|
|review|Tắt|7c8c06|21.53|4|17333|652|
|review|Tắt|898aeb|20.83|4|17343|658|
|review|Tắt|063e81|18.50|4|17372|684|
|review|Bật|e4bb05|22.60|4|17739|645|
|review|Bật|76a2cd|21.46|4|17701|667|
|review|Bật|53977b|21.29|4|17666|734|

Phiên 063e81 đã hoàn tất ở máy chủ khi tiến trình kiểm tra dừng.
Đã xác nhận thẻ bằng replay. Demo vẫn có cảnh báo outbox.
Chưa đo riêng p95 render toàn ứng dụng hay tỷ lệ fallback trên lưu lượng thật.

**Giữ Work tắt mặc định.** Hai nhóm danh sách vượt ngưỡng tăng 5%.
Mỗi nhóm có một lượt dùng sáu lần gọi. Ngay cả các lượt năm lần gọi
cũng có đầu ra dài hơn khi tổng hợp tham chiếu cho 11 hàng. Không có bước
gọi model riêng để vẽ. Mẫu nhỏ chưa đủ để quy toàn bộ chênh lệch cho bố cục.
Cần đo lại sau khi giảm dữ liệu lặp trong phần tổng hợp trước khi mở rộng.
