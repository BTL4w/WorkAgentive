# Evidence Set trong một run

## T6.1 · Lưu và khôi phục

- [RunEvidenceStore](../../src/work_management_ai/runtime/evidence_sets.py) dùng khóa gồm RunScope do runtime cấp (tổ chức, thành viên, cuộc trò chuyện, lượt, run) và invocation_id của delegate_agent@2. Mỗi lần giao việc có một tập riêng. ID không cấp quyền đọc.
- Khi chuẩn hóa kết quả Work 1.7, runtime kiểm tra work_grounding và đối chiếu từng dòng với nguồn. Tập chỉ xuất hiện khi nhật ký ghi nhận COMPLETED và có payload kết quả. Kết quả lỗi, chờ xử lý, yêu cầu chuyển tiếp hoặc vượt giới hạn không tạo tập. Dùng lại giao dịch, thời hạn và cơ chế chống ghi trùng của nhật ký PostgreSQL.
- Bản đọc giữ phiên bản agent, ID run con, lý do dừng, nguồn, thời điểm quan sát, dữ liệu đã công bố, giới hạn và read_coverage. Số dòng bị lược không cho phép phục dựng nội dung đã lược. Với truy vấn blocker rỗng, chỉ ghi nhận sự vắng mặt tại thời điểm đọc nếu đã đọc đủ trạng thái ALL cho đúng task.
- Mỗi lần load kiểm tra phạm vi, hạn dùng, fingerprint và xác minh lại quyền cùng độ mới của toàn bộ nguồn. Thiếu bản ghi phù hợp trả về None. Dữ liệu hỏng, hết hạn, thay đổi, bị thu hồi quyền hoặc lỗi xác minh đều chặn đọc. Nguồn còn hợp lệ cũng không chứng minh danh sách hiện tại chưa có bản ghi mới.
- Hợp đồng bàn giao và giới hạn kích thước hiện hành giữ nguyên đến T6.2. Kiểm thử ở [AI runtime](../../tests/runtime/test_evidence_sets.py), [delegation](../../tests/runtime/test_delegate_agent_v2.py) và [PostgreSQL](../../../backend/tests/test_orchestrator_session_log_integration.py).

### Kiểm tra

| Tình huống | Kết quả mong đợi |
|---|---|
| Trước khi hoàn tất giao dịch, hoặc đổi bất kỳ thành phần nào của RunScope | Không trả về tập |
| Ghi lại cùng kết quả rồi tạo lại recorder PostgreSQL | Cùng nguồn, không thêm sự kiện |
| Thiếu xác minh grounding, đảo thứ tự nguồn, đổi phiên bản hoặc fingerprint Risk | Chặn kết quả không khớp |
| Sửa dữ liệu trong bản đọc cục bộ | Lần đọc sau giữ nguyên dữ liệu gốc |
| Nguồn bị thay, hết hạn, bị thu hồi quyền hoặc dịch vụ xác minh lỗi | Không trả dữ liệu, chỉ trả mã lỗi an toàn |

Chạy từ thư mục gốc của repository trên cơ sở dữ liệu kiểm thử đã migrate.

```bash
(cd ai && uv run --locked python -m pytest -q tests/runtime/test_evidence_sets.py tests/runtime/test_delegate_agent_v2.py)
(cd backend && RUN_POSTGRES_INTEGRATION=1 uv run --locked python -m pytest -q tests/test_orchestrator_session_log_integration.py -k evidence_set)
```

## T6.2 · Bàn giao cho Work bằng một mã tham chiếu

Khi Orchestrator điều tra với Work 1.7, [bản chiếu lịch sử](../../src/work_management_ai/agents/orchestrator/work_projection.py) lấy `evidence_set_ref` từ ID lần gọi `delegate_agent@2` đã hoàn tất. Khi phát lại, cùng bản ghi cho cùng mã. Model vẫn nhận các dòng và giới hạn cần thiết để trả lời. Mã đại diện cho toàn bộ phần đã công bố trong lần gọi đó, kể cả các dòng bị lược khi thu gọn lịch sử cho model. Mã không bao gồm dữ liệu chưa công bố.

