# Orchid P2 · Thử cho model viết câu dẫn

**Giữ cách diễn đạt mặc định của [P2](orchid-p2.md) khi đánh giá Skill.**
Trong hai vòng đối chứng, cách mới tạo ra 17 cách diễn đạt khác nhau
trong 20 câu hiển thị. Một số câu vẫn lặp từ hoặc thiếu chủ ngữ. Số cách
diễn đạt chưa cho biết người đọc có hiểu câu trả lời tốt hơn hay không.
Thử nghiệm chỉ thay đổi bước tổng hợp của Orchid, chưa thay đổi Orchestrator
hoặc giao diện.

## So sánh ngày 15/12/2026

| Bước tổng hợp | Vòng 1 đạt | Vòng 2 đạt | Đủ 7 trích dẫn đúng | Đạt mọi tiêu chí | Token vào / ra | Trung vị | Phí USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| P2 mặc định | 12/12 | 10/12 | 24/24 | 22/24 | 35.372 / 4.532 | 1.963 ms | 0,0013789540 |
| Model viết câu dẫn, chưa có dự phòng | 9/12 | 11/12 | 20/24 | 20/24 | 37.556 / 4.166 | 2.157,5 ms | 0,0015345545 |

- **P2 bỏ sót việc dù dẫn đúng nguồn.** Ở vòng 2, nhóm E tiếng Anh
  và C tiếng Việt cùng bỏ Package 4 khỏi danh sách việc chưa hoàn thành.
  Cả hai vẫn trích dẫn đúng Package 5 → Package 4 → Milestone.
  Khi thử bỏ đúng ID đó trên lựa chọn P2 đã lưu, cả hai câu dựng lại
  đều khớp SHA-256 của câu bị lỗi.
- **Bốn lần không có câu trả lời ở cách mới.** Ba câu thiếu vị trí
  `{target}`, trong đó một câu thiếu cả `{unfinished}`. Một câu hợp lệ
  dùng dấu ngoặc tròn mà bản thử đầu chưa cho phép. Những lượt này
  vẫn nằm trong mẫu số. Trong 20 câu hiển thị, cả 20 đủ trích dẫn
  và đạt tiêu chí nội dung. Không có cơ sở xếp hạng Skill từ các lượt này.

Mỗi vòng dùng lại đúng 12 [đầu vào Work của P2](orchid-p2-paired.jsonl)
theo `work_sha256`, gồm sáu nhóm A–F, hai ngôn ngữ và một đồ thị giả lập.
Mỗi cặp dùng cùng câu hỏi, bản ghi, giới hạn bằng chứng và hướng dẫn hệ thống.
Chỉ đổi schema trả lời và mã nhận diện lượt tổng hợp. Thứ tự cặp xáo trộn
với seed 75219, luân phiên cách nào chạy trước. Dùng
`deepseek/deepseek-v4.1-flash-1017` qua OpenRouter, `sail-research/fp4`,
tối đa 1.600 token đầu ra và 60 giây mỗi lượt. Tổng 48 yêu cầu hết
0,0029135085 USD. Không gọi lại Work. Số liệu thời gian gồm cả mạng.

[Điểm từng cặp](orchid-p2-wording.jsonl) giữ kết quả ban đầu ở `fixed`
và `narrative`. Chấm nội dung trên câu đã hiển thị, gắn với SHA-256,
theo tiêu chí ngôn ngữ, đầy đủ gói chưa xong và không suy diễn của
[P0](orchid-p0.md). Câu lặp từ nhưng đúng ngôn ngữ và đúng nghĩa vẫn
đạt. Đây là đánh giá của trợ lý trên mẫu nhỏ, chưa có người chấm độc lập.

## Thay đổi sau khi đo

Trong [bước tổng hợp](orchid_answer.py), model chọn mốc, ID việc và nguồn
như P2. Khi bật `model_wording=True` ở [run_trial](orchid_trial.py),
model viết thêm một câu có vị trí cho mốc và danh sách việc. Chương trình
điền mỗi vị trí một lần từ dữ liệu đã kiểm tra. Với danh sách rỗng chỉ có
vị trí mốc. Tên việc, thứ tự liên kết, nhãn nguồn và giới hạn bằng chứng
vẫn do chương trình hiển thị.

