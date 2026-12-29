# Kế hoạch triển khai nhiều chuyên gia chạy song song

29/12/2026 · Đã đo đến T16 · Ứng dụng mặc định chạy tuần tự

Thử nghiệm theo tổ chức từ [T4](parallel-agent-t4.md) chỉ hỗ trợ Work và Risk. [T9](parallel-agent-t9.md) chưa đạt ngưỡng giảm độ trễ. [T10](parallel-agent-t10.md) kiểm toán cả bảy chuyên gia và xác định điều kiện mở rộng. H29 được theo dõi riêng ở cuối kế hoạch.

## Quyết định và phạm vi

Orchestrator quyết định khi nào nên giao các nhiệm vụ độc lập trong cùng một phản hồi. Runtime xác minh từng đích, giới hạn quyền và tài nguyên, chạy các nhánh đủ điều kiện rồi trả kết quả cho Orchestrator tổng hợp. Giữ `delegate_agent@2`, vòng lặp hiện có và một chủ thể trả lời người dùng. Không thêm agent điều phối hay yêu cầu lập kế hoạch cố định.

**Mốc đầu tiên là hai lượt Work chỉ đọc trên hai dự án riêng biệt.** Chỉ bật khi lớp truy cập dữ liệu thực sự giới hạn mỗi nhánh trong dự án đã xác minh. Mốc tiếp theo cho phép hai Risk trên hai task hoặc Work và Risk độc lập. Thứ tự này tận dụng khả năng khôi phục Work đã có. Đích của cả hai mốc là giảm thời gian chờ mà vẫn giữ chất lượng, quyền truy cập và ngân sách.

| Tình huống | Quyết định dự kiến |
|---|---|
| Work đọc dự án A và Work đọc dự án B, mỗi nhánh có một phạm vi đã khóa | Chạy đồng thời ở mốc đầu |
| Work tìm task, Risk cần tập bằng chứng vừa tạo | Chạy Work trước. Sau khi ghi nhận kết quả, Orchestrator mới có thể yêu cầu Risk |
| Work đã trả về hai task, Risk giải thích mỗi task từ cùng tập | Mốc hai cho phép song song nếu hai đích khác nhau và tập còn hợp lệ |
| Work đọc A và Risk đọc task thuộc B đã có dữ liệu | Mốc hai, xác minh phạm vi bằng dữ liệu máy chủ |
| Nhiều Risk cùng task dù ID tham chiếu hay mô tả khác nhau | Chặn nhóm trước khi chạy, yêu cầu chọn lại một lần theo giới hạn hiện có |
| Phạm vi chưa rõ, nhóm trộn tool và delegation, thao tác ghi, approval hoặc job có thể chờ | Giữ đường gọi đơn. Nếu model gửi cả nhóm, trả lỗi có thể sửa theo hợp đồng hiện có |

Đề xuất mặc định tắt, giới hạn thử nghiệm hai nhánh mỗi run. Cấu hình do runtime quản lý. Không tự chọn lệnh đầu, không gộp mục tiêu bằng so khớp văn bản, không tự chuyển nhóm bị từ chối thành chuỗi tác vụ.

## Căn cứ lúc lập đề xuất ngày 24/12/2026

