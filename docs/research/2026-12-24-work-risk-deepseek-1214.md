# Work → Risk trên DeepSeek 1214 · Điều tra ngày 24/12/2026

**Quyết định đề xuất** — Thử sửa phản hồi lỗi và cách trình bày nguồn trước. Chỉ đổi giao diện gọi tool nếu đo được model vẫn nhầm hai loại ID. Giữ quyền chọn chuyên gia, mục tiêu và thời điểm dừng ở Orchestrator. Giữ quyền xác định nguồn, phạm vi, phiên bản và quyền truy cập ở runtime.

## Dữ liệu và chẩn đoán

[Benchmark 1214](../../ai/evaluations/skills/work-t64-live-1214-d9bcc5f.md) có 11/12 lượt trả lời, trung vị 83,5 giây. Không có yêu cầu Risk trong nhật ký thực thi của 12 lượt. Đây không phải 12 ca bắt buộc gọi Risk. Ca riêng có yêu cầu rõ ràng nhưng không chạy được Risk. [Benchmark 1017](../../ai/evaluations/skills/work-t64-live-d9bcc5f.md) khác nhà cung cấp và có ba lượt bị chặn. Chưa thể quy lỗi cho trọng số model.

| Run | Điều đã xác nhận | Nơi có thể can thiệp |
|---|---|---|
| 6876e105 | Gửi tập Work kèm 2 rồi 4 ID. Lỗi lặp lại sau một lần sửa. | Hợp đồng và phản hồi trước dispatch |
| 26283155 | Model dùng ID RISK_CONTEXT làm cả ID tập lẫn ID hàng. Runtime từ chối đúng. | Cách hiển thị lựa chọn và kiểm tra hình dạng trước dispatch |
| 3d7dc1f5 | Lời kết luận mâu thuẫn với bảng 3/3 đường đi qua nghiệm thu. | Phép chiếu dữ liệu đồ thị và kiểm thử câu trả lời |
| 677852eb, 084d5927 | Có câu trả lời sau lỗi thiếu lệnh kết thúc, chỉ có 3 và 2 task có bằng chứng Risk trên 10 task. | Giao thức kết thúc và giới hạn kết luận |

### Tái hiện tại chỗ

Chạy trong `backend` bằng môi trường đã khóa. Không gọi model hay DB.

```bash
uv run --locked python - <<'PY'
import json
from uuid import uuid4
from pydantic import ValidationError
from work_management_ai.tools.delegation.contracts import DelegateAgentInputV2 as D
from work_management_ai.model_gateway.errors import output_schema_issues

ref = str(uuid4())
for agent, ids in [('work_intelligence', [ref, str(uuid4())]), ('risk', [ref]), ('risk', [])]:
    data = dict(agent_id=agent, objective='test', expected_result='test',
                context_ref_ids=ids, evidence_set_ref=ref)
    try:
        D.model_validate_json(json.dumps(data), strict=True)
        print(agent, len(ids), 'accepted')
    except ValidationError as exc:
        print(agent, len(ids), output_schema_issues(exc, D))
PY
```

