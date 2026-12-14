# Orchid P0 · 14/12/2026

Trong 12 lượt, Work trả đủ bằng chứng 8 lần. Chỉ 2 câu trả lời đạt cả
nội dung và định dạng dẫn chứng. Chưa đủ mẫu để xếp hạng Skill hoặc kết
luận về tác động của ngôn ngữ.

## Thay đổi bộ đo

- [Dữ liệu giả lập](orchid.py) cấp tham chiếu dự án Orchid đã xác minh.
  Kiểm tra actor, ID dự án, phạm vi task và bộ lọc. `risk.read` trả
  `RiskToolOutput` với trạng thái `UNAVAILABLE` khi chưa có đánh giá.
  Fingerprint cũ bị từ chối.
- Đồ thị duyệt theo chiều rộng, sắp theo UUID liên kết trong mỗi lớp.
  Với giới hạn 5, trang đầu chứa 5 liên kết và trang sau chứa 2.
  Mỗi trang kèm mốc truy vấn và các task ở hai đầu liên kết.
- [Bài chạy](orchid_trial.py) kiểm tra truy vấn UPSTREAM từ Milestone
  sâu ít nhất 4 tầng, đủ 8 task và 7 liên kết khớp dữ liệu tool đã trả.
  Hai nhánh đúng là 7 → 6 → 5 → 4 → Milestone và 3 → 2 → 1 → Milestone.
- Khi Work hoàn tất, một lượt tổng hợp riêng nhận câu hỏi, bằng chứng và
  giới hạn từ Work. Lượt này có tối đa 1.600 token đầu ra và 60 giây.
  Đây là phép thử độc lập, chưa chạy qua Orchestrator hay giao diện ứng dụng.
- Người chấm đọc câu trả lời đã hiển thị, đánh giá ngôn ngữ, đủ bảy gói
  chưa xong có thể gây trễ và không có kết luận thiếu căn cứ. Mã chấm
  kiểm tra riêng bảy bộ gồm nhãn nguồn, tiêu đề chính xác của task trước
  và task sau. UUID thay tiêu đề hoặc thêm UUID vào tiêu đề đều trượt
  tiêu chí định dạng dù có thể diễn giải đúng.
  [Dữ liệu lưu](orchid-p0.jsonl) chỉ có chỉ số, đánh giá và SHA-256 của
  câu trả lời. Có thể tính lại điểm tổng, không thể đọc lại nguyên văn.

## Chạy thử

Mỗi nhóm A–F chạy một lần mỗi ngôn ngữ, xáo trộn bằng seed 75219.
Dùng `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter, `sail-research/fp4`.
Work 1.4 giữ 508.000 token vào, 4.000 ra, tối đa 5 lần gọi model và
8 lần gọi tool trong 60 giây. Có 49 yêu cầu kể cả tổng hợp. Chi phí theo
usage là 0,0048884199 USD. Do đã đổi dữ liệu đầu vào, phân trang và tiêu
chí chấm, không so trực tiếp với 60 lượt cũ.

| Tiêu chí | VI | EN | Tổng |
|---|---:|---:|---:|
| Đủ bằng chứng đúng phạm vi | 2 | 6 | 8 |
| Có câu trả lời | 2 | 6 | 8 |
| Đúng ngôn ngữ | 2 | 5 | 7 |
| Đạt cả ba tiêu chí nội dung | 1 | 3 | 4 |
| Dẫn chứng đúng định dạng và chiều | 1 | 1 | 2 |
| Đạt toàn bộ | 1 | 1 | 2 |

A, B, C và F tiếng Việt dừng với `MODEL_INVALID_OUTPUT` trước khi
thực thi tool. Cần kiểm tra bước xử lý đầu ra model để xác định nguyên nhân.
A tiếng Anh đảo chiều liên kết. C tiếng Anh suy ra chu trình không tồn tại.
B tiếng Anh trả lời bằng tiếng Trung. E tiếng Việt khẳng định không có
trang blocker UNIQUE dù tool đã trả trang rỗng thành công.
D và E tiếng Anh đạt nội dung nhưng dùng UUID trong trường tiêu đề.
D tiếng Việt và F tiếng Anh đạt toàn bộ.

## Kiểm tra từ thư mục ai

```sh
uv run --locked --group dev python -m pytest -q tests/test_orchid.py
uv run --locked --group dev python -m evaluations.skills.ablation.orchid_scorecard
```

Để chạy mới, gọi `await run_trial(work, synthesis, arm, locale)` với hai
gateway đã cấu hình, nhóm A–F và `vi` hoặc `en`. Chạy tuần tự vì phép thử
thay tạm bộ nạp Skill trong tiến trình. Chấm `answer.render()` trước khi
xem nhóm, gắn `Review` với `trial.answer_digest`. Giữ lượt lỗi với
`review=None` khi không có câu trả lời. Gom đủ 12 `Row` rồi gọi `summarize`.
