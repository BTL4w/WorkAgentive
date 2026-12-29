# Agentive nên chạy song song phần nào?

Khảo sát ngày 29/12/2026 trên WorkAgentive `5aa0117`. Đối chiếu mã nguồn DeepSeek Harness `feb0b02`, OpenClaw `fb32c21` và tài liệu LangGraph. Phạm vi là điều phối Work và Risk, lưu trạng thái, phân quyền và phục hồi. Số liệu chỉ đến từ worker Agentive. Chưa chạy hai dự án tham khảo trên cùng tải.

**Giữ mặc định tuần tự. Thử gộp hai yêu cầu bàn giao trong một quyết định nhưng thực thi lần lượt.** Đây là đối chứng còn thiếu để biết có đáng trả chi phí tranh chấp khi chạy hai nhánh đồng thời hay không. Ưu tiên Work + Risk để tìm chi phí và Risk + Risk để kiểm tra lợi ích. Chưa cần thêm framework, chuyển kho dữ liệu hay mở nhánh thứ ba.

**Cập nhật sau khảo sát.** [Kế hoạch triển khai](../../ai/evaluations/skills/parallel-agent-delegation-implementation-plan.md) và [đối chứng 720 lượt](../../ai/evaluations/skills/parallel-agent-t23.md) ghi nhận phần đã làm. Chế độ B đã được thử trong bộ đo. Các nhận xét bên dưới mô tả phiên bản gốc tại thời điểm khảo sát.

## Agentive đã áp dụng những gì?