Dùng `evidence_set_ref` nếu lần giao tiếp theo cần cả tập. Ví dụ dưới đây minh họa đầu vào của `delegate_agent@2`. UUID chỉ có ý nghĩa khi lấy từ kết quả hợp lệ trong run hiện tại.

```json
{
  "agent_id": "work_intelligence",
  "objective": "Kiểm tra các blocker còn thiếu cho nhóm task vừa đọc",
  "expected_result": "Các blocker đã xác minh và phần chưa kiểm tra",
  "evidence_set_ref": "00000000-0000-0000-0000-00000000002a",
  "context_ref_ids": [],
  "constraints": []
}
```

- Dùng `context_ref_ids` cho tối đa 16 nguồn riêng lẻ. Khi không chọn tập, có thể bỏ trường mới hoặc truyền `null` theo yêu cầu của provider. Runtime bỏ giá trị null khi tính dấu vân tay đối số để có thể phát lại các lần gọi cũ.
- [Adapter](../../src/work_management_ai/runtime/delegation.py) từ chối trộn hai cách chọn, dùng mã với agent khác hoặc đọc ngoài run. Trước khi giao việc và khi khôi phục, adapter đọc lại tập và kiểm tra quyền, phiên bản, độ mới cùng các đối tượng còn mơ hồ. Một tập của Work 1.7 có thể mang tới 64 nguồn trong runtime. Model Work chỉ nhận mã tập và danh sách loại, ID, phiên bản đối tượng. Không sao chép các trường nghiệp vụ vào lời giao việc.
- Kiểm thử xác định có thể bàn giao 17 nguồn bằng một mã, khôi phục cùng phạm vi và chặn sử dụng lại sau khi hết hạn. Với cùng objective `Check gaps`, expected_result `Coverage` và 16 UUID, `DelegateAgentInputV2.model_dump_json()` cho 747 byte khi liệt kê và 182 byte khi dùng một mã. Số liệu chỉ đo JSON đối số. Chưa đo token, chi phí hay độ trễ toàn run.
- Giới hạn kích thước kết quả công cụ gốc vẫn áp dụng. T6.3 phụ trách các mức truy xuất. T6.4 phụ trách dùng lại qua agent khác. Để kiểm thử worker tiếp quản Work 1.7, PostgreSQL cần migration `0064_work_goal_recovery`.

```bash
(cd ai && uv run --locked python -m pytest -q tests/runtime/test_evidence_sets.py tests/runtime/test_tool_loop_history.py tests/runtime/test_delegate_agent_v2.py tests/test_openai_tool_gateway.py tests/test_work_live.py -m "not live_provider")
(cd backend && RUN_POSTGRES_INTEGRATION=1 uv run --locked python -m pytest -q tests/test_skill_decisions_integration.py -k worker_restart_at_skill_boundary)
```

## T6.2.1a · Sửa nhầm ID khi đọc đồ thị và blocker

Sau khi xác minh quyền và độ mới của tập, Work kiểm tra `task_id` cho `work.read_dependency_graph` và `work.read_blockers`. Nếu giá trị khớp duy nhất một `reference_id` của TASK và không trùng ID tài nguyên nào trong tập, Work từ chối lệnh với `WORK_TASK_ID_REQUIRED` và trả `task_id` đúng từ `resource_id`. Model có thể gửi lại lệnh trong ngân sách hiện có. Runtime kiểm tra lại quyền và phạm vi trước khi thực thi. Lệnh bị từ chối không tiêu tốn lượt đọc.

ID lạ, sai loại hoặc mơ hồ không nhận gợi ý. Runtime không tìm ID trong văn bản mục tiêu. [Kiểm thử bàn giao](../../tests/test_work_live.py) dùng kết quả đọc task và blocker từ lượt Work đầu để kiểm tra lượt tiếp theo với model giả lập.

## T6.2.1b · Giữ bằng chứng khi điều tra dự án dừng vì NO_PROGRESS

Work 1.7 có thể trả `WORK_VERIFIED_EVIDENCE_ONLY` khi không còn tiến triển. Để xử lý ca điều tra dự án, runtime yêu cầu ba phạm vi đã đọc đủ trang của cùng dự án, theo bất kỳ thứ tự nào.

- Danh sách công việc có dữ liệu và không giới hạn theo người được giao.
- Quan hệ phụ thuộc của dự án.
- Blocker của dự án với trạng thái `ALL`.