- [Thực nghiệm Sao Mai](work-risk-native-dsml-20261224.md) ghi nhận 15/20 lượt đạt. Trong 9 nhóm bị chặn có 7 nhóm chỉ gọi Risk nhiều lần, 1 nhóm Risk + Risk + Work, 1 nhóm Risk + Reporting. Bốn nhóm phục hồi, năm nhóm dừng sau HTTP 400. Chưa có bằng chứng rằng 9 nhóm đều độc lập. Dùng mẫu này để kiểm tra hồi quy và tách lỗi provider khỏi hiệu quả chạy song song. Đợt đo có thay đổi cục bộ ngoài commit, cần đo lại đối chứng trên cùng bản build.
- [Runner](../../src/work_management_ai/agents/orchestrator/runner.py) đã dùng `asyncio.TaskGroup` và lưu vị trí gọi. Adaptive hiện để trống `parallel_reads`. `observe_result` có thể trả về sớm khi gặp một nhánh yêu cầu dừng.
- [Tool pipeline](../../src/work_management_ai/runtime/tool_pipeline.py) kiểm tra lại nhóm đọc, tuần tự hóa ghi sự kiện và chặn kết quả chờ. Giữ nguyên danh sách bốn tool đọc. T1 kiểm tra riêng nhóm bàn giao theo tham số đã xác minh.
- [DelegationAdapterV2](../../src/work_management_ai/runtime/delegation.py) đã xác minh scope, phiên bản, nguồn và tạo khóa theo receipt. `_inline_child_budget` đang tính phần cấp cho một nhánh từ số dư. Hai nhánh có thể cùng nhìn thấy một số dư. [PostgreSQL](../../../backend/app/modules/assistant/adapters/session_usage.py) đã xử lý tranh chấp khi cấp riêng lẻ.
- [Runner PostgreSQL](../../../backend/app/modules/assistant/adapters/delegation_tools.py) phân biệt kết quả đã có với run đang chạy. `supports_inline_goal_recovery` chưa bao gồm Risk. Đọc lại kết quả đã hoàn tất và chạy tiếp sau gián đoạn cần các test riêng.

## Các bước triển khai theo thứ tự

### T0 · Chốt đối chứng và kiểm tra tính khả thi

- [x] Ghi SHA, diff cục bộ liên quan, phiên bản model, endpoint, prompt, manifest, giới hạn và múi giờ. Chạy trên bản sao dữ liệu kiểm thử. Chọn hai dự án người thử có quyền đọc, hai task có đánh giá và một đích ngoài quyền.
- [x] Chạy tuần tự các ca ở bảng trên. Ghi thời gian từng nhánh, thời gian toàn lượt, số lần gọi model và tool, token, chi phí, độ đúng của nguồn và số lần thử lại. Xác nhận giới hạn của release cho phép hai lần bàn giao và còn lượt tổng hợp.
- [x] Kiểm tra đường gọi Work từ handoff đến từng tool và bộ đọc backend. Thử thoát phạm vi qua tìm kiếm, danh sách, quan hệ chéo dự án và kết quả phân trang. Nếu chưa khóa được đích, hoàn thiện ràng buộc ở T1 trước khi bật. Không tự tăng ngân sách để đạt benchmark.

**Hoàn thành khi** có dữ liệu đối chứng tái lập được và test chứng minh hạn chế hiện tại, bao gồm nhóm bị từ chối trước dispatch.

**Kết quả ngày 29/12** — [Báo cáo T0](parallel-agent-t0.md) và [biên nhận](parallel-agent-t0.jsonl). Worker và PostgreSQL chạy thật, quyết định model và token được mô phỏng. Đã xác nhận đủ ngân sách cho hai lượt bàn giao tuần tự và tổng hợp. Bảy nhóm bị chặn trước khi thực thi. T1 cần khóa phạm vi dự án ở cả bộ đọc tài nguyên riêng lẻ. Chưa đánh giá mức tăng tốc hay chi phí khi chạy song song.

### T1 · Kiểm tra cả nhóm trước khi thực thi

- [x] Tách phần xác minh không tạo hiệu ứng từ `DelegationAdapterV2._prepare`. Dùng chung với gọi đơn. Giữ kiểm tra tool pin, hợp đồng [DelegateAgentInputV2](../../src/work_management_ai/tools/delegation/contracts.py), lease, actor, tenant, phiên bản, quyền và freshness. Không cho agent con tự mở thêm nhóm.
- [x] Trong [runner](../../src/work_management_ai/agents/orchestrator/runner.py) phân biệt nhóm đọc cũ với nhóm toàn `delegate_agent@2`. Trong pipeline xác minh lại điều kiện bằng trạng thái tin cậy, kể cả khi gọi trực tiếp hay resume. Chỉ cho phép tổ hợp agent và phiên bản đã kiểm chứng chỉ đọc, chạy nội tuyến, không cần chờ.
- [x] Phân giải tất cả nguồn từ trạng thái đã công bố trước nhóm. So sánh ID tài nguyên thật sau khi chuẩn hóa TASK và RISK_CONTEXT. Không dùng UUID của reference làm bằng chứng hai đích khác nhau. Cấm tham chiếu tới đầu ra chưa có của nhánh khác. Khi phạm vi có thể chồng nhau hoặc thiếu căn cứ thì từ chối cả nhóm.
- [x] Gắn phạm vi đã xác minh vào từng lần đọc của specialist, kể cả tool tự khám phá. Kiểm tra lại quyền khi chạy và trước khi trả bằng chứng. Nếu một nhánh không đủ quyền, không chạy nhánh nào trong nhóm mới. Không tiết lộ đích bị từ chối trong phản hồi sửa lỗi.