**Agentive đã tách vai trò điều phối và thực thi.** [Orchestrator](../../ai/src/work_management_ai/agents/orchestrator/runner.py#L1774) nhận đề xuất của model, yêu cầu kiểm tra trước và [chuyển cặp sang pipeline](../../ai/src/work_management_ai/agents/orchestrator/runner.py#L1860). [Runtime](../../ai/src/work_management_ai/runtime/tool_pipeline.py#L432) xác minh lại cặp, giữ ngân sách rồi tạo hai tác vụ trong TaskGroup. Với cặp mới, quyền được đề xuất cả hai cùng lúc và cách chạy đồng thời vẫn gắn với nhau. Chưa có chế độ chấp nhận cùng cặp rồi chạy lần lượt. Chế độ B bên dưới chỉ là đối chứng đề xuất cho đường bàn giao này.

| Ý tưởng tham khảo | Tình trạng trong Agentive | Áp dụng vào kế hoạch |
|---|---|---|
| DeepSeek · Thứ tự và biên nhận | Đã có. [Test đảo thứ tự](../../backend/tests/test_parallel_t3_worker.py#L212) kiểm tra nhật ký B → A, model nhận A → B, từng nhánh có ngân sách riêng. | Giữ nguyên khi thử B và C. |
| DeepSeek · Gom ghi | [Đặt trước cho cả nhóm](../../ai/src/work_management_ai/runtime/tool_pipeline.py#L546) đã có. Đây là thao tác nghiệp vụ nguyên tử, khác với việc giữ sự kiện trong RAM để ghi sau. | T17 đo số giao dịch và thời gian chờ theo loại sự kiện. T22 chỉ gom thao tác tương thích nếu có bằng chứng. |
| OpenClaw · Giới hạn tải | [Worker lấy job theo tổ chức](../../backend/app/modules/assistant/adapters/repository.py#L1329) với SKIP LOCKED. [Cấu hình theo tổ chức](../../backend/app/modules/assistant/adapters/tool_loop_runtime.py#L1100) chọn loại cặp được phép. Cả hai cơ chế này đều không đặt trần tổng số nhóm đang chạy trên nhiều worker. | T17 so một với sáu tiến trình. Chỉ thử trần dùng chung khi có bằng chứng nghẽn do tải nhiều run. |
| OpenClaw · Giao kết quả khi cha bận | Nhánh ngắn có biên nhận riêng, cha vẫn đợi nhóm. Chưa có nhu cầu giao bất đồng bộ cho Work/Risk trong T16. | Không thêm hàng đợi thông báo vào đường này. |
| LangGraph · Phục hồi | [Pipeline](../../ai/src/work_management_ai/runtime/tool_pipeline.py#L1002) có đường phát lại kết quả. [Test phục hồi](../../backend/tests/test_parallel_t2_integration.py#L449) kiểm tra lại quyền sau khi đã quyết toán một nhánh. | T27 kiểm tra cả B và C khi gián đoạn sau nhánh đầu. Không thực thi lại nhánh đã hoàn tất hoặc dùng lại nguồn bị thu hồi. |

Các cơ chế đã có trong bảng thuộc phiên bản được khảo sát. Báo cáo chưa triển khai B, bộ đệm ghi hay hạn mức nhóm mới.

## 1. Dữ liệu thay đổi cách đặt vấn đề

Tính lại từ [480 biên nhận T16](../../ai/evaluations/skills/parallel-agent-t16.jsonl) của [thử nghiệm bàn giao](../../ai/evaluations/skills/parallel-agent-t16.md). Mỗi kịch bản có 20 cặp tại mỗi độ trễ model mô phỏng 0, 500 và 1.500 ms. So sánh trong từng cặp cùng kịch bản, mức trễ và số thứ tự. Cột đếm gộp ba mức, cột thời gian giữ riêng từng mức.

| Kịch bản | Ít lệnh SQL hơn khi bật | Thời gian SQL tăng khi bật | Giảm trung vị worker ở 0 / 500 / 1.500 ms |
|---|---:|---:|---:|
| Work + Work | 60/60 | 57/60 | 7,9% / 8,5% / 11,4% |
| Risk + Risk | 60/60 | 54/60 | 2,0% / 10,6% / 18,3% |
| Work + Risk | 60/60 | 51/60 | 0,2% / 10,8% / 10,5% |
| Có phụ thuộc, luôn tuần tự | 0/60 | 27/60 | −1,3% / 0,9% / −3,2% |

**162/180 cặp độc lập vừa giảm số lệnh vừa tăng thời gian tính cho SQL.** Ở Work + Risk, 0 ms, trung bình 4.333 → 4.195 lệnh, 4.092 → 5.027 ms. Trong khoảng tăng 936 ms, khoảng 471 ms thuộc SQL xác minh và 465 ms thuộc SQL khác. Nếu chỉ tối ưu quyền, ta bỏ qua gần nửa chênh lệch quan sát được. p95 worker tăng từ 10.541 lên 10.970 ms.

[Bộ đo](../../backend/tests/parallel_profile.py) tính hợp khoảng thời gian cursor, ưu tiên model khi trùng, rồi SQL xác minh và SQL khác. Chỉ số có thể chứa thời gian chờ khóa, driver và vòng lặp sự kiện. Tại 0 ms, riêng Work + Risk tăng thời gian SQL ở 19/20 cặp. [T6](../../ai/evaluations/skills/parallel-agent-t6.md) ghi nhận chờ khóa job ở cả 10 lượt song song, nhưng đó là phiên bản và mẫu khác. Chưa thể quy chênh lệch T16 cho khóa, index hay CPU PostgreSQL.

**Hai thay đổi cùng xảy ra khi bật cờ.** Cả ba cặp độc lập bớt một lần gọi Orchestrator. Trong kịch bản đếm việc, Work đọc trực tiếp. Chỉ Risk + Risk có hai lần gọi model bên trong hai nhánh thực sự chồng nhau, trung bình 1.423 ms tại mức trễ 1.500 ms. Kết quả này phụ thuộc loại thao tác, không đại diện cho mọi yêu cầu Work.

## 2. Ba thiết kế đáng học

| Quyết định | Cơ chế đã kiểm tra | Áp dụng cho Agentive |
|---|---|---|
| Tách phê duyệt, thực thi và trả kết quả | [DeepSeek Harness, batch.ts](https://github.com/deepseek-ai/deepseek-harness/blob/feb0b027014cd3d3c504d49cf7a127e13a7af076/packages/core/tools/src/batch.ts) chọn chế độ theo tool, giới hạn số lời gọi đang chạy, giữ thứ tự chính sách và kết quả. Khi hủy, đợi xử lý các lời gọi đã bắt đầu. [Pipeline](https://github.com/deepseek-ai/deepseek-harness/blob/feb0b027014cd3d3c504d49cf7a127e13a7af076/docs/tool-execution-pipeline.md) tách hook biến đổi khỏi guard có quyền từ chối. | Giữ kiểm tra cặp tại runtime. Thử thay mức đồng thời sau khi đã cấp ngân sách nhóm. Ghi biên nhận ngay khi từng nhánh xong, sắp kết quả theo thứ tự yêu cầu khi đưa về model. Tránh bắt nhánh nhanh chờ nhánh chậm mới được lưu. |
| Tách lịch sử model và ghi dữ liệu | [Kiến trúc DeepSeek](https://github.com/deepseek-ai/deepseek-harness/blob/feb0b027014cd3d3c504d49cf7a127e13a7af076/docs/architecture.md) dựng lịch sử từ sự kiện phiên. [LiveWriteBuffer của backend SQLite](https://github.com/deepseek-ai/deepseek-harness/blob/feb0b027014cd3d3c504d49cf7a127e13a7af076/packages/session/session-persistence-sqlite/src/buffer.ts) gom theo số lượng hoặc thời hạn, nhiều bên cùng chờ một lần ghi, tạm dừng khi lỗi. | Đo các lần ghi nhỏ. Chỉ cân nhắc gom tiến độ UI có thể mất hoặc các thao tác cùng một giao dịch đã có. Không hoãn ghi giữ chỗ, quyền thực thi, kết quả, audit hay checkpoint cần cho phục hồi. |
| Quản lý vòng đời nhánh | [DeepSeek subagent](https://github.com/deepseek-ai/deepseek-harness/blob/feb0b027014cd3d3c504d49cf7a127e13a7af076/docs/subsystems/subagent.md) dành định danh và sức chứa trước khi chạy. Mỗi phiên con cục bộ có tối đa một lần kích hoạt đang hoạt động. | Tận dụng ID của invocation, allocation và child run. Không cần sao chép lịch sử cha sang chuyên gia chỉ đọc. Giữ tập bằng chứng đã cấp quyền cho từng nhánh. |
| Kiểm soát tải trước khi chạy | [OpenClaw queue](https://github.com/openclaw/openclaw/blob/fb32c2196aff84cf82fce1dc8d365f30fbeadc97/docs/concepts/queue.md) chạy một lượt mỗi phiên và giới hạn số phiên đồng thời. [Mã điều phối](https://github.com/openclaw/openclaw/blob/fb32c2196aff84cf82fce1dc8d365f30fbeadc97/src/process/command-queue.ts) kiểm tra giới hạn làn và nhóm. [Bộ chọn nhóm](https://github.com/openclaw/openclaw/blob/fb32c2196aff84cf82fce1dc8d365f30fbeadc97/src/process/command-queue.capacity-groups.ts) chọn từng đầu hàng đủ điều kiện. | Phân biệt cạnh tranh trong một run với tải của nhiều run. Nếu chỉ chậm khi nhiều worker, đo thời gian xếp hàng và giới hạn số nhóm hoạt động theo tổ chức trên toàn cụm. Hàng đợi trong một tiến trình không điều phối được các worker khác. |
| Khi cha bận hoặc khởi động lại | [OpenClaw announce](https://github.com/openclaw/openclaw/blob/fb32c2196aff84cf82fce1dc8d365f30fbeadc97/docs/tools/subagents/announce.md) cho kết quả chờ cha và hỗ trợ giao sau khi Gateway khởi động lại. [Kho biên nhận](https://github.com/openclaw/openclaw/blob/fb32c2196aff84cf82fce1dc8d365f30fbeadc97/src/agents/subagents/completion/subagent-completion-admission.store.ts) theo dõi trạng thái tiếp nhận. | Với nhánh ngắn, giữ cơ chế chờ nhóm hiện có. Với job dài, kiểm tra mất xác nhận sau commit, giao trùng và cha bị thu hồi quyền. Không tự chuyển bằng chứng sang phiên khác. |
| Phục hồi từng nhánh | [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence) lưu kết quả từng task đã thành công trong cùng bước để có thể tiếp tục khi task khác lỗi. | Dùng làm tiêu chí kiểm thử cho nhật ký hiện tại. LangGraph đã là [phụ thuộc của AI](../../ai/pyproject.toml). Không thêm một nguồn trạng thái thứ hai cho cùng biên nhận. |

**Giới hạn khi so sánh.** [OpenClaw xác định một miền tin cậy cho mỗi Gateway](https://github.com/openclaw/openclaw/blob/fb32c2196aff84cf82fce1dc8d365f30fbeadc97/docs/gateway/security/trust-model.md). Agentive phải kiểm tra tổ chức, thành viên, phiên bản nguồn, quyền hiện tại và chủ sở hữu job khi tiếp tục. Không dùng hàng đợi, cache hay tên phiên để thay các kiểm tra đó.

## 3. Đường thực thi cần đo trong Agentive

1. [Tool pipeline](../../ai/src/work_management_ai/runtime/tool_pipeline.py) đã kiểm tra loại cặp, giữ ngân sách nhóm, chạy bằng TaskGroup, hủy nhánh còn lại khi cần dừng, đối soát nhóm rồi trả theo thứ tự gọi. Nhật ký ghi theo thứ tự hoàn thành. [T4](../../ai/evaluations/skills/parallel-agent-t4.md) giới hạn một nhóm hai nhánh đọc mỗi run theo tổ chức. Đây là nơi tách lịch thực thi khỏi quyết định của model.
2. [CandidateAccess.assert_refs](../../backend/app/modules/assistant/adapters/candidate_access.py) kiểm tra actor và [assert_job_claim](../../backend/app/modules/assistant/adapters/repository.py) dùng FOR UPDATE. Giao dịch này commit trước khi đọc nguồn. Project và task đã có đường đọc theo lô trong một lần kiểm tra. Ở Work + Risk, 0 ms, số lần assert_refs trung bình chỉ giảm 102 → 100. Cần biết lần nào kiểm tra nguồn giống nhau trong cùng phạm vi, lần nào bảo vệ một thời điểm mới.
3. [SessionService.locked](../../backend/app/modules/assistant/application/session_service.py) khóa job khi có ràng buộc job rồi khóa trạng thái phiên, lấy thời gian sau khi chờ. start_invocation và bước ghi kết quả đọc lịch sử theo invocation. [Recorder](../../backend/app/modules/assistant/adapters/tool_loop_recorder.py) cũng đọc header và payload. Đo riêng thời gian chờ, thời gian giữ khóa và số lần đọc trên từng đường. Hai nhánh chỉ đọc dữ liệu nghiệp vụ vẫn cùng ghi nhật ký.
4. [RunUsageService](../../backend/app/modules/assistant/application/session_usage_service.py) đã thu hẹp truy vấn quyết toán ở [T7](../../ai/evaluations/skills/parallel-agent-t7.md), giảm 31,5–37,6% số dòng trả về. Các bước tính số dư, đặt trước và đối soát nhóm còn đọc sổ. [T8](../../ai/evaluations/skills/parallel-agent-t8.md) đã giảm câu lệnh thiết lập quyền Work. Cả hai kết quả nhắc ta phải đo thời gian toàn lượt sau mỗi thay đổi.

## 4. Kế hoạch thử nghiệm đề xuất, chưa triển khai

Theo [kế hoạch T17–T28](../../ai/evaluations/skills/parallel-agent-delegation-implementation-plan.md), T17 đo hai chế độ hiện có A/C. T21 bổ sung B và T23 so sánh cả ba.

### T21 và T23 — Tách lợi ích gộp quyết định và chạy đồng thời

Dùng [worker thử nghiệm](../../backend/tests/parallel_t0.py) và [lịch T16](../../backend/tests/parallel_t16.py). Thêm chế độ B chỉ trong bộ đo. Không ép chạy tuần tự bằng cách giữ khóa cơ sở dữ liệu.

| Chế độ | Quyết định của model | Thực thi | So sánh |
|---|---|---|---|
| A | Hai lần bàn giao riêng như đối chứng hiện tại | Tuần tự | Mốc gốc |
| B | Một quyết định cấp cho cả cặp | Cùng hợp đồng nhóm với C, chạy lần lượt | A → B đo tác động gộp quyết định kèm chi phí quản lý nhóm |
| C | Giống B | Hai nhánh đồng thời như hiện tại | B → C tách phần lợi ích do chồng thời gian thực thi |

- Giữ B/C cùng prompt, dữ liệu, số lần gọi model, công cụ, quyền, hạn và ngân sách. Dừng đúng quy tắc khi nhánh trước thất bại, đối soát cả khoản chưa dùng. Ca phụ thuộc luôn chạy theo thứ tự.
- Đo trước Work + Risk ở 0 ms và Risk + Risk ở 1.500 ms. Đảo thứ tự A/B/C cân bằng, tối thiểu 20 bộ mỗi ô. Tách lượt chạy một worker với sáu tiến trình dùng chung PostgreSQL như T16. Ghi cả thời gian chờ nhận job và thời gian trong worker.
- Mở rộng [parallel_profile](../../backend/tests/parallel_profile.py) theo run, nhánh, giai đoạn, giao dịch và mẫu SQL tham số hóa. Ghi số lần, số dòng, tổng thời gian cursor, phần trùng, khoảng chờ pool, sự kiện chờ khóa PostgreSQL và khoảng từ khi lấy khóa đến commit. Không ghi tham số SQL, nội dung prompt hay bằng chứng. Đo chi phí bộ đo bằng một lượt đối chứng không bật truy vết chi tiết.
- Nếu B ngang hoặc nhanh hơn C ở Work + Risk, ưu tiên B cho đúng loại thao tác đó sau khi qua tiêu chí phát hành. Nếu C chỉ chậm ở tải cao, thử giới hạn số nhóm cùng chạy. Nếu C chậm ngay cả với một worker, tìm giao dịch hai nhánh cùng chờ. Nếu một mẫu SQL tốn thời gian máy chủ ở cả A/B/C, xem kế hoạch thực thi trên dữ liệu thử trước khi đề xuất index.

### Các bước tối ưu và nghiệm thu

| Bước | Chỉ thực hiện khi | Thay đổi nhỏ nhất và kiểm chứng |
|---|---|---|
| T18 · Xác minh | Cùng tập nguồn bị đọc lặp trong một lần xác minh | Gom đọc theo loại nguồn tại dịch vụ sở hữu. So khớp từng version và fingerprint. Thử cùng ID khác version, khác tenant, quyền bị thu hồi sau khi nhánh đầu xong. Không cache quyết định quyền qua bước model, resume hay lần ghi. |
| T19 · Khóa | Chờ job hoặc trạng thái phiên chiếm phần đáng kể trên đường quyết định thời gian toàn lượt | Chuyển chuẩn bị dữ liệu thuần túy ra trước khóa. Giữ thứ tự khóa và kiểm tra lease, sequence, quyền và idempotency khi ghi. Không giữ khóa qua model hay chờ nhánh khác. Thử hết lease trong lúc chờ, đảo thứ tự hoàn thành, mất xác nhận sau commit. |
| T20 · Ngân sách | Chi phí đọc sổ tăng theo số khoản ở reserve, remaining hoặc reconcile | Thử truy vấn tổng hợp có cùng phạm vi giao dịch. So khớp với kết quả đọc đầy đủ trên sổ cố định và khi tranh chấp. Không để nhánh mượn hạn mức của nhau, đóng sớm hay tính hai lần. |
| T28 · Phát hành | Có cấu hình hứa hẹn trong đối chứng | Chạy lại mọi tổ hợp T16, kiểm tra phục hồi và ca phụ thuộc. Sau đó đánh giá hội thoại thực với ngân sách đã duyệt. Báo cả chất lượng, p50/p95, chi phí, lỗi, retry và kết quả một phần. |

Dùng lại [kiểm thử tranh chấp và phục hồi](../../backend/tests/test_parallel_t2_integration.py), [hoàn thành ngược thứ tự](../../backend/tests/test_parallel_t3_worker.py) và [dừng nhóm](../../backend/tests/test_parallel_t3_stops.py). Theo [kế hoạch phát hành](../../ai/evaluations/skills/parallel-agent-delegation-implementation-plan.md), mỗi nhóm độc lập cần đúng ít nhất 19/20 và không kém đối chứng, giảm trung vị ít nhất 20%, chi phí trung bình tăng tối đa 10%. Không vi phạm quyền, ghi trùng, mất kết quả hay vượt ngân sách. Khi có lỗi an toàn, tắt nhận nhóm mới theo tổ chức và vẫn đối soát nhóm cũ.

## 5. Tái lập số đếm từ dữ liệu lưu

Chạy từ gốc repo. Không gọi model hoặc truy cập cơ sở dữ liệu. Dòng cuối của mỗi nhóm in số cặp, số cặp ít lệnh hơn, số cặp vừa ít lệnh hơn vừa tăng thời gian SQL và số cặp tăng thời gian SQL.

```bash
cd backend
.venv/bin/python -m tests.parallel_t16_report
.venv/bin/python - <<'PY'
from collections import Counter
from pathlib import Path
import json
from tests.parallel_t16_report import groups

def sql_ms(row):
    t = row["profile"]["exclusive_ms"]
    return t["sql_verification"] + t["sql_other"]

counts = {}
path = Path("../ai/evaluations/skills/parallel-agent-t16.jsonl")
for case, delay, off, on in groups(list(map(json.loads, path.read_text().splitlines()))):
    c = counts.setdefault(case, Counter())
    for a, b in zip(off, on, strict=True):
        fewer = b["profile"]["sql"] < a["profile"]["sql"]
        slower = sql_ms(b) > sql_ms(a)
        c.update(total=1, fewer=int(fewer), both=int(fewer and slower), slower=int(slower))
for case, c in counts.items():
    print(case, c["total"], c["fewer"], c["both"], c["slower"])
PY
```