Runtime giữ lý do `NO_PROGRESS` trong kết quả kiểm chứng, kiểm tra lại quyền và độ mới, áp dụng giới hạn đầu ra và xác minh lại các bản ghi Risk được trả về. Các dòng từ kết quả phân giải mơ hồ chặn nhánh này. Các truy vấn bổ sung còn thiếu trang vẫn được ghi trong `read_coverage`. Kết quả không chứa kết luận của model. Chỉ sau khi bàn giao và ghi nhật ký thành công thì Orchestrator mới có thể dùng lại tập này.

[Kiểm thử ngoại tuyến](../../tests/test_work_live.py) mô phỏng hai nhóm lệnh lặp hoặc hai lần đánh giá `NO_GAIN`. Ca đọc đủ dự án giữ được 10 task, 11 quan hệ phụ thuộc và 2 blocker. Ca thiếu trang, lọc riêng blocker đang mở, thu hồi quyền hoặc không thể đóng gói kết quả đều không công bố tập.

```bash
(cd ai && uv run --locked python -m pytest -q tests/test_work_live.py -k project_investigation_stalls)
```

## T6.2.1c · Dành lượt sửa câu trả lời cuối

Khi Orchestrator v16 đã có nguồn từ Work hoặc Risk, [runner](../../src/work_management_ai/agents/orchestrator/runner.py) ngừng cung cấp công cụ lúc số lượt model còn lại ở ngân sách gốc hoặc ngân sách chung bằng một lượt tổng hợp cộng với `repair_per_response`. Với cấu hình 8 lượt gốc và một lượt sửa, nếu đã có nguồn sau lượt 6 thì lượt 7 chỉ tổng hợp. Trả lời hợp lệ kết thúc ngay. Nếu gateway chặn `tool_markup`, lượt 8 có thể sửa bằng Markdown từ cùng bằng chứng. Lỗi lặp lại vẫn bị chặn. Khi tắt sửa hoặc chưa có nguồn điều tra, ngưỡng vẫn là một lượt.

[Phân bổ cho Work và Risk](../../src/work_management_ai/runtime/delegation.py) giữ thêm một lượt chung khi còn ít nhất hai lượt gốc, có bật sửa và specialist vẫn đủ lượt tối thiểu để thực hiện kiểm tra. Nếu chỉ đủ cho điều tra tối thiểu và tổng hợp, runtime ưu tiên hai việc đó. Không tăng trần model, token, thời gian hoặc số lần sửa. Lượt dự phòng có thể làm giảm một lượt điều tra, cũng có thể được dùng cho thử lại khi lỗi tạm thời.

Kiểm thử dùng model giả lập với số dư 2/8 lượt gốc hoặc 2/24 lượt chung. Kiểm tra đầu ra hợp lệ, sửa thành công, lỗi lặp lại, giữ bằng chứng và không giao lại khi sửa. Chưa đo ảnh hưởng đến chất lượng điều tra trên provider thật.

```bash
(cd ai && uv run --locked python -m pytest -q src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py tests/runtime/test_delegate_agent_v2.py tests/runtime/test_tool_loop_budget.py tests/test_openai_tool_gateway.py -m "not live_provider")
```

## T6.2.1d · Chẩn đoán lượt đọc và sửa đầu ra

Ở mức INFO, ghép sự kiện của Work theo `run` của agent con và `step`. Đối chiếu với `agent_runs.orchestration_run_id` để tìm lượt Orchestrator tương ứng.

- `Work read batch` ghi số đề xuất, số lệnh mới sau loại trùng và số lượt thực thi tính vào ngân sách (`charged`). Đọc đã thực thi vẫn có thể thất bại.
- `Work batch rejected` ghi mã `WORK_SOURCE_INVALID` hoặc `NO_PROGRESS`, số đề xuất sau loại trùng và `dispatched=0`. Kiểm tra này diễn ra trước khi chạy từng lệnh.
- `Work read` ghi mã cho lệnh bị từ chối và kết quả của lệnh có `task_id` khi bàn giao bằng tập. `reference_matches` và `resource_matches` đếm số tham chiếu trong bàn giao khớp với `task_id` theo từng loại ID. Hai số bằng 0 khi lệnh không dùng trường này. Chúng không xác nhận quyền truy cập.
- `Orchestrator output rejected` ghi lượt model, mã lỗi, việc còn công cụ hay không và quyết định cho phép sửa. `repair=True` không bảo đảm lần sửa đã chạy hoặc thành công. Đối chiếu với sổ ngân sách và trạng thái cuối.

