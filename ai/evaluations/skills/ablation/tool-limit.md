# So sánh 3 và 8 lượt gọi tool trong Work 1.4

Commit `7ad8a4e` đặt mặc định 508.000 token đầu vào và 4.000 đầu ra cho
mỗi lượt điều tra Work 1.4. Các bản cũ và lựa chọn phiên bản của ứng dụng
giữ nguyên. Work 1.4 đã hỗ trợ tối đa 8 lượt gọi tool. [Bộ đo Orchid](orchid_budget.py)
lấy giới hạn từ manifest thay cho mức 3 của [lần trước](budget-512k.md).
Mỗi lượt vẫn có tối đa 5 lần gọi model trong 60 giây. Ngân sách được cấp
thực tế có thể thấp hơn nếu agent cha còn ít lượt đọc.

Giữ nguyên 60 tổ hợp nhóm, câu hỏi và lần lặp. Model nhận số lượt đọc còn
lại trong yêu cầu. Thay đổi giới hạn cũng có thể thay đổi lựa chọn của model
ngay từ bước đầu. Điểm chặt yêu cầu truy vấn đúng dự án, đúng mốc theo hướng
UPSTREAM, độ sâu ít nhất 4 và trả đủ 8 việc, 7 liên kết. Đồ thị giả lập vẫn
trả tất cả cạnh trong một lần đọc. Chưa đo phân trang thật hoặc câu trả lời
cuối cho người dùng.

Có thể xem [dữ liệu 8 lượt](trials-512k-8tools.jsonl) và đối chiếu ngoại
tuyến từ thư mục ai bằng các lệnh sau.

```bash
uv run --locked --group dev python evaluations/skills/ablation/compare_budgets.py
uv run --locked --group dev python evaluations/skills/ablation/replay_budget.py
```

## Kết quả

| Chỉ số | 3 tool calls | 8 tool calls |
|---|---:|---:|
| Đủ bằng chứng / 60 | 48 | 52 |
| Đủ bằng chứng và đúng ID dự án / 60 | 45 | 48 |
| Tool thực thi | 163 | 368 |
| Trong đó có work.read_blockers | 0 | 184 |
| Lần gọi model | 181 | 240 |
| Trung vị thời gian (giây) | 6.16 | 12.725 |
| Phí của 60 lượt hoàn chỉnh (USD) | 0.0081025243 | 0.0186157504 |

| Đạt khi kiểm tra ID dự án | 3 tool calls | 8 tool calls |
|---|---:|---:|
| Sàng lọc tiếng Việt | 23/30 | 24/30 |
| Kiểm chứng tiếng Việt | 13/15 | 12/15 |
| Kiểm chứng tiếng Anh | 9/15 | 12/15 |

Có 6 lượt trượt với mã WORK_TOOL_OUTPUT_INVALID sau khi gọi risk.read.
Bộ giả lập cũ trả cấu trúc dữ liệu Work trống cho tool này, trong khi runtime
yêu cầu RiskExplanationInput. Nhóm 3 lượt gọi không thực thi risk.read.
Giữ nguyên lỗi trong điểm số. Chưa thể quy chênh lệch chất lượng cho giới
hạn tool hoặc chọn Skill tốt nhất từ một đồ thị lặp lại.

Đã chạy bù các lượt bị gián đoạn do HTTP 429 hoặc hết chỗ tạm giữ phí.
Các lần gọi đã tính phí trong các lượt bị ngắt cộng thêm 0.0003847662 USD.
Tổng phí đợt thử 8 lượt gọi là 0.0190005166 USD. Mức song song thay đổi
trong quá trình chạy nên thời gian chỉ có giá trị tham khảo.
