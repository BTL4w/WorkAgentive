# Orchid P2 · Kiểm tra từng liên kết phụ thuộc ngày 15/12/2026

Trên cùng 12 kết quả Work, số câu có đủ bảy trích dẫn đúng tăng từ 9 lên 12.
Một vòng mới chạy cả Work và tổng hợp đạt 12/12. Kết quả chỉ áp dụng cho
bài thử Orchid với một đồ thị giả lập, sáu biến thể A–F và hai ngôn ngữ.

[Hai vòng so sánh cách viết câu dẫn](orchid-p2-wording.md) sau đó ghi nhận
hai câu P2 đủ trích dẫn nhưng thiếu một gói chưa hoàn thành trong tóm tắt.
[P3](orchid-p3.md) giữ cách dựng câu mặc định khi so sánh Work có và
không có Skill.

## Lỗi tái hiện

Ở vòng cuối [P1](orchid-p1.md), Work thu đủ bằng chứng 12/12 lần nhưng
chỉ 7/12 câu có trích dẫn đạt. Dữ liệu lưu chỉ có điểm và mã băm câu trả
lời nên chưa thể xác định từng lỗi trong năm lượt đó.

Chạy lại P1 ở `d9d075f` thu đủ bằng chứng cả 12 lượt. Model tự nối UUID
với tên công việc và viết lại hai đầu của mỗi liên kết. Ba câu trượt
tiêu chí trích dẫn.

- A tiếng Anh bỏ sáu nguồn và ghi sai cặp công việc của nguồn còn lại.
- C tiếng Anh đảo chiều một liên kết và ghi sai một cặp khác.
- C tiếng Việt lặp một nguồn và ghi sai hai cặp.

Các lỗi này phát sinh sau khi đã đọc đủ dữ liệu. Mẫu nhỏ và có biến động
giữa các vòng, chưa đủ để xếp hạng Skill hay quy lỗi cho ngôn ngữ.

## Phạm vi sửa

[Orchestrator v16](../../../src/work_management_ai/agents/orchestrator/work_projection.py)
đã ghép hai đầu liên kết theo UUID, tổ chức và dự án. Khi `RISK_CONTEXT`
dùng cùng UUID với `TASK`, bộ đếm cũ coi tên task là mơ hồ và bỏ tên
khỏi dữ liệu đưa cho model. P2 chỉ đếm bản ghi `TASK` khi phát hiện
xung đột. Hai phiên bản task vẫn bị loại khỏi phép ghép. Lỗi này được tái
hiện bằng test riêng. Orchid không có đánh giá rủi ro để tái hiện lỗi đó.

[Bước tổng hợp của Orchid](orchid_answer.py) dùng lại phép ghép trên.
Model chọn mốc đích, các task chưa hoàn thành (`T`) và nguồn phụ thuộc
(`S`) trong chính kết quả Work. Mã kiểm tra bản ghi khớp dữ liệu tool đã
trả, phạm vi, trạng thái và đường đi có hướng đến mốc. Nguồn lặp, không
hợp lệ, chu trình hoặc liên kết rời rạc làm lượt tổng hợp thất bại.
Mã hiển thị tên, chiều liên kết và giới hạn từ dữ liệu đã kiểm tra theo
ngôn ngữ yêu cầu. Nguồn bị bỏ sót không được tự thêm.

[Bộ chấm](orchid_trial.py) giữ nguyên điều kiện về truy vấn, tám task và
bảy bộ gồm nhãn nguồn, tiêu đề trước và tiêu đề sau. Bước tổng hợp không
đọc đồ thị đáp án. Lượt thiếu câu trả lời vẫn nằm trong mẫu. Đánh giá
nội dung dựa trên bản hiển thị và gắn với SHA-256 của từng câu. Việc dựng
câu bằng mã thay đổi cách đo ngôn ngữ và nội dung. Kết quả này không đo
khả năng viết tự do của model. Chưa đưa cách dựng câu này vào ứng dụng
hoặc chạy toàn tuyến qua Orchestrator và giao diện.