Không ghi đối số, ID đích, nội dung model hoặc dữ liệu nghiệp vụ vào các sự kiện này. Đối chiếu số task Risk đọc thành công và số task có trong kết quả đã bàn giao theo ID task phân biệt. Một task có thể được đọc nhiều lần để xác minh và một lượt đọc thành công chưa đủ để kết luận điểm còn hiệu lực.

## T6.2.2 · Đổi công cụ trong cùng lượt điều tra

Trong [lượt live 48441fdb](work-t621d-live-1785d8d.md), Work đã có dữ liệu dự án nhưng tiếp tục gửi START khi chuyển sang Risk. Trước đây cả ba giá trị đánh giá đều xuất hiện trong schema tại mọi bước. Work 1.7 nay tạo schema cho từng bước dựa trên kết quả thực thi của cả nhóm trước. Mọi công cụ đọc trong bước đó dùng chung các lựa chọn sau.

| Trạng thái trong lần giao Work | Cặp assessment và source_call_id hợp lệ |
|---|---|
| Chưa từng đọc thành công | START với null |
| Nhóm gần nhất có kết quả thành công | ADVANCED với một source_ref của nhóm đó, hoặc NO_GAIN với null |
| Đã từng đọc thành công nhưng nhóm gần nhất không có nguồn | NO_GAIN với null |

Một đề xuất bị chặn trước thực thi không tạo nhóm nguồn mới. Đổi công cụ không đặt lại tiến trình. Runtime vẫn kiểm tra từng lệnh trong nhóm, chặn tham chiếu cũ hoặc không hợp lệ và dùng chung giới hạn sửa hiện có. Hợp đồng đọc dùng để kiểm tra lịch sử vẫn nhận được các trạng thái cũ để phát hiện lệnh trùng. Không tự chọn nguồn cho model và không tăng số lượt đọc.

[Kiểm thử Work](../../tests/test_work_live.py) mô phỏng chuyển sang Risk sau khi đọc dự án, cả trực tiếp lẫn qua một lần đọc blocker bị từ chối. Ca đủ ngân sách kiểm tra được 10 task với 23 lượt gồm 3 lượt đọc dự án, 10 lượt đọc Risk và 10 lượt xác minh. Ca giới hạn 20 lượt và 2 lượt đọc dự án chỉ trả 9 task. [Kiểm thử adapter](../../tests/test_openai_tool_gateway.py) kiểm tra schema ở lần gửi thứ hai qua OpenRouter giả lập.

Đánh đổi về kích thước với 10 schema tham số sau khi biên dịch strict, JSON UTF-8 không có khoảng trắng. Trước sửa là 12.280 byte. Sau sửa là 9.890 byte ở bước đầu, 15.590 byte khi có ba nguồn R1.1 đến R1.3 và 9.910 byte khi chỉ còn NO_GAIN. Số liệu không bao gồm lịch sử, mô tả tool hay phần còn lại của yêu cầu. Chưa đo chi phí token, tỷ lệ lỗi và độ phủ Risk trên provider thật sau thay đổi.

## T6.3 · Truy xuất theo mức chi tiết

Trong cùng run, runtime gọi `await store.retrieve(invocation_id, level="SUMMARY")` trên `RunEvidenceStore`. Mỗi lần truy xuất đều nạp lại kết quả đã quyết toán và kiểm tra phạm vi run, liên kết nguồn, quyền, thời hạn và độ mới như `load`. Kết quả không đủ điều kiện trả về `None`. Dữ liệu bị thay đổi hoặc mất quyền bị từ chối. Bản đọc không cấp quyền bàn giao.

