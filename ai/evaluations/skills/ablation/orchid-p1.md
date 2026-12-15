# Orchid P1 · Chẩn đoán lỗi đầu ra ngày 15/12/2026

Bốn ca tiếng Việt A, B, C, F từng dừng trước lần đọc đầu tiên ở
[P0](orchid-p0.md) đều chạy thành công khi thử lại trên commit `fd278e1`
trước khi sửa. P0 chỉ lưu mã dừng và phí 0 USD cho cả hai yêu cầu ở mỗi ca.
Không có thông tin về token và trạng thái kết thúc để xác định nguyên nhân
lịch sử. Không thể suy ra có lỗi dịch vụ từ mức phí 0 USD.

## Lỗi tái hiện được qua SDK

Trong [gateway](../../../src/work_management_ai/model_gateway/chat_completions_tools.py),
HTTP 200 kèm `finish_reason=error` và phản hồi dừng rỗng đều từng đi vào
nhánh sai schema. [Test qua SDK](../../../tests/test_openai_tool_gateway.py)
tái hiện hai trường hợp này bằng HTTP giả lập. Xem thêm
[tài liệu xử lý lỗi OpenRouter](https://openrouter.ai/docs/api/reference/errors-and-debugging).

- Khi nhà cung cấp trả `error`, gateway báo lỗi dịch vụ. Specialist dừng
  với `MODEL_UNAVAILABLE` nếu không có bằng chứng đủ dùng.
- Trong chế độ OpenRouter dùng `_submit_final`, chỉ thử lại phản hồi
  `stop` không có nội dung, lệnh gọi, lỗi tham số hay từ chối và có số
  token đầu ra bằng 0 được xác nhận trên phản hồi gốc. SDK có thể tự điền
  số 0 khi thiếu dữ liệu. Giá trị mặc định đó không đủ để thử lại.
- [Vòng lặp](../../../src/work_management_ai/runtime/specialist_tool_loop.py)
  đợi 0,5 giây, giữ lịch sử quan sát và thử lại cùng bước tối đa một lần,
  trong ngân sách và thời hạn ban đầu. Mỗi lần gọi được tính riêng.
  Hai phản hồi rỗng liên tiếp dẫn đến `MODEL_UNAVAILABLE`. Lượt sửa lỗi
  schema vẫn dành cho quyết định bị từ chối.
- Log `failure_reason` phân biệt `empty_completion`, `provider_error`,
  `invalid_json`, `final_schema`, `malformed_tool_call`, `tool_arguments`,
  `final_arguments` và các lỗi giao thức khác. Log không chứa prompt,
  câu trả lời, tham số, chuỗi lỗi gốc hay khóa API.

## Chạy live

Cùng câu hỏi, dữ liệu, thứ tự A–F xáo trộn theo seed 75219 và sáu biến thể
như P0. Work 1.4 giữ 508.000 token vào, 4.000 ra, tối đa 5 lần gọi model,
8 lượt gọi tool và 60 giây. Bước tổng hợp riêng tối đa 1.600 token đầu ra,
60 giây. Model `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter với
`sail-research/fp4`. Đơn giá endpoint đã đổi so với P0.

Trong vòng đầu sau khi sửa gateway, D tiếng Việt và C tiếng Anh trả
`_submit_final` với trường thừa và thiếu `predecessor`, `successor` trong
`links`. Cả hai phát sinh ở bước tổng hợp độc lập sau khi Work đã hoàn tất.
Vòng kế tiếp bổ sung mô tả cách điền ba trường của mỗi trích dẫn trực tiếp
trên schema `Answer.links`. Giữ nguyên điều kiện kiểm tra và số lần gọi.

| Vòng | Lượt | Đủ bằng chứng | Có câu trả lời | Trích dẫn đạt | Phí theo usage (USD) |
|---|---:|---:|---:|---:|---:|
| Chạy lại trên mã cũ (replay) | 4 | 4 | 4 | 1 | 0,0054486925 |
| Sửa gateway (gateway) | 12 | 12 | 10 | 7 | 0,0118377820 |
| Làm rõ schema (gateway_and_schema) | 12 | 12 | 12 | 7 | 0,0120143395 |

Ở vòng cuối, tiếng Việt đạt 3/6 và tiếng Anh đạt 4/6 về trích dẫn.
Nhóm C tiếng Việt có lỗi `final_arguments` trong yêu cầu thứ năm của Work
(`value_error` ở cấp đối tượng). Work chỉ trả các bản ghi đã xác minh
qua `WORK_VERIFIED_EVIDENCE_ONLY`. Bước tổng hợp kế tiếp sinh được câu
trả lời nhưng trích dẫn không đạt. Lỗi này xảy ra sau các lượt đọc.

Không tái hiện lỗi trước lần đọc đầu trong 28 lượt. Các phản hồi rỗng được
kiểm chứng bằng test xác định qua SDK. Mỗi nhóm chỉ chạy một lần cho mỗi
ngôn ngữ mỗi vòng, dữ liệu đầu vào bước tổng hợp có thể khác giữa hai vòng.
Chưa thể quy thay đổi số câu trả lời thành công cho riêng mô tả schema.

[Dữ liệu mỗi lượt](orchid-p1.jsonl) dùng `work_requests` để tách yêu cầu
Work khỏi lần tổng hợp cuối. Các mảng token, phí và trạng thái kết thúc
xếp theo thứ tự gọi. Trường `failures` lưu giai đoạn, loại lỗi và lý do
an toàn. Không lưu nội dung model. Điểm dẫn chứng yêu cầu đúng nhãn nguồn,
tiêu đề và hướng của đủ bảy cạnh. P1 không chấm ngữ nghĩa thủ công, nên
không thể so trực tiếp với điểm đạt toàn bộ ở P0.

Chạy kiểm thử từ thư mục `ai` bằng các lệnh sau.

```sh
uv run --locked --group dev python -m pytest -q tests/test_openai_tool_gateway.py tests/runtime/test_specialist_tool_loop.py tests/runtime/test_tool_loop_budget.py tests/test_orchid.py
uv run --locked --group dev python -m pytest -q -m 'not live_provider'
```

Dùng [run_trial](orchid_trial.py) như hướng dẫn P0 để lặp lại vòng cuối.
Để tính lại các chỉ số đã lưu từ thư mục `ai`, chạy lệnh sau.

```sh
python3 - <<'PY'
import json
from decimal import Decimal
from pathlib import Path

path = Path("evaluations/skills/ablation/orchid-p1.jsonl")
rows = [json.loads(line) for line in path.read_text().splitlines()]
for phase in ("replay", "gateway", "gateway_and_schema"):
    group = [row for row in rows if row["phase"] == phase]
    trials = [r["trial"] for r in group]
    print(phase, len(trials),
          sum(t["evidence_ok"] and t["scope_ok"] for t in trials),
          sum(t["answer_digest"] is not None for t in trials),
          sum(t["citations_ok"] for t in trials),
          sum(Decimal(c) for r in group for c in r["request_usd"]))
PY
```