## Kết quả

Cấu hình như P1 với `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter,
`sail-research/fp4`, thứ tự xáo trộn theo seed 75219. Work 1.4 có tối đa
508.000 token vào, 4.000 ra, 5 lần gọi model, 8 lần gọi tool trong 60 giây.
Tổng hợp riêng một lần, tối đa 1.600 token đầu ra và 60 giây.

| Vòng | Trích dẫn VI | Trích dẫn EN | Token ra bước tổng hợp | Yêu cầu tính phí trong vòng | Phí (USD) |
|---|---:|---:|---:|---:|---:|
| P1 chạy lại cả Work và tổng hợp | 5/6 | 4/6 | 6.175 | 62 | 0,0098478775 |
| P2 chỉ tổng hợp trên cùng dữ liệu | 6/6 | 6/6 | 2.467 | 12 | 0,0010203405 |
| P2 chạy mới cả Work và tổng hợp | 6/6 | 6/6 | 2.301 | 60 | 0,0074335835 |

Trong [so sánh cùng dữ liệu](orchid-p2-paired.jsonl), số token đầu ra
của riêng bước tổng hợp giảm khoảng 60%. Phí P1 gồm cả Work, phí P2 ở
vòng này chỉ gồm tổng hợp. `work_sha256` định danh bộ dữ liệu đã dùng
lại. Tệp lưu chẩn đoán P1 và kết quả P2, không lưu nội dung thô để phát
lại. Cả 12 câu P2 đạt kiểm tra nội dung.

Các thử nghiệm trung gian trên 12 đầu vào này lần lượt đạt 7/12 khi
chọn nguồn cùng dữ liệu gốc, 10/12 khi tách danh sách liên kết, 9/12 khi
bỏ mã task ngắn và 11/12 khi tách mã task khỏi nhãn nguồn. Biến thể cuối
vẫn để model viết tóm tắt tự do. Chạy lại cả Work với biến thể đó đạt
11/12 về trích dẫn và vẫn có tóm tắt đảo chiều liên kết. Vì vậy P2 dùng
cùng một lựa chọn có cấu trúc để dựng cả tóm tắt và trích dẫn.

Trong [vòng xác nhận mới](orchid-p2.jsonl), cả 12 lượt trả
`WORK_VERIFIED_EVIDENCE_ONLY` và đạt cả bằng chứng, trích dẫn, ngôn ngữ
và nội dung. Ở A tiếng Việt, lần gọi model thứ tư của Work chạm giới hạn
đầu ra (`length`, `malformed_tool_call`). Tool lỗi không được thực thi.
Các bản ghi đã xác minh trước đó đủ để tổng hợp. Tổng phí P2 gồm vòng
đối chứng P1, các thử nghiệm trung gian, một yêu cầu bị gián đoạn khi
ghi kết quả và hai vòng cuối là 0,0357520355 USD cho 246 yêu cầu.

## Kiểm tra từ thư mục ai

```sh
uv run --locked --group dev python -m pytest -q tests/test_orchid.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
uv run --locked --group dev python -m pytest -q -m 'not live_provider'
```

Dùng `run_trial` theo hướng dẫn [P0](orchid-p0.md) để chạy mới. Tính lại
điểm đã lưu mà không gọi nhà cung cấp bằng lệnh sau.

```sh
uv run --locked --group dev python - <<'PY'
import json
from pathlib import Path
from evaluations.skills.ablation.orchid_scorecard import Row, summarize

p = Path("evaluations/skills/ablation")
pairs = [json.loads(line) for line in (p / "orchid-p2-paired.jsonl").read_text().splitlines()]
print("P1", sum(r["p1_citations_ok"] for r in pairs))
print("P2 paired", summarize([Row.model_validate(r["p2"]) for r in pairs]))
rows = (p / "orchid-p2.jsonl").read_text().splitlines()
print("P2 fresh", summarize([Row.model_validate_json(line) for line in rows]))
PY
```