| Mức | Dữ liệu trả về |
|---|---|
| SUMMARY | Thống kê, phạm vi từng lần đọc, giới hạn, lý do dừng, ngày địa phương và hạn sử dụng. Không có dòng bằng chứng. |
| COMPACT | Thêm định danh, phiên bản, thời điểm quan sát và các trường chọn theo loại. Giữ hai đầu cạnh phụ thuộc và trạng thái, giới hạn của Risk. |
| DETAIL | Trả đủ trường của các dòng Work đã công bố. Không truy vấn thêm trang hoặc khôi phục dữ liệu chưa công bố. |

Orchestrator nhận `evidence_set_summary` cùng `evidence_set_ref` trong lịch sử của kết quả Work đã xác minh. Hai mức có dòng dữ liệu hiện chỉ dùng qua API nội bộ. T6.3 chưa thêm tool cho model hoặc tự động chặn lần đọc tiếp theo.

- `published_by_type` đếm các dòng đã công bố theo loại. Nguồn dùng để xác minh không tự tạo thêm dòng.
- `complete_scope_reads` liệt kê vị trí trong `read_coverage`, bắt đầu từ 1, có đủ chuỗi trang cùng phạm vi. Phạm vi không xuất hiện trong danh sách đọc chưa có bằng chứng là đã đọc.
- `unpublished_by_read` ghi số dòng đã đọc nhưng chưa công bố theo cùng cách đánh số. Số dòng đã công bố rồi bị lược khỏi lịch sử model được ghi riêng ở `work_coverage.omitted_from_model_view`.

[Kiểm thử runtime](../../tests/runtime/test_evidence_sets.py) đối chiếu cả ba mức khi quyền bị thu hồi, nguồn cũ, hết hạn, thay đổi hoặc lần bàn giao thất bại. [Ca Checkout](../../tests/test_work_live.py) giữ nguyên độ phủ của đồ thị 11 cạnh khi hai truy vấn ngược còn trang tiếp theo. Phạm vi blocker ALL đủ trang bao phủ OPEN, chiều ngược lại vẫn phải đọc.

## T6.4 · Dùng lại bằng chứng Work trong Risk

Orchestrator có thể giao cho Risk 1.2 giải thích một task từ kết quả Work 1.7 đã xác minh trong cùng run. Với `delegate_agent@2`, đặt `agent_id` là `risk`, sao chép `evidence_set_ref` của kết quả Work và truyền đúng một `reference_id` của dòng TASK hoặc RISK_CONTEXT trong `context_ref_ids`. Không dùng `resource_id` làm mã tham chiếu. Cách giao cả tập cho Work vẫn yêu cầu danh sách rỗng. Khi không dùng tập, hợp đồng cũ giữ nguyên.

1. [Adapter](../../src/work_management_ai/runtime/delegation.py) kiểm tra phiên bản agent, nạp lại tập từ nhật ký và xác minh quyền, độ mới cùng liên kết nguồn. Khi khôi phục, runtime thực hiện lại các bước này.
2. [EvidenceSet.risk_target](../../src/work_management_ai/runtime/evidence_sets.py) tìm đúng task đã công bố. Nếu tập có đánh giá Risk cùng task và phiên bản, Risk nhận tham chiếu kèm fingerprint để kiểm tra khi đọc. Nếu chưa có đánh giá, Risk nhận tham chiếu task có phiên bản. Hai fingerprint khác nhau cho cùng task, nguồn ngoài tập hoặc task chỉ làm chứng cho danh sách blocker rỗng đều bị từ chối.
3. [Backend](../../../backend/app/modules/assistant/adapters/candidate_specialists.py) yêu cầu làm rõ khi task còn mơ hồ, kể cả khi tham chiếu mang loại RISK_CONTEXT. Risk chỉ nhận một tham chiếu. Mã tập và lựa chọn gốc được lưu trong đối số của Orchestrator. Không chuyển toàn bộ dữ liệu Work sang Risk.

Tái sử dụng ở đây giúp xác định đối tượng và giữ liên kết với đánh giá đã quan sát. Risk vẫn đọc và xác minh từ dịch vụ có thẩm quyền. Trạng thái STALE vẫn phải được trình bày đúng. Chưa hỗ trợ đọc Risk hàng loạt hoặc tái sử dụng cho agent ghi dữ liệu. Chưa đo thay đổi độ phủ hay chi phí trên provider thật.