- Cho phép dấu ngoặc tròn. Khi câu dẫn sai cú pháp hoặc quá dài sau khi
  ghép, dùng câu P2 với **chính lựa chọn trong lượt đó**, ghi lý do vào
  `wording_fallback`. Không gọi lại model. Nếu cả câu P2 cũng quá dài,
  lượt thử báo lỗi và giữ nguyên giới hạn bằng chứng. Lỗi schema của
  gateway, nguồn sai, đường rời rạc và chu trình vẫn làm lượt thử thất bại.
- Cả hai cách đều đếm `omitted_unfinished` trên các đường đã chọn bằng
  ID và trạng thái đã xác minh. Có bỏ sót thì trượt điểm nội dung, dù
  điểm trích dẫn vẫn có thể đạt. Không tự thêm việc hay nguồn. Bộ chấm
  cũng đối chiếu toàn bộ bản ghi tool trả về khi tính độ phủ bằng chứng.
- Kiểm tra cú pháp không xác nhận được nghĩa. Chẳng hạn, câu
  `{target} could delay {unfinished}.` có thể đảo ngược ý nghĩa dù
  danh sách trích dẫn bên dưới đúng. [Test](../../../tests/test_orchid.py)
  kiểm tra rằng một đánh giá tốt của câu cũ không thể dùng cho câu này.

**Kiểm tra ngoại tuyến sau khi điều chỉnh.** Ghép 24 câu dẫn đã sinh với
lựa chọn ID và nguồn của P2 đã xác minh cho từng đầu vào, cố định lựa chọn
để kiểm tra riêng cách hiển thị. Cột `replay` ghi 21 câu dùng cách diễn đạt
của model và 3 câu dùng dự phòng. Cả 24 giữ nguyên các trích dẫn. Cả 20
câu từng hiển thị đều khớp mã băm ban đầu. Không lưu lựa chọn gốc của bốn
lượt bị loại, nên chưa biết chúng có chọn đủ việc và nguồn hay không.
Chưa có vòng gọi model mới sau khi thêm dự phòng.

## Kiểm tra lại từ thư mục ai

Dữ liệu trong Git đủ để tính lại điểm. Tệp không lưu nội dung thô để
phát lại từng lượt. Để lấy mẫu mới, gọi
`await run_trial(work, synthesis, arm, locale, model_wording=True)`.
Để so sánh trên cùng đầu vào, giữ một kết quả Work cùng `OrchidReads`
và gọi `answer_request` với hai giá trị của `model_wording` trước khi
dùng `resolve_answer` và `score`. Hai lần gọi riêng `run_trial` có thể
thu được dữ liệu Work khác nhau.

```sh
.venv/bin/python -m pytest -q tests/test_orchid.py
.venv/bin/python - <<'PY'
import json
from collections import Counter
from pathlib import Path
from evaluations.skills.ablation.orchid_scorecard import Row, summarize

root = Path("evaluations/skills/ablation")
rows = [json.loads(line) for line in (root / "orchid-p2-wording.jsonl").read_text().splitlines()]
pairs = [json.loads(line) for line in (root / "orchid-p2-paired.jsonl").read_text().splitlines()]
expected = {(p["work_sha256"], p["p2"]["arm"], p["p2"]["locale"]) for p in pairs}
assert len(rows) == 24
for n in (1, 2):
    group = [r for r in rows if r["round"] == n]
    for mode in ("fixed", "narrative"):
        batch = [Row.model_validate(r[mode]["row"]) for r in group]
        assert {(r["work_sha256"], b.arm, b.locale) for r, b in zip(group, batch)} == expected
        print(n, mode, summarize(batch))
print(Counter(r["replay"]["wording_fallback"] for r in rows))
assert all(r["replay"]["citations_ok"] for r in rows)
PY
```
