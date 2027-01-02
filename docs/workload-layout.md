# T57.11 · Bố cục mô phỏng tải phiên bản 1

Orchestrator có thể đề xuất `workload_layout` ngay trong lần chuyển giao mô phỏng.
Ví dụ người dùng muốn xem giờ dự phòng từng người trước phần tổng hợp.

```json
{"version":"1","blocks":["table","metrics"],"columns":["spare","after"],"group_by":"member"}
```

- Thứ tự `blocks` là thứ tự đọc. Chọn ít nhất một biểu đồ hoặc `table`, tối đa sáu khối khác nhau.
  Với bảng, chọn từ một đến bốn cột `before`, `after`, `capacity`, `spare`.
  Tên và tuần luôn đi cùng hàng. `group_by` nhận `week` hoặc `member`.
- `metrics` tổng hợp các dòng tải đang xem. `timeline` trình bày theo tuần.
  `comparison` cho phép chuyển phương án. `recommendation` dùng phương án
  đầu theo xếp hạng nghiệp vụ. Giữ nguyên số thứ tự phương án.
- Không nhận văn bản, số liệu, URL, mã thực thi, quyền hay lệnh từ bố cục.
  Ứng dụng giữ các cảnh báo, chi tiết thay đổi, lựa chọn và thẻ duyệt.
  Bố cục thiếu, sai hoặc không phù hợp dùng giao diện mặc định.

## GUI.8 · Tải hiện tại của đội trong một tuần

Với yêu cầu “Phân tích tải công việc tuần 1 của đội Hải Đăng Logistics và hiển thị bằng biểu đồ thanh”, Orchestrator chuyển một tham chiếu dự án đã xác minh cùng `current_workload_week: 1` cho Assignment. Bố cục có thể gồm `{"blocks":["bars"],"group_by":"member"}`. Lượt đọc này không tạo phương án hay thẻ duyệt.

Backend đối chiếu `current_workload` với dữ liệu đọc lại theo quyền của người yêu cầu, dự án và tuần. Bảng trong lịch sử thể hiện thời điểm tra cứu. Số việc đang mở chỉ tính trong dự án, còn số giờ gồm cả phân bổ ở dự án khác trong tuần đó.

- Giao diện hỗ trợ `bars`, `table` và `metrics`. Mặc định hiển thị chỉ số rồi đến biểu đồ. Hai cột `before` và `after` cùng đại diện cho giờ đã phân bổ và chỉ hiển thị một lần.
- Khi thiếu ước lượng, số giờ đã biết là cận dưới. Khi thiếu công suất hoặc ước lượng, giao diện không kết luận số giờ dư hay thiếu. Công suất 0 giờ khác với chưa biết công suất.
- Khi kiểm thử, tải lại hội thoại và đối chiếu các hàng với kết quả đã lưu. Kiểm tra cả bố cục chỉ có thanh và bố cục bảng kèm chỉ số. Phần trả lời bằng văn bản nên tóm tắt nhận xét, tránh vẽ lại biểu đồ bằng ký tự.

## GUI.9 · Biểu đồ trong thẻ chat

So sánh theo cách tích hợp React, khả năng đọc bằng công nghệ hỗ trợ và quyền kiểm soát dữ liệu hiển thị.