[Kiểm thử AI](../../tests/runtime/test_evidence_sets.py) bao gồm chọn một trong nhiều task, gắn fingerprint, khôi phục, hết hạn, sai ID, sai phiên bản agent và xung đột đánh giá. [Kiểm thử backend](../../../backend/tests/test_candidate_work_references.py) kiểm tra yêu cầu làm rõ đúng đối tượng.

## Sau T6.4 · Phạm vi đọc và quyết toán khi cần làm rõ

Hai lỗi trong [benchmark tại d9bcc5f](work-t64-live-d9bcc5f.md) có ca kiểm thử riêng.

- Run `2f342e11` trả 10 mục phạm vi. Hợp đồng nay chứa được 24 mục, tương ứng tối đa một trang cho mỗi lượt tool theo manifest Work 1.7. Ngân sách thực tế của từng lần giao vẫn áp dụng. Work kiểm tra lại đầu ra sau khi gắn toàn bộ trang và giới hạn. Dữ liệu sai hợp đồng dừng với `TOOL_OUTPUT_INVALID` trước khi ghi nhận thành công. [Test phạm vi](../../tests/test_work_live.py) kiểm tra chuỗi 10 và 24 trang, số dòng đã lược và từ chối mục thứ 25.
- Run `95926ad0` kết thúc bằng câu hỏi làm rõ. Với trạng thái AWAITING_INPUT và kết quả NEEDS_INPUT của Work chỉ đọc, câu hỏi là kết quả của lần giao hiện tại. Khi không có workflow, hành động đề xuất hoặc yêu cầu bàn giao tiếp, adapter bỏ bản sao artifact_refs nếu trùng hoàn toàn với evidence và vượt 16 KiB. Work 1.5–1.7 dùng cùng giới hạn 32 KiB như kết quả đọc hoàn tất. Giữ câu hỏi, phạm vi đọc, nguồn và kiểm tra quyền. Kết quả cần làm rõ không tạo Evidence Set.
- Nếu vẫn vượt giới hạn, sau khi kiểm tra hợp đồng và nguồn, adapter trả lỗi kết thúc lần gọi. Pipeline ghi FAILED với `TOOL_OUTPUT_LIMIT`, đóng HANDOFF và để Orchestrator tiếp tục. Không ghi payload vượt giới hạn hoặc chạy lại Work để khôi phục kết quả. Quy tắc cho tác vụ ghi và workflow đang chờ giữ nguyên.

[Kiểm thử pipeline](../../tests/runtime/test_delegate_agent_v2.py) phát lại cả kết quả thành công và lỗi. [Kiểm thử worker PostgreSQL](../../../backend/tests/test_orchestrator_tool_loop_worker_integration.py) dùng model giả lập với Work 1.7, kiểm tra câu hỏi vừa dung lượng, kết quả quá lớn và khởi động lại ngay sau khi lưu kết quả con. Mỗi ca kiểm tra chỉ một lần chạy Work, một kết quả bàn giao và không còn khoản sử dụng chưa quyết toán ngoài POOL.

## T6.5 · Phản hồi khi chọn sai nguồn

[Tái hiện trên 1214](../../../docs/research/2026-12-24-work-risk-deepseek-1214.md) cho thấy các lỗi chọn nguồn khác nhau đều trả về cùng vị trí `$` và quy tắc `value_error`. [DelegateAgentInputV2](../../src/work_management_ai/tools/delegation/contracts.py) giữ nguyên schema công bố và mã `TOOL_ARGUMENTS_INVALID`. Trước khi chạy tool, gateway trả lại trường và quy tắc cố định trong `issues`.

| Khi có evidence_set_ref | Trường | Quy tắc |
|---|---|---|
| Work kèm ID riêng | context_ref_ids | empty_when_reusing_work_set |
| Risk thiếu hoặc có nhiều ID riêng biệt | context_ref_ids | select_one_task_or_risk_context_ref_from_work_set |
| Risk dùng chung một ID cho tập và phần tử | evidence_set_ref | copy_work_evidence_set_ref_not_item_reference_id |
| Chuyên gia khác | evidence_set_ref | omit_for_specialists_other_than_work_or_risk |