**Hoàn thành khi** các ca cùng đích, alias, tenant khác, nguồn cũ, thiếu quyền, nhóm trộn và phiên bản chưa được bật đều tạo 0 child run. Gọi đơn và nhóm đọc cũ giữ nguyên hành vi.

**Kết quả ngày 29/12** — [Pipeline](../../src/work_management_ai/runtime/tool_pipeline.py) dùng chung bước chuẩn hóa và kiểm tra chính sách với gọi đơn. Chỉ hai Work 1.7.0, mỗi bên có một tham chiếu dự án còn hiệu lực và hai ID dự án khác nhau, mới qua được bước kiểm tra nhóm. T1 chưa cấp ngân sách, ghi sự kiện nhóm hay chạy nhánh. Orchestrator vẫn yêu cầu gọi đơn. Pipeline từ chối gọi riêng một phần tử của nhóm kể cả khi khôi phục.

[Phạm vi đọc](../../src/work_management_ai/tools/work/project_scope.py) do runtime gắn vào handoff và từng yêu cầu đọc. [Backend](../../../backend/app/modules/assistant/adapters/work_tools.py) kiểm tra lại quyền, phiên bản dự án và dự án chứa task. Nhánh được đọc trang dự án, tìm kiếm trong dự án và theo dõi task đã thấy. Các lượt đọc không xác minh được phạm vi như tìm theo tên trên toàn bộ dự án, đọc riêng dependency hoặc tiêu chí nghiệm thu, recall, danh sách cá nhân và Risk vẫn bị chặn trong nhóm. Gọi đơn giữ nguyên quyền hiện tại.

[Kiểm thử nhóm](../../tests/runtime/test_parallel_delegation.py) và [kiểm thử PostgreSQL](../../../backend/tests/test_parallel_t0_integration.py) bao gồm nguồn chưa công bố, alias, mất quyền, phiên bản cũ, gọi lại và đọc chéo dự án. Chạy lại 20 lượt worker với model mô phỏng cho kết quả khớp T0 về thứ tự nhánh, số lượt gọi, ngân sách và trạng thái kết thúc. Không có nhánh nào từ bảy nhóm được chạy.

**Kiểm thử hồi quy T1** — 996 ca AI đạt trong runtime, T0, Orchestrator và Work Intelligence. Trong 98 ca backend, 95 ca đạt ở lượt chạy với PostgreSQL và 3 ca xem trước câu trả lời đạt khi chạy lại với Redis riêng (`verified`, `rejected`, `disabled`).

### T2 · Cấp ngân sách và ghi nhận nhóm bền vững