- [Chart.js](https://www.chartjs.org/docs/latest/general/accessibility.html) vẽ trên canvas. Cần cung cấp nội dung tương đương cho trình đọc màn hình.
- [Recharts](https://recharts.github.io/en-US/) cung cấp các component React. Phù hợp khi cần hệ trục và tương tác tích hợp sẵn.
- Chọn [d3-shape](https://d3js.org/d3-shape) để tính đường SVG. React quản lý nhãn, số liệu, bố cục và màu theo giao diện hiện có. Đổi lại ứng dụng tự quản lý trục và chú giải. Lockfile thêm hai gói runtime gồm d3-shape và d3-path.

Chỉ adapter của ứng dụng tạo chuỗi số liệu từ các hàng đã xác minh. Model chỉ chọn loại biểu đồ và thứ tự. Nhãn và giá trị vẫn đọc được khi không phân biệt màu.

- Tải một tuần dùng `pie` hoặc `donut` cho tỷ trọng giờ, `grouped` cho giờ phân bổ so với công suất, `stacked` cho giờ trong công suất, còn dư và vượt tải. Nếu có hơn sáu hàng, biểu đồ tỷ trọng giữ năm hàng lớn nhất và gộp phần còn lại vào “Khác”.
- Mô phỏng dùng `grouped` cho trước và sau, các biểu đồ khác dùng giờ sau mô phỏng. `line` và `area` cần ít nhất hai tuần và chỉ cộng các hàng hiển thị của từng tuần. Khi không đủ dữ liệu vẽ, giao diện giữ bảng hoặc thanh để tra cứu.
- Với `task_layout`, luôn kèm bảng. `bars`, `pie` và `donut` yêu cầu `group_by: "status"`. `line` và `area` đếm việc theo ngày đến hạn đã biết trên các hàng được trích dẫn. Không dùng những mốc này để suy ra lịch sử hoàn thành.

### Dashboard trong một câu trả lời

Ví dụ cho tải tuần 1 của đội Hải Đăng Logistics, với chỉ số tổng hợp, tỷ trọng giờ, so sánh với công suất và bảng chi tiết.

```json
{"blocks":["metrics","donut","grouped","table"],"columns":["before","capacity","spare"],"group_by":"member"}
```

Các biểu đồ liền nhau dùng hai cột khi thẻ rộng từ 42 rem, một cột khi hẹp hơn. Với tải hiện tại, `bars` cũng ghép cột khi nằm cạnh một biểu đồ khác. Khi chỉ một nhóm có số giờ dương, vòng donut thu nhỏ và chú giải vẫn ghi các giá trị bằng 0. Bảng, chỉ số và nút chọn phương án giữ vị trí theo thứ tự đọc. Mỗi thẻ chỉ sử dụng dữ liệu của lượt đọc hoặc phương án đang xem.

Khi một lượt đọc tải hiện tại đã được xác minh và không kèm nhiệm vụ khác, Orchestrator được hướng dẫn nêu nhận xét trong tối đa hai câu, trừ khi người dùng yêu cầu chi tiết hơn. Đây là hướng dẫn khi tạo câu trả lời mới. Nội dung đã lưu được giữ nguyên.

Ứng dụng chỉ tính tổng khi mọi hàng có đủ ước lượng và công suất. Tổng giờ còn trống cộng phần dư dương của từng người. Số dư ròng của đội bằng tổng giờ còn trống trừ tổng giờ vượt tải. Ví dụ ba người còn 36, 36 và 40 giờ, một người vượt 8 giờ. Ba người còn 112 giờ, đội dư ròng 104 giờ. Các tổng này không chứng minh việc có thể chuyển giao.

### Kiểm thử dashboard

- Từ `frontend`, chạy `pnpm test src/features/assistant/generative-ui src/features/assistant/transcript.test.tsx`. Các ca kiểm tra gồm thiếu ước lượng, không rõ công suất, tổng giờ bằng 0, đội 100 người, thời gian và thứ tự khối.
- Ca Playwright `e2e/assistant-dashboard.spec.ts` dùng lịch sử mẫu, tải lại và kiểm tra vị trí, độ rộng và kích thước SVG ở 1440 px và 390 px.
- Trên môi trường demo, hỏi “Phân tích tải công việc hiện tại của đội Hải Đăng Logistics tuần 1. Tạo dashboard gồm thẻ chỉ số tổng hợp, biểu đồ donut tỷ trọng giờ đã phân bổ, biểu đồ thanh nhóm so sánh giờ phân bổ với công suất từng người và bảng chi tiết giờ phân bổ, công suất, giờ dư hoặc thiếu. Nhận xét ngắn gọn.”
- Đối chiếu với các hàng `current_workload` khi tải lại. Đo từ lúc tải lại đến khi biểu đồ đầu tiên hiện ra bằng `performance.now()` trên trang mới, lặp ba lần sau khi đã tải trang một lần. Phép đo này gồm thời gian tải ứng dụng và đọc hội thoại, không bao gồm thời gian sinh câu trả lời mới.

## GUI.10 · Bố cục lồng nhau và hai dashboard độc lập

V1 vẫn nhận tối đa sáu khối theo thứ tự đọc. V2 bổ sung cây `root` cho
`task_layout` hoặc `workload_layout`. Lá là tên khối có sẵn trong nghiệp vụ đó.
Danh sách `blocks` phải khớp chính xác các lá từ trái sang phải, không lặp.
Ví dụ một dashboard tải tuần dành một phần ba chiều rộng cho biểu đồ tỷ trọng.

```json
{
  "version": "2",
  "blocks": ["metrics", "donut", "grouped", "table"],
  "columns": ["before", "capacity", "spare"],
  "group_by": "member",
  "root": {
    "type": "column",
    "children": [
      "metrics",
      {"type": "row", "weights": [1, 2], "children": ["donut", "grouped"]},
      {"type": "collapsible", "children": ["table"]}
    ]
  }
}
```

- Tối đa 20 nút, 8 lá, 4 cấp tính cả gốc và lá. Mỗi nhóm có 1–8 con.
  `row` có tối đa 3 con với trọng số nguyên 1–3 cho từng con nếu có.
  `grid` cần `columns` là số cột 1–3. Dưới 42 rem mỗi nhóm về một cột.
- `section` nhóm nội dung, `collapsible` thu gọn chi tiết, `tabs` có tối đa 5 thẻ.
  Dùng mũi tên trái, phải, Home và End để chuyển thẻ. Ứng dụng đặt nhãn theo ngôn ngữ.
  `comparison` và `recommendation` luôn nằm ngoài thẻ và phần thu gọn.
- Lượt đọc tải hiện tại chỉ nhận metrics, bars, table, pie, donut, grouped, stacked.
  Với công việc, giữ bảng trích dẫn và quy tắc trục của GUI.9. Cây sai bị bỏ qua.
  Dữ liệu xác minh, cảnh báo và quyền duyệt vẫn do ứng dụng quản lý.

### Hai dashboard trong cùng một câu trả lời

Ví dụ “Cho tôi bảng công việc dự án Hải Đăng Logistics kèm trạng thái và một
dashboard riêng về tải nhân sự tuần 1 với donut và thanh nhóm.”

Orchestrator xác định dự án, đọc Work với `task_layout`, sau đó đọc Assignment
với `current_workload_week` và `workload_layout`. Sau khi có tải, vòng gọi tool
dừng để tổng hợp. Mỗi lần chuyển giao chỉ có một bố cục. Backend xác minh các
trích dẫn TASK của một lần đọc Work và gắn tải tuần từ kết quả Assignment.
Hai thẻ dùng chung tin nhắn, mỗi thẻ chỉ nhận dữ liệu của mình. Tải lại hội thoại
không chạy lại model. Khi trích dẫn hết hiệu lực, thẻ tải tuần vẫn có thể hiển thị.

Giữ các điều kiện bật tính năng hiện có. Tổ chức cần thuộc
`APP_GENERATIVE_UI_WORK_ORGANIZATIONS`, frontend cần `NEXT_PUBLIC_GENERATIVE_UI_WORK=true`
và người xem cần quyền xem tải. Cấu hình Orchestrator phải hỗ trợ trả lời có
trích dẫn cấu trúc (ca kiểm thử dùng v16). Luồng bắt buộc duyệt Markdown và
cấu hình ngân sách chỉ đếm văn bản vẫn tắt bố cục Task.
`NEXT_PUBLIC_GENERATIVE_UI_WORKLOAD=true` bật trình bày nâng cao cho mô phỏng.

### Đo chi phí và kiểm thử

Từ `ai`, chạy `.venv/bin/python evaluations/dashboard_context.py /path/to/tokenizer.json`.
Bản chiếu gửi model dùng chung tên cột khi có lợi. Bản lưu vẫn giữ từng dòng.
Với tokenizer Qwen2.5-3B-Instruct cục bộ, JSON mẫu 1, 12 và 100 người lần lượt
đổi từ 38, 273, 2297 thành 38, 179, 1411 token. Mẫu 100 người mất khoảng
160 µs để chuyển đổi và mã hóa JSON so với 42 µs ban đầu trên máy thử.
Đây là chi phí xử lý cục bộ. Với prompt v16 bật cả Work và Assignment, riêng
hướng dẫn và schema tham số delegation tăng tổng cộng 57 token so với d9d1451 (hướng dẫn từ 3704 xuống 3539, schema từ 1105 lên 1327).
Tổng chi phí còn phụ thuộc số lượt và lượng dữ liệu. Không thêm lần gọi model riêng cho layout.

- Kiểm tra hợp đồng chung qua `generative-ui/layout-cases.json`. Ca Orchestrator
  `test_task_citations_survive_separate_verified_weekly_read` chạy với gateway giả lập.
- Trên PostgreSQL thử nghiệm đã migrate, chạy `RUN_POSTGRES_INTEGRATION=1 .venv/bin/pytest tests/test_assistant_task_views.py`
  từ `backend` để kiểm tra tải lại, trích dẫn sai và đổi quyền.
- Trong `frontend`, chạy các bài GUI.9 và `pnpm test:e2e e2e/assistant-dashboard.spec.ts`
  sau khi build cho API E2E. Đối chiếu tỷ lệ 1:2 trên desktop và một cột trên mobile.