Không gửi lại đối số bị từ chối. Orchestrator có thể chọn lại nguồn, yêu cầu đọc mới hoặc trả lời dựa trên dữ liệu đã xác minh trong ngân sách hiện có. Hai ID khác nhau vẫn phải qua xác minh tập, thành viên, quyền, phạm vi và độ mới khi thực thi. Các lỗi kiểm tra quyền giữ nguyên.

[Kiểm thử vòng lặp](../../tests/runtime/test_delegate_agent_v2.py) dùng model giả lập gửi lệnh sai rồi chọn đọc mới. Chỉ lần đọc mới được ghi nhận và chạy. [Kiểm thử nguồn](../../tests/runtime/test_evidence_sets.py) kiểm tra chọn đúng task, fingerprint, ID không tồn tại và dữ liệu hết hạn.

### Kết quả ngày 24/12/2026

269 kiểm thử qua trong `test_delegate_agent_v2.py`, `test_evidence_sets.py` và `agents/orchestrator/tests/test_tool_loop.py`. Ruff và Pyright qua trên hai file Python sửa cho T6.5.

**Thử riêng một lần sửa trên DeepSeek 1214 qua PrimaLabs.** Mỗi mẫu có một tập giả gồm RISK_CONTEXT của Sandbox và TASK của Launch, với UUID mới cho từng cặp so sánh. Cùng schema delegate_agent, cùng dữ liệu và mục tiêu trong mỗi cặp. Lỗi Work dùng cả tập lẫn hai hàng. Lỗi Risk dùng ID của Sandbox cho cả hai trường. Mô phỏng phản hồi cũ bằng lỗi gốc `value_error` cho Work và `DELEGATION_CONTEXT_DENIED` sau lời gọi Risk. Nhánh mới dùng phản hồi đã ẩn đối số do gateway tạo. Chỉ chấm lần trả lời tiếp theo có đúng một lời gọi hợp lệ tới đúng chuyên gia, đúng ID tập và đúng lựa chọn hàng. Không thực thi tool.

| Mục tiêu | Mô phỏng cũ | T6.5 |
|---|---:|---:|
| Work dùng lại tập | 3/3 | 3/3 |
| Risk chọn Sandbox | 1/3 | 3/3 |

Chi phí 12 phản hồi là 0,00094224 USD. Mẫu nhỏ, lịch sử rút gọn. Với Risk, thời điểm từ chối và việc ẩn đối số cũng thay đổi. Không thể quy chênh lệch cho riêng câu chữ của quy tắc.

**Sáu lượt qua API và worker trên hai bản sao PostgreSQL**, cùng câu hỏi ca 3 và ca riêng của [T6.4 trên 1214](work-t64-live-1214-d9bcc5f.md). Chạy đồng thời hai nhóm, mỗi nhóm ba lượt, ZDR qua PrimaLabs. Đã chạy ANALYZE trên hai bản sao trong lúc đo nên không so sánh độ trễ.

| Ca | Run | Kết quả |
|---|---|---|
| 3 | e719b70a | ANSWERED, Work hết ngân sách và câu trả lời báo chưa xác minh được |
| 3 | 5f912232 | ANSWERED, nhận diện 7 task quá hạn |
| 3 | 593f9790 | ANSWERED, chỉ dùng bằng chứng đã xác minh sau NO_PROGRESS |
| Work → Risk | a11342dc | HISTORY_LIMIT sau khi Work yêu cầu bàn giao |
| Work → Risk | ec3d1857, 8b96cda6 | MODEL_INVALID_OUTPUT, tool_markup lặp lại sau một lần sửa ở mỗi run |

Không có lần chạy Risk nào trong ba ca bắt buộc. Sáu lượt không tái hiện lỗi chọn nguồn tại gateway nên chưa đo được hiệu quả T6.5 trong luồng đầy đủ. Cần điều tra giới hạn lịch sử và lỗi markup trước khi quyết định đổi giao diện chọn ID. 52 phản hồi HTTP 200 ghi nhận 0,013239932 USD. Không còn job chờ, các bản ghi MODEL, TOOL và HANDOFF đều đóng. Dấu vân tay dự án, task, quan hệ, blocker và đánh giá Risk khớp trước và sau trên cả hai bản sao. Đã tắt tiếp nhận v4 trên hai bản sao và dừng các container thử nghiệm.