Kết quả quan sát với [hợp đồng V2](../../ai/src/work_management_ai/tools/delegation/contracts.py#L484) và [bộ chuyển lỗi](../../ai/src/work_management_ai/model_gateway/tool_contracts.py#L249) lần lượt là `('$', 'value_error')`, `accepted`, `('$', 'value_error')`. Hai vi phạm ngược nhau tạo cùng phản hồi. Trường hợp giữa chỉ qua schema, vẫn phải qua [runtime](../../ai/src/work_management_ai/runtime/delegation.py#L1481). Đây là tái hiện ở lớp hợp đồng, không phải bản ghi nguyên văn yêu cầu gửi model.

## Bài học từ mã nguồn mở

- **DeepSeek Harness (DSH)** tách [tool giao việc và dịch vụ quản lý agent con](https://github.com/deepseek-ai/deepseek-harness/blob/e018ed8b99eca2bef24dcd5299146e4e9ab002c4/packages/subagent/README.md). [defineTool](https://github.com/deepseek-ai/deepseek-harness/blob/e018ed8b99eca2bef24dcd5299146e4e9ab002c4/packages/core/tools/src/schema.ts#L584-L608) kiểm tra schema trước khi gọi handler. [Pipeline](https://github.com/deepseek-ai/deepseek-harness/blob/e018ed8b99eca2bef24dcd5299146e4e9ab002c4/packages/core/tools/src/pipeline.ts#L820-L828) biểu diễn lỗi bằng kết quả có cấu trúc. [Tài liệu tool](https://github.com/deepseek-ai/deepseek-harness/blob/e018ed8b99eca2bef24dcd5299146e4e9ab002c4/packages/core/tools/README.md) mô tả cách giới hạn tool theo agent và chỉ hiện hướng dẫn khi tool khả dụng. WorkAgentive đã có [vòng sửa](../../ai/src/work_management_ai/agents/orchestrator/runner.py#L1359). Điểm cần thử là mức cụ thể của lỗi, tránh trả nguyên văn dữ liệu đầu vào.
- **OpenClaw** dùng [tham chiếu trong snapshot trình duyệt](https://docs.openclaw.ai/tools/browser-control) như `e12` và yêu cầu lấy snapshot mới khi tham chiếu cũ. Đây là phép tương tự cho cách chọn nguồn, không phải cơ chế Work → Risk của OpenClaw.
- **Giao thức DeepSeek** — OpenClaw có [bộ kiểm tra tool được phép](https://github.com/openclaw/openclaw/blob/0aef6017b424a538b420c34632acb9c05e5b0d1c/packages/tool-call-repair/src/promote.ts#L73-L119) và [test DSML thiếu tín hiệu kết thúc, lồng nhau và bị cắt](https://github.com/openclaw/openclaw/blob/0aef6017b424a538b420c34632acb9c05e5b0d1c/packages/ai/src/transports/openai-completions-dsml.recovery.test.ts). [Gateway hiện tại](../../ai/src/work_management_ai/model_gateway/chat_completions_tools.py#L643) từ chối markup hiển thị. Giữ hành vi này. Chưa có bằng chứng hai lần thiếu final là DSML hợp lệ. Không biến văn bản tự do thành hành động.
- **Dừng khi lặp** — [OpenClaw](https://github.com/openclaw/openclaw/blob/0aef6017b424a538b420c34632acb9c05e5b0d1c/docs/tools/loop-detection.md) cảnh báo trước khi chặn lệnh lặp. Với WorkAgentive, đổi từ 2 sang 4 ID vẫn sai cùng quy tắc. Đo tiến triển bằng mã vi phạm, nguồn và bằng chứng mới, giữ giới hạn hiện tại.

## Thử nghiệm theo thứ tự

1. **A — Phản hồi có thể sửa.** Giữ schema V2 và bộ lọc quyền. Định nghĩa lỗi có kiểu cho các ràng buộc chéo trong contract, ánh xạ theo danh sách mã cố định sang `issues` đã khử dữ liệu nhạy cảm. Với Work kèm tập, trả trường `context_ref_ids` và quy tắc `empty_when_reusing_work_set`. Với Risk kèm tập, yêu cầu đúng một TASK hoặc RISK_CONTEXT. Nếu cùng ID ở cả hai vị trí, chỉ ra `evidence_set_ref` phải lấy từ tiêu đề tập. Không suy đoán ID thay thế, không tiết lộ nguồn chưa cấp quyền. Chỉ sửa lỗi hình dạng trước thực thi trong lượt sửa hiện có. Không tự thử lại khi quyền bị thu hồi, dữ liệu hết hạn hoặc có tác động chưa rõ.
2. **B — Tách cách chọn nguồn khỏi hợp đồng thực thi.** Trước hết nhóm tiêu đề tập và các lựa chọn hợp lệ cạnh nhau trong [WorkEvidenceProjection](../../ai/src/work_management_ai/agents/orchestrator/work_projection.py#L338). Nếu A vẫn nhầm, thử phiên bản giao diện model mới. Model chọn một nguồn có kiểu, ví dụ `work_set` cho cả tập hoặc `risk_target` cho một task của một tập. Giữ đường truyền tham chiếu trực tiếp khi không dùng tập. Runtime ánh xạ lựa chọn cụ thể về cặp UUID V2. Mỗi lựa chọn phải gắn với đúng run, lần gọi và hàng đã công bố. Không gán lại số thứ tự sau nén lịch sử. Nếu không khôi phục được ánh xạ duy nhất thì từ chối. Giữ [RunEvidenceStore và risk_target](../../ai/src/work_management_ai/runtime/evidence_sets.py#L102) làm nguồn xác minh, kiểm tra lại phạm vi, quyền, phiên bản và fingerprint trước thực thi. Không ghi đè hợp đồng cũ hay thay đổi replay của run cũ.
3. **Đồ thị.** [Hàm _project_paths](../../ai/src/work_management_ai/agents/orchestrator/work_projection.py#L65) đã đếm đường trên DAG đầy đủ. [Khi nén](../../ai/src/work_management_ai/agents/orchestrator/work_projection.py#L281), chi tiết có thể bị loại. Chưa biết run lỗi còn chi tiết nào. Kiểm tra cả hai chế độ. Thử ưu tiên giữ danh sách tổ tiên nằm trên mọi đường cho cả đích có một tiền nhiệm sau điểm hợp nhánh. Với fixture Sao Mai, callback nằm trên 2/3 đường tới nghiệm thu và nghiệm thu nằm trên 3/3 đường tới triển khai. Không suy ra một điều kiện tiên quyết có thể bỏ qua trong thực tế chỉ từ số đường. Không khẳng định toàn bộ khi đồ thị thiếu trang, có chu trình hoặc vượt giới hạn.
4. **Final và phục hồi.** Tách số lần thiếu final, markup và lỗi đối số. Khi còn ngân sách sửa, hiển thị rõ lựa chọn kết thúc hợp lệ của specialist. Khi hết ngân sách, chỉ trả phạm vi đã xác minh. Kiểm tra riêng việc đóng usage khi worker mất lease giữa lần gọi model. Không phát lại yêu cầu có chi phí chưa rõ để làm sạch sổ ghi nhận.

## Cách quyết định triển khai

- Dùng scripted gateway để tái hiện hai lỗi đối số và một lần sửa hợp lệ. Xác nhận đề xuất sai không chạy child, đề xuất đúng chỉ chạy một child. Kiểm thử hai tập cùng task khác phiên bản, khác tenant, nguồn hết hạn, quyền bị thu hồi, replay sau nén, ID giả trong nội dung và thiếu final. Không được chọn nhầm nguồn hoặc thực thi hai lần.
- So sánh bản hiện tại và A trên cùng snapshot, model, endpoint, ZDR và ngân sách. Đề xuất 5 lần mỗi ca 3, 5, 7, 8 và ca bàn giao bắt buộc, xen kẽ hai cấu hình. Chỉ thử B nếu lỗi sao chép nguồn còn tái hiện. Báo số lần và mẫu số, chi phí, token, độ trễ, lỗi sau sửa và lượt gián đoạn. Tăng mẫu nếu kết quả sát nhau.
- Chấm ca bắt buộc bằng child Risk thực chạy, đúng task, phiên bản, fingerprint khi có và kết quả nêu giới hạn STALE. Các ca tư vấn tự do chấm độ đúng, độ phủ và mức cần thiết của bàn giao. Không thưởng cho số lần gọi Risk. Đối chiếu kết luận và bảng bằng người đánh giá theo dữ liệu chuẩn. Không dùng từ khóa để phân loại ý định hoặc chấm nghĩa câu trả lời.