- [x] Dùng [RunBudgetPort](../../src/work_management_ai/runtime/run_budget.py), giới hạn manifest và mức tối thiểu từ `_fits_investigation`. Trừ chi phí cha, số handoff, tool, segment, thời gian và giữ lại lượt tổng hợp cùng phần sửa lỗi theo chính sách. Kiểm tra trần token từng agent và giới hạn toàn run đang áp dụng. Không cấp toàn bộ số dư cho từng nhánh.
- [x] Tính mức tối thiểu từng nhánh trước rồi chia phần dư theo thứ tự ổn định tới trần từng agent. Cấp cả nhóm một lần dưới khóa ledger và lease PostgreSQL, dùng lại khóa allocation từ receipt. Không giữ giao dịch trong lúc gọi model. Nếu thiếu ngân sách hoặc mất lease, không có nhánh nào được khởi chạy.
- [x] Trước dispatch, lưu danh sách đầy đủ gồm ID nhóm, số phần tử, thứ tự, call ID, invocation ID, fingerprint tham số, phiên bản chính sách và allocation ID trong nhật ký có scope. Đối chiếu với `ToolBatchPosition`, checkpoint và payload hiện có. Chỉ thêm trường lưu bền nếu dữ liệu hiện tại không đủ khôi phục nhóm chưa chạy hết. Bảo đảm có thể đối soát khi tiến trình dừng giữa ghi nhóm và cấp ngân sách.
- [x] Mỗi nhánh sử dụng phần đã cấp đúng một lần. Khi hoàn tất, lỗi hoặc hủy, quyết toán theo thực dùng và hoàn phần dư. Nếu kết quả chưa rõ, đối soát receipt trước khi đóng hay chạy lại.

**Hoàn thành khi** test PostgreSQL với hai worker cạnh tranh, thiếu đúng một đơn vị, mất lease và crash giữa các bước chứng minh không cấp trùng, không vượt trần, không bỏ quên allocation.

**Kết quả ngày 29/12** — [Pipeline](../../src/work_management_ai/runtime/tool_pipeline.py) xác minh lại cả cặp Work trong `reserve_delegations` trước khi gọi [cổng ngân sách nhóm](../../src/work_management_ai/runtime/delegation_budget.py). [Dịch vụ sử dụng ngân sách](../../../backend/app/modules/assistant/application/session_usage_service.py) kiểm tra lease, khoảng thời gian đang hoạt động và phiên bản tool trong checkpoint. Một giao dịch ghi hai sự kiện `tool.requested`, hai khoản phí bàn giao và hai phần cấp cho nhánh. ID nhóm nằm trong `correlation_id` và `ToolBatchPosition`. Payload bổ sung số nhánh và ID cấp phát. Không cần đổi schema PostgreSQL.

[Cách chia ngân sách](../../../backend/app/modules/assistant/domain/session_usage.py) giữ một lượt tổng hợp và thêm một lượt sửa lỗi nếu đủ. Mỗi Work cần tối thiểu hai lượt model, một lượt đọc và một segment. Sau khi trừ hai lần gọi tool của cha, phần dư được chia lần lượt theo thứ tự gọi tới trần của từng nhánh. Ví dụ, với 12 lượt tool còn lại, mỗi Work được tối đa 5 lượt đọc. Sổ ngân sách hiện ghi nhận token thực dùng. Work 1.7.0 vẫn áp dụng trần token của manifest trong vòng lặp.

Khi gọi lại, hệ thống kiểm tra tham số, chính sách và handoff rồi trả phần cấp ban đầu với `replayed=True`. Mở khoảng thời gian của nhánh cần có biên nhận `tool.started` của worker hiện tại. `reconcile_group` chỉ hoàn phần dư sau khi có trạng thái cuối và các khoản sử dụng đã rõ. Hàm trả lại ID của các nhánh còn chờ đối soát. T3 dùng các biên nhận này để thực thi và khôi phục nhóm.

[Kiểm thử đơn vị](../../../backend/tests/test_investigation_allowances.py) kiểm tra sáu chiều ngân sách, thứ tự chia và giới hạn từng nhánh. [Kiểm thử PostgreSQL](../../../backend/tests/test_parallel_t2_integration.py) kiểm tra hai worker tranh cùng nhóm hoặc hai nhóm khác nhau, mất lease, lệch checkpoint, lỗi giữa giao dịch, tiếp quản sau commit và quyết toán theo biên nhận.

### T3 · Chạy đồng thời, tổng hợp và khôi phục

- [x] Tái sử dụng `TaskGroup` và giới hạn số nhánh trước khi tạo task. Cô lập ngân sách, context, bộ thu bằng chứng, session cơ sở dữ liệu và trạng thái tạm của từng specialist. Không dùng chung một `AsyncSession` giữa các coroutine. Chỉ khóa đoạn cập nhật nhật ký dùng chung.
- [x] Ghi kết quả ngay khi từng nhánh xong. Khi tất cả nhánh đã có trạng thái xác định, đưa kết quả về theo thứ tự gọi, giữ liên kết call ID, nguồn, phiên bản và tập bằng chứng riêng. Kiểm tra giới hạn lịch sử trước lượt tổng hợp. Không bỏ âm thầm bằng chứng của nhánh sau.
- [x] Lỗi cục bộ có thể phục hồi được biểu diễn bằng kết quả của nhánh để nhánh khác tiếp tục. Orchestrator được trả lời phần có bằng chứng và nêu khoảng trống. Nếu vi phạm quyền, mất lease, hết hạn toàn run hoặc bị hủy, dừng nhóm, chờ dọn dẹp và áp dụng kết quả dừng hiện có. Không nuốt lỗi hủy. Nếu bất ngờ có wait, không công bố thành công hay tự tiếp tục thao tác đó.
- [x] Sửa đường khôi phục để đọc đủ nhóm trước lần gọi model kế tiếp. Giữ nguyên nhánh hoàn tất sau khi revalidate, đối soát nhánh đang chạy, chỉ chạy phần còn thiếu khi hợp đồng cho phép. Không phát lại nhánh thành công. Test cả thứ tự hoàn tất đảo ngược và crash sau khi một nhánh đã ghi kết quả nhưng cha chưa observe.

**Hoàn thành khi** test dùng điểm đồng bộ chứng minh hai nhánh thật sự cùng chạy, tổng hợp ổn định và không phát sinh child run, chi phí hay bằng chứng trùng sau resume.

**Kết quả ngày 29/12** — [ToolPipeline](../../src/work_management_ai/runtime/tool_pipeline.py) dùng `asyncio.TaskGroup` cho đúng hai Work 1.7.0 đã khóa trên hai dự án khác nhau. Mỗi nhánh dùng phần ngân sách đã cấp, giữ riêng nguồn đọc tạm và ghi biên nhận ngay khi hoàn tất. Cờ nội bộ `parallel_work` mặc định tắt. Chưa đổi prompt hay mở Risk.

[Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py) đối soát cả nhóm khi khôi phục. Nhánh có kết quả được kiểm tra lại và dùng lại. Nếu chưa rõ chi phí hoặc kết quả, hệ thống giữ biên nhận để đối soát. [Lịch sử](../../src/work_management_ai/runtime/session_history.py) ghép kết quả theo thứ tự gọi và trả `HISTORY_LIMIT` nếu không thể giữ đủ bằng chứng sau khi thu gọn.

[Kiểm thử worker](../../../backend/tests/test_parallel_t3_worker.py) dùng PostgreSQL và model mô phỏng. Hai Work phải cùng tới điểm đồng bộ. B ghi trước A nhưng model nhận A rồi B, mỗi kết quả có đúng hai nguồn của dự án tương ứng. Các ca gián đoạn sau khi cấp ngân sách, sau một và sau cả hai kết quả đều kiểm tra số child run và chi phí. Có thêm ca lỗi cục bộ và tràn lịch sử. [Kiểm thử dừng nhóm](../../../backend/tests/test_parallel_t3_stops.py) bao gồm cờ tắt, hết hạn, từ chối quyền, yêu cầu chờ bất ngờ, hủy từ cha hoặc nhánh và timeout. Các ca này chưa đo mức giảm thời gian với model thật.

### T4 · Bật cho Work rồi mở rộng sang Risk

- [x] Chỉ khi T1–T3 đạt, cho Orchestrator biết tổ hợp và giới hạn đang khả dụng theo scope và ngân sách. Cập nhật prompt đã gắn phiên bản và test payload model. Không dựa vào `parallel_tool_calls` để thực thi chính sách vì [OpenRouter adapter](../../src/work_management_ai/model_gateway/openrouter.py) bỏ cờ này. Không thay recovery HTTP 400 trong cùng thí nghiệm.
- [x] Mở thử nghiệm hai Work trên hai dự án. Theo dõi tỷ lệ model chọn đúng nhóm và số nhánh thừa. Test cờ tắt, phiên bản cũ và model vẫn gửi nhiều lệnh khi bị tắt.
- [x] Trước khi bật Risk, xác minh [risk_tools.py](../../../backend/app/modules/assistant/adapters/risk_tools.py), bước bổ sung planning review, read scope và khả năng đối soát run đang chạy. Bổ sung test crash/replay cho đúng phiên bản Risk trước khi mở `supports_inline_goal_recovery`. Không chỉ thêm Risk vào danh sách.
- [x] Mở lần lượt Risk + Risk trên hai task và Work + Risk ở hai phạm vi độc lập. Với Work → Risk, chỉ mở nhóm sau khi Work đã hoàn tất nếu có nhiều task độc lập. Reporting, Planning, Assignment, draft và job có thể chờ cần đánh giá riêng.

**Hoàn thành khi** mỗi tổ hợp đạt điều kiện phát hành riêng. Nếu Risk chưa đạt, vẫn có thể giữ thử nghiệm Work độc lập.

**Kết quả ngày 29/12** — [Báo cáo T4](parallel-agent-t4.md) ghi lại thử nghiệm trên PostgreSQL và đánh giá định tuyến độc lập bằng Antigravity CLI. Đã triển khai ba mức thử nghiệm. Chưa đủ bằng chứng để phát hành mặc định.

### T5–T9 · Đo hiệu năng và kiểm tra lại sau tối ưu

Đã [đo đối chứng](parallel-agent-t5.md), [phân tích thời gian chờ](parallel-agent-t6.md), tối ưu [đối soát ngân sách](parallel-agent-t7.md) và [phạm vi Work](parallel-agent-t8.md). [Đo lại 160 lượt](parallel-agent-t9.md) cho thấy ba cặp độc lập giảm 4,0–6,7% trung vị thời gian worker với model mô phỏng. Giữ nguyên ngưỡng phát hành 20%.

### T10 · Kiểm toán khả năng chạy song song của từng chuyên gia

- [x] Đối chiếu quyền, phạm vi, ngân sách, khả năng khôi phục và tác động của 19 capability thuộc bảy phiên bản đã chọn.
- [x] Kiểm tra đủ 49 cặp có thứ tự tại bước xác minh trước khi thực thi, bao gồm cả hai vị trí của mỗi chuyên gia và các cặp cùng loại.
- [x] Ghi [kết quả, giới hạn và điều kiện cho T11–T15](parallel-agent-t10.md). Chưa mở thêm cặp hoặc thay đổi cấu hình.

### T11 · Ràng buộc thao tác đọc theo phiên bản

- [x] [ParallelRead](../../src/work_management_ai/runtime/contracts.py) suy ra quyền từ tham chiếu đã khóa, phiên bản chuyên gia, tổ chức và ngân sách không có handoff con. Không thêm trường vào dữ liệu lưu hoặc cho model tự khai quyền. Work được đọc trong dự án, Risk chỉ giải thích một task.
- [x] Dùng cùng [bảng cặp](../../src/work_management_ai/runtime/delegation_budget.py) khi lọc phiên bản trước khi đề xuất, xác minh, giữ ngân sách và khôi phục. Adapter kiểm tra phiên bản tool khi có khóa. Vẫn xác minh quan hệ task và dự án tại backend.
- [x] Kiểm tra phiên bản sai, khóa kép, bí danh, ngân sách thiếu và [thu hồi quyền sau khi một nhánh kết thúc](../../../backend/tests/test_parallel_t2_integration.py). Dùng PostgreSQL riêng ở migration 0065 cho T2–T4. Giữ nguyên ba kiểu cặp T4 và cấu hình mặc định.

### T12 · Thử nghiệm độc lập với Retrieve và kiểm tra Assignment

- [x] [Chạy đồng thời hai harness](../../tests/test_parallel_t12.py) với cùng actor, một dự án giả lập và một lượt công khai riêng. Đồng bộ tại lần đọc đầu. Kiểm tra truy vấn, cách ly tên và ID dự án, nguồn chứa chỉ dẫn giả và thu hồi nguồn. [Kiểm thử PostgreSQL](../../../backend/tests/test_retrieve_specialist_worker_integration.py) kiểm tra gián đoạn và đối soát Retrieve chạy đơn.
- [x] Với `assignment.analyze_workload`, chỉ gọi `assignment.read_workload@1` cho ID dự án đã chọn. Đối chiếu fingerprint của kết quả và kiểm tra lại từ dữ liệu hiện hành. [Kiểm thử 101 thành viên](../../../backend/tests/test_parallel_t12_workload.py) dùng hai trang và một lần đọc tải mỗi ngày bắt đầu tuần. Thiếu trang, trùng hoặc thiếu dòng, quá 100 tuần hoặc 10.000 dòng đều trả `WORKLOAD_INCOMPLETE`, không công bố số liệu một phần.
- [ ] Chưa nhận cặp mới trong worker. Hai lượt độc lập không chứng minh quyền gửi một phần của cùng lượt có dữ liệu riêng ra web. Cần ràng buộc chủ đề công khai đã duyệt và đối soát khoản cấp Retrieve của nhóm khi phục hồi. Assignment vẫn có thể chọn hành động ghi ở bước tiếp nhận mục tiêu. Cần ràng buộc thao tác trước khi bước đó chạy.

### T13–T14 · Kiểm tra thao tác và giới hạn nhóm

- [x] [Planning 2.5](../../src/work_management_ai/agents/planning/tests/test_adaptive_harness.py) giải thích đúng phiên bản. Khi đã ràng buộc thao tác đọc, không gọi model chọn lại hành động. Ngân sách một tool không cho mở tra cứu web.
- [x] [Reporting](../../src/work_management_ai/agents/reporting/tests/test_harness.py) từ chối ghép truy vấn bản chụp với lệnh lập báo cáo. Xác minh ID, dự án, kỳ, múi giờ và quyền trước khi trả thẻ. Kiểm tra bản nháp Daily Update bị từ chối ở cả hai vị trí trong [ma trận](../../../backend/tests/test_parallel_t10_audit.py).
- [ ] T14 chưa đủ điều kiện mở rộng. Chưa có cặp mới qua khôi phục và đối soát chi phí. [Giữ kiểm thử chặn ba nhánh](../../tests/runtime/test_parallel_delegation.py) trước xác minh dữ liệu và giữ ngân sách.

[T15 · Đo lại 160 lượt](parallel-agent-t15.md) cho ba kiểu cặp hiện có và luồng phụ thuộc. Giảm trung vị 2,4–4,9% với model mô phỏng, chưa đạt ngưỡng 20%.

### T16 · Đo với độ trễ model có kiểm soát

- [x] [Đo 480 lượt](parallel-agent-t16.md) ở 0, 500 và 1.500 ms mỗi lần gọi. Tách thời gian model, SQL, xác minh, chuyên gia và điều phối. Đối chiếu thứ tự các nhánh và số lần chạy job trong PostgreSQL.
- [x] Giữ mặc định tuần tự. Ba kiểu cặp độc lập đều bớt một lần gọi Orchestrator. Chỉ Risk + Risk có thêm hai lần gọi model chồng thời gian. Mức giảm trung vị tốt nhất là 18,3%, dưới ngưỡng 20% ngay cả trong phạm vi worker. Chưa đo chi phí thực và độ trễ toàn hội thoại.

## Kiểm thử và phát hành

| Lớp | Nơi đặt test | Ca bắt buộc |
|---|---|---|
| Orchestrator | `ai/src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py` | Chọn đúng nhóm, cờ tắt, gọi đơn, nhóm trộn, giới hạn, kết quả đảo thứ tự, nhánh lỗi và tổng hợp |
| Runtime | `ai/tests/runtime/test_delegate_agent_v2.py`, `test_tool_pipeline.py`, `test_tool_loop_budget.py` | Đích trùng qua hai ID, dữ liệu bị thu hồi, prompt injection trong bằng chứng, ngân sách biên, hủy |
| PostgreSQL | `backend/tests/test_orchestrator_{usage,delegation,recovery,session_log,isolation}_integration.py` | Tranh chấp, fencing, crash sau từng bước, phân tách tenant và idempotency |
| Worker | `backend/tests/test_orchestrator_tool_loop_worker_integration.py` | Hai nhánh thật, partial result, resume, kiểm tra lịch sử, không ghi nghiệp vụ |

Các lệnh theo Makefile hiện có, chạy từ gốc repo. Cấu hình bộ integration trỏ tới PostgreSQL thử nghiệm riêng trước khi chạy.

```bash
make -C ai check
make -C backend test
make -C backend test-integration
```

**Ngưỡng đề xuất để quyết định mở rộng**, chưa phải kết quả đo.

1. Chạy đối chứng bật/tắt trên cùng build, xen kẽ ít nhất 20 lượt mỗi chế độ cho từng tổ hợp độc lập và ca Sao Mai phụ thuộc. Cố định model, endpoint, múi giờ, snapshot ban đầu và ngân sách. Dùng hội thoại mới, không loại lượt lỗi. Ghép dữ liệu bằng run ID và invocation ID thay vì thứ tự worker.
2. Không có truy cập sai quyền, thay đổi nghiệp vụ, thực thi trùng, vượt ngân sách hoặc mất kết quả đã ghi. Mọi ca phụ thuộc phải giữ thứ tự bắt buộc. Không coi `ANSWERED` là đủ nếu sai đích, thiếu nguồn hoặc bỏ qua độ mới.
3. Với nhóm độc lập, mục tiêu đạt đúng ít nhất 19/20 và không thấp hơn đối chứng, giảm trung vị thời gian toàn lượt ít nhất 20%, chi phí trung bình mỗi lượt tăng tối đa 10%. Báo cáo thêm p95, token, số handoff, retry, HTTP 400 và tỷ lệ kết quả một phần. Ca phụ thuộc phải không giảm chất lượng. Nếu mẫu dao động lớn, tăng số lượt trước khi kết luận.
4. Bật theo từng phiên bản và phạm vi thử nghiệm. Khi có lỗi an toàn, tắt nhận nhóm mới ngay. Giữ khả năng đọc nhật ký cũ và đối soát nhóm đang chạy theo phiên bản đã lưu, kiểm tra lại quyền hiện tại. Không phát lại cả nhóm khi tắt cờ.

## H29 · Giữ nhiều việc được hỏi đích danh sau T4

Đã hoàn thành độc lập với việc mở rộng số nhánh. Xem [kết quả H29](work-h29-focus.md).

[H28](work-h28-focus.md) hỗ trợ một tên việc. Trên dự án giả lập có 20/24 việc đã xong, khi hỏi đồng thời “Dựng màn hình quét mã QR” và “Chốt quy tắc ghi nhận giao dịch”, chỉ việc thứ hai còn trong 12 dòng nếu được chọn làm trọng tâm.

- [x] Đo lại đối chứng H28. Cho model truyền danh sách tên có giới hạn qua hợp đồng có cấu trúc, tương thích với yêu cầu một tên.
- [x] Xác minh từng tên trên danh sách đã cấp quyền. Phân biệt trùng tên, không khớp và dữ liệu chưa đủ. Kiểm tra lại quyền trước khi trả kết quả.
- [x] Giữ tham chiếu bắt buộc, bằng chứng đã xác minh cho các việc được hỏi và số đếm toàn dự án. Nêu rõ phần thiếu nếu không đủ chỗ. Không tăng ngân sách hay số lượt gọi model.
- [x] Kiểm thử nhiều trạng thái, tên lặp, tên trùng, quyền bị thu hồi và hai giới hạn thu gọn. Đối chiếu kết quả trên dữ liệu giả lập bằng Gemini Helium Low.

**Hoàn thành khi** cả hai việc trong ca đối chứng đều giữ đúng tên, trạng thái và tham chiếu trong 12 dòng, số đếm vẫn là 20/24, và không có khẳng định thiếu bằng chứng cho các tên còn lại.
