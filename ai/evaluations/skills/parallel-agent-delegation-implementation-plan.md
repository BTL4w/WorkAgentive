# Kế hoạch triển khai nhiều chuyên gia chạy song song

29/12/2026 · T23 và T27 đã xong. T28 đã đo Helium Low độc lập, thử chế độ B trên UI và có [đối chứng A/B/C qua OpenRouter](parallel-agent-t35.md). Mẫu còn nhỏ và có lỗi ở ca phụ thuộc. Ứng dụng mặc định chạy tuần tự.

**Cập nhật T29–T35**. Đã tái hiện và sửa lỗi mất bằng chứng khi thu gọn, kiểm thử timeout và sửa đầu ra, đo hàng đợi trước và sau khi bảo vệ thứ tự trong hội thoại. Xem [báo cáo, giới hạn và lệnh tái hiện](parallel-agent-t29-t35.md). Đã đo từ API đến khi worker hoàn tất. Còn thiếu thời gian hiển thị trên UI và kiểm tra cạnh tranh dưới tải.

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

## P0 · Đo và giảm chi phí database

[Khảo sát DeepSeek Harness, OpenClaw và LangGraph](../../../docs/research/2026-12-29-agentive-harness-comparison.md) đối chiếu [biên nhận T16](parallel-agent-t16.jsonl). Khi bật song song, 162/180 cặp độc lập giảm số lệnh nhưng tăng thời gian tính cho SQL. Chưa xác định được phần tăng do chờ khóa, máy chủ hay phía ứng dụng. T17 phải đi trước. Với T18–T20 và T22, chỉ sửa khi có số liệu, đo lại từng thay đổi riêng và ghi lý do nếu bỏ qua.

### T17 · Xác định nguyên nhân tăng thời gian SQL

- [x] Mở rộng [bộ đo](../../../backend/tests/parallel_profile.py) theo run, nhánh, giai đoạn, giao dịch và mẫu SQL. Đếm lần gọi, số dòng, lần đọc lặp. Tách thời gian cursor, chờ pool, chờ và giữ khóa, độ trễ vòng lặp sự kiện. Không lưu giá trị tham số, prompt hoặc nội dung bằng chứng.
- [x] Dùng hai chế độ hiện có của [T16](../../../backend/tests/parallel_t16.py). Đo Work + Risk ở 0 ms và Risk + Risk ở 1.500 ms trước, tách một worker với sáu tiến trình. Đảo thứ tự bật/tắt, đo cả chi phí truy vết và thời gian chờ nhận job.
- [x] Công bố biên nhận, cách chạy lại và bảng xếp hạng chi phí theo đường thực thi. Kiểm tra kế hoạch truy vấn đắt trên dữ liệu thử. Phân biệt tranh chấp trong một run với tranh chấp giữa worker trước khi chọn thay đổi.

[Kết quả T17 trên 36 lượt](parallel-agent-t17.md). Đã thấy chờ khóa ngay cả khi một worker chạy hai nhánh.

**Mục tiêu kỹ thuật tạm thời** cho Work + Risk khi bật ở 0 ms là giảm 30% số lệnh và thời gian SQL so với khoảng 4.195 lệnh và 5.027 ms trung bình ở T16. Phấn đấu giảm 50% thời gian chờ khóa job nếu T17 đo được mức nền đáng kể. Hiệu chỉnh theo T17 và luôn đối chiếu thời gian toàn lượt.

[Thay đổi, kiểm thử và số liệu từng bước T18–T22](parallel-agent-t18-t22.md). Chưa xác nhận giảm thời gian giữ khóa ổn định.

### T18 · Xác minh quyền và bằng chứng

- [x] Đo các lần [assert_refs](../../../backend/app/modules/assistant/adapters/candidate_access.py) kiểm tra lặp trong cùng phạm vi. Thử gom đọc tại dịch vụ sở hữu hoặc chỉ lấy metadata khi đủ để xác minh.
- [x] Kiểm tra cùng ID khác phiên bản, fingerprint thay đổi, khác tổ chức, thu hồi quyền giữa hai nhánh và khi tiếp tục. Không dùng lại quyết định cấp quyền qua các thời điểm này.

### T19 · Rút ngắn giao dịch giữ khóa

- [x] Xếp hạng giao dịch giữ khóa job và trạng thái phiên. Đưa chuẩn bị dữ liệu thuần túy ra ngoài khóa khi an toàn. Giữ thứ tự khóa, kiểm tra lease và sequence trước khi ghi.
- [x] Đo lại thời gian chờ và giữ khóa. Thử deadlock, hết lease trong lúc chờ và worker khác tiếp quản.

### T20 · Giảm chi phí đọc sổ ngân sách

- [x] Đo [remaining, reserve và reconcile_group](../../../backend/app/modules/assistant/application/session_usage_service.py) theo kích thước sổ. Nếu cần, thử tổng hợp trong cùng giao dịch và so khớp với cách đọc đầy đủ.
- [x] Kiểm tra đặt trước đồng thời, quyết toán lặp, đóng sớm và nhánh dùng quá hạn mức. Giữ kết quả tối ưu quyết toán của [T7](parallel-agent-t7.md).

## P1 · Lựa chọn cách thực thi

### T21 · Thử gộp quyết định và chạy lần lượt

- [x] Bổ sung chế độ B trong bộ đo trước. Sau khi [pipeline](../../src/work_management_ai/runtime/tool_pipeline.py) chấp nhận và cấp ngân sách cho cùng một cặp như C, thực thi từng nhánh theo thứ tự. Không giữ khóa database để ép tuần tự.
- [x] Giữ nguyên hợp đồng, quyền, biên nhận, giới hạn và thứ tự kết quả đưa về model. Kiểm thử hủy, lỗi một phần, dừng trước nhánh sau, đối soát khoản chưa dùng và tiếp tục sau gián đoạn.

### T22 · Giảm số lần ghi nhật ký

- [x] Dùng số liệu T17 để phân loại sự kiện hiển thị và bản ghi cần cho phục hồi. Thử gộp thao tác tương thích trong cùng giao dịch. Đo số lần trao đổi với database và p95 worker.
- [x] Không trì hoãn biên nhận, giữ chỗ, audit hoặc checkpoint bắt buộc. Kiểm tra thứ tự nhật ký, phát lại và gián đoạn trước hoặc sau commit.

### T23 · So sánh ba chế độ thực thi

| Chế độ | Quyết định của Orchestrator cho cặp độc lập | Thực thi |
|---|---|---|
| A | Hai quyết định riêng | Tuần tự |
| B | Một quyết định cho cả cặp | Tuần tự |
| C | Một quyết định cho cả cặp | Song song |

- [x] Chạy Work + Work, Work + Risk, Risk + Risk và ca phụ thuộc ở 0, 500 và 1.500 ms. Ca phụ thuộc luôn giữ thứ tự ở cả ba cấu hình. Tối thiểu 3 × 4 × 3 × 20 = 720 lượt mỗi cấu hình tải. Đảo thứ tự cân bằng và giữ mọi lượt lỗi.
- [x] Cố định đầu vào và ngân sách. B/C dùng cùng prompt và số lần gọi model mô phỏng. So A với B để đo lợi ích gộp quyết định kèm chi phí quản lý nhóm, B với C để đo riêng tác động chạy đồng thời. Báo p50, p95, SQL, khóa, độ đúng và số lần gọi theo thao tác.
- [x] Ghi quyết định cho từng loại cặp. Nếu không có lợi ích đáng tin cậy, giữ mặc định tuần tự. Dựa trên kết quả để quyết định có cần P2.

## P2 · Kiểm soát tải và mở rộng có điều kiện

[Kết quả T23 và quyết định T24–T26](parallel-agent-t23.md). Tạm hoãn các nhánh có điều kiện bên dưới. Chưa chứng minh nghẽn giữa các tenant, lợi ích của bộ chọn động hoặc mức giảm 20% cho hai nhánh.

### T24 · Giới hạn số nhóm hoạt động theo tổ chức

- [ ] Chỉ thử khi có bằng chứng nghẽn do nhiều run. Đo thông lượng, độ trễ hàng đợi và ảnh hưởng giữa các tổ chức khi tăng worker. Thử hạn mức dùng chung giữa các worker, kể cả khi worker chết hoặc mất lease.

### T25 · Chọn cách thực thi theo tài nguyên

- [ ] Nếu T23 cho thấy khác biệt ổn định, dùng thông tin capability, quan hệ phụ thuộc và tải đã đo để chọn cách chạy trong runtime. Giữ tuần tự khi thiếu căn cứ. Không phân tích từ khóa người dùng hoặc thêm model chọn lịch.
- [ ] So với chiến lược cố định tốt nhất ở từng mức tải. Bỏ cơ chế chọn động nếu không cải thiện kết quả.

### T26 · Đánh giá thêm chuyên gia và nhánh thứ ba

- [ ] Chỉ thử riêng sau khi T23–T25 chứng minh đủ điều kiện mở rộng. Đánh giá Assignment và Retrieve theo [kiểm toán T10](parallel-agent-t10.md). Kiểm tra từng cặp mới trước khi xét ba nhánh.
- [ ] Kiểm tra cách ly nguồn, ngân sách tổng và từng nhánh, kết quả một phần, hủy, phục hồi và chi phí tổng hợp. Giữ giới hạn hai nhánh trong ứng dụng đến khi qua T27–T28.

## P3 · Kiểm tra bắt buộc trước phát hành

Kiểm thử an toàn ngay ở từng thay đổi. Nếu bỏ qua P2, vẫn thực hiện T27–T28 cho mọi cấu hình đề nghị phát hành.

### T27 · Kiểm thử lỗi và phục hồi

- [x] Mở rộng [kiểm thử phục hồi](../../../backend/tests/test_parallel_t2_integration.py) với worker dừng sau nhánh đầu, mất xác nhận sau commit, timeout, mất kết nối database, quyền bị thu hồi, hai worker tiếp quản và tắt cờ giữa lượt.
- [x] Xác nhận không chạy lại nhánh đã hoàn thành, không dùng nguồn hết quyền, không mất kết quả và không quyết toán hai lần. Đối soát tác động chưa rõ trước khi thử lại.

[T27](parallel-agent-t23.md#t27--phục-hồi) đã kiểm tra gián đoạn kết nối thật trong giao dịch thử, tiếp quản và đối soát từng nhánh.

### T28 · Đối chứng cuối và quyết định phát hành

- [x] [Đối chiếu T16 và ma trận cùng build](parallel-agent-t23.md) bằng 720 lượt T23, gồm cả hai cấu hình cũ A/C.
- [x] [Đánh giá độc lập bằng Helium Low](parallel-agent-t28.md) trên dữ liệu giả lập. Khi bật, chọn đúng 60/60 cặp độc lập. Khi tắt, 21/60 lượt chọn đúng một lệnh. Hai bài Sao Mai kiểm tra chọn Work và tái sử dụng bằng chứng riêng biệt. 80/80 câu trả lời khớp trường dữ liệu, vẫn có lỗi diễn đạt.
- [x] Thử trên UI với gateway thật ở chế độ B. Ghi nhận cả câu trả lời thiếu và lượt thất bại bên dưới. Chỉ Work + Work trong năm ca này có bàn giao theo nhóm.
- [x] [Đo thử A/B/C qua gateway ứng dụng với OpenRouter](parallel-agent-t35.md), ghi nhận chi phí từng lượt. Thời gian CLI chỉ áp dụng cho từng bài độc lập.
- [ ] Đạt cỡ mẫu phát hành cho từng tổ hợp độc lập và Sao Mai phụ thuộc. Đối chiếu cả chất lượng, chi phí và thời gian.
- [x] Áp dụng [ngưỡng phát hành](#kiểm-thử-và-phát-hành) cho từng capability. Ghi quyết định bật hoặc giữ tuần tự theo tổ chức, cách tắt và cách xử lý nhóm đang chạy.

## T29–T35 · Độ tin cậy và thời gian chờ trên UI

[Kết quả kiểm thử và số liệu gốc](parallel-agent-t29-t35.md) phân biệt các ca dùng quyết định lập sẵn, phát lại dữ liệu đã lưu, review độc lập và phép đo qua provider.

### Mốc đối chiếu ngày 29/12/2026

UI localhost, tổ chức demo, vai trò Manager, Orchestrator v24, Work 1.7, Risk 1.2, DeepSeek V4.1 Flash 1214 qua OpenRouter `morph/fp8`. Chế độ B cho phép đề xuất một cặp và thực thi lần lượt. Bảng dùng tiền tố run ID của năm lượt người dùng báo cáo. Cột chờ tính từ khi tạo lượt đến khi bắt đầu run, gồm cả thời gian trước khi worker nhận việc. Cột chạy tính từ lúc bắt đầu đến lúc kết thúc run. Đơn vị là giây, làm tròn riêng từng cột.

| Ca | Run | Chờ | Chạy | Kết quả đối chiếu với PostgreSQL |
|---|---|---:|---:|---|
| 1. Mây Support và Lighthouse Analytics | `b84af088` | 52,9 | 57,7 | Đạt. Hai Work cùng nhóm. Hoàn thành 4/10 và 2/10, quá hạn 6 và 8. |
| 2. Sandbox ngân hàng, Work → Risk | `e2fe95a2` | 0,6 | 72,4 | Một phần. Điểm 78, HIGH, READY cho task v2. Câu trả lời chỉ nêu 2/6 việc hạ nguồn. |
| 3. Rà soát Sao Mai Checkout | `76e0f58f` | 1,3 | 74,8 | Một phần. Đúng 10 việc, 11 quan hệ, 2 blocker. Suy ra thời điểm ngừng làm từ hạn và khẳng định ngân hàng chưa phản hồi khi chỉ biết chưa có lịch cấp mã. |
| 4. Hỏi tiếp ca 3 về ưu tiên số 1 trễ thêm 5 ngày | `7dc24f65` | 1,4 | 146,6 | Thất bại. Nhận đúng task, Work hết thời gian, hai lần tổng hợp bị từ chối. |
| 5. Phoenix Quantum 2099 | `8a93adde` | 43,9 | 9,0 | Đạt. Báo không tìm thấy trong phạm vi truy cập, không bịa dữ liệu. |

Trong mẫu này có 4/5 lượt `ANSWERED`, chỉ 2/5 đạt đủ yêu cầu. Lượt so sánh trước đó (`8150c4fe`) trùng thời gian chờ của ca 1. Ca 5 chờ trong khi ca 4 chạy. Giữ cả lượt gửi gần nhau khi đo tải. Mẫu này chưa đủ để kết luận về p95, tranh chấp giữa các tổ chức hay lợi ích của C.

### P0 · Khôi phục câu trả lời cho ca 4

**T29 · Tái hiện hai lỗi độc lập trước khi sửa.** Work tìm đúng “Kích hoạt sandbox ngân hàng”. Cả bảy lượt đọc thành công, gồm hai trang đồ thị và hai trang gọi lại bằng chứng. Đồng hồ ngân sách ghi 90.072 ms trên giới hạn 90.000 ms. Work dừng với `SPECIALIST_TIMEOUT` và bàn giao thất bại với `WORK_MANUAL_READ_FALLBACK`. Orchestrator tìm lại dự án rồi nhận HTTP 200 nhưng kiểm tra `final_schema` thất bại ở bước 4 và lần sửa duy nhất ở bước 5. Run kết thúc với `MODEL_INVALID_OUTPUT`. Chưa xác định được quy tắc kiểm tra nào bị vi phạm.

- [x] Dựng fixture hai lượt trong cùng hội thoại bằng dữ liệu giả lập cố định theo ngày trên. Đổi thứ tự ưu tiên ở một biến thể, thêm trường hợp tên trùng và quyền bị thu hồi giữa hai lượt. Chấm theo ID đã xác minh, không suy ra đích từ số thứ tự task.
- [ ] Dùng đồng hồ kiểm soát được và gateway giả để tách ba ca gồm Work hết giờ với đầu ra cuối hợp lệ, Work thành công với đầu ra cuối sai, và hai lỗi nối tiếp. Đối chiếu run, child, invocation, thời gian còn lại, số trang, số bằng chứng mới và lý do dừng. Chỉ ghi mã lỗi an toàn, không lưu prompt hoặc câu trả lời thô vào log.

**T30 · Dừng điều tra Work đúng lúc.** Xử lý tại [WorkInvestigation](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) và [SpecialistToolLoop](../../src/work_management_ai/runtime/specialist_tool_loop.py).

- [x] Xác định phạm vi từ yêu cầu có cấu trúc, đích, hướng, độ sâu và các trang đã đọc. Tách trang mới hợp lệ không thêm đỉnh khỏi việc lặp lại cùng phạm vi không tiến triển. Kiểm tra thông tin nào còn thiếu sau từng lượt đọc và trước khi yêu cầu thêm model.
- [x] Dành thời gian cho xác minh và tổng hợp trong ngân sách hiện có. Kiểm thử đồ thị phân nhánh, hội tụ, thiếu trang, giới hạn độ sâu và truy vấn lặp. Đạt khi ca đầy đủ kết thúc trước hạn với đúng tập đích, ca bị giới hạn nêu rõ phần thiếu và không lặp vô ích.

**T31 · Giữ phần có thể xác minh khi sắp hết giờ.**

- [x] Kiểm tra đường `fallback`, `_finish_records` và `WORK_VERIFIED_EVIDENCE_ONLY` hiện có. Thử trả phần đã xác minh trước hạn, kèm phạm vi và dữ liệu thiếu. Khi đã hết hạn chỉ dùng kết quả đã ghi hợp lệ mà Orchestrator còn quyền và ngân sách kiểm tra. Không nâng quan sát thô thành kết quả hoàn thành.
- [ ] Kiểm thử timeout trước lần đọc đầu, giữa hai trang, trong xác minh và sau khi ghi kết quả. Với dữ liệu cũ, sai tổ chức, quyền bị thu hồi, hủy hoặc mất lease, chặn sử dụng bằng chứng không còn hợp lệ. Đối soát khi tiếp quản, không chạy lại phần đã hoàn tất hay tính phí hai lần.

**T32 · Chẩn đoán và sửa lỗi tổng hợp.** Có thể làm sau T29 song song với T30–T31.

- [x] Phân loại tại [gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py) và [hợp đồng đầu ra](../../src/work_management_ai/agents/orchestrator/tool_loop_contracts.py) bằng mã quy tắc đã lọc. Tách phản hồi rỗng, vượt giới hạn, sai cấu trúc và lỗi provider. Chỉ sửa nguyên nhân tái hiện được.
- [x] Kiểm tra [Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py) ở bước chỉ tổng hợp. Một lần sửa hợp lệ phải trả lời được mà không gọi lại chuyên gia. Nếu vẫn sai, giữ kiểm tra đầu ra, không hiển thị nội dung bị từ chối. Khi không còn bằng chứng dùng được, nêu giới hạn và cách tiếp tục an toàn.

**Tiêu chí chung T29–T32.** Với dữ liệu đầy đủ, câu hỏi tiếp theo phải trả đúng 1 việc trực tiếp và 5 việc gián tiếp, mỗi việc đúng một lần. Không khẳng định mọi việc trễ đúng 5 ngày khi chưa có thời lượng còn lại và khoảng dự phòng. Với dữ liệu một phần chỉ báo những quan hệ đã xác minh. Không tăng trần gọi model, tool hay thời gian để vượt bài kiểm tra.

| Quan hệ từ Kích hoạt sandbox ngân hàng | Việc cần tìm trong fixture |
|---|---|
| Trực tiếp | Tích hợp callback thanh toán |
| Gián tiếp qua callback | Kiểm thử giao dịch QR đầu cuối, Xuất bảng đối soát theo ngày |
| Gián tiếp qua đối soát | Hiển thị lịch sử thanh toán cho thu ngân |
| Hội tụ hai nhánh và bước sau nghiệm thu | Nghiệm thu thanh toán QR, Triển khai thử tại 5 cửa hàng |

### P0 · Giảm thời gian chờ giữa hội thoại

**T33 · Đo đồng thời ở cấp worker.** Thử độc lập với T30–T32. Giữ chế độ B trong từng run.

- [x] Đo 20 lần cho mỗi cấu hình bằng handler giả lập và PostgreSQL. Chặn lượt hỏi tiếp vượt lượt trước đang bị khóa, đang chạy hoặc chờ thử lại.
- [ ] So sánh một và hai worker có ID riêng trên cùng PostgreSQL thử nghiệm trước khi thay đổi [vòng xử lý](../../../backend/app/worker.py). Gửi một lượt dài và một lượt ngắn ở hai hội thoại, đảo thứ tự, lặp với cùng và khác tổ chức. Đo riêng thời điểm tạo, nhận job, bắt đầu run, hoàn tất và hiển thị. Kiểm tra thêm thời gian chờ khóa, giới hạn provider và pool kết nối.
- [ ] Đạt khi lượt ngắn độc lập có thể kết thúc trước lượt dài trong bài đo có kiểm soát, p95 chờ giảm qua các lần lặp và thứ tự cùng hội thoại được giữ. Kiểm tra [lease và quyết toán](../../../backend/app/modules/assistant/application/job_service.py), worker chết, nhận lại job, không công bố trùng và không bỏ đói tổ chức khác. Chỉ cân nhắc T24 nếu đo được cạnh tranh giữa các tổ chức.

### P1 · Chất lượng và chi phí toàn lượt

**T34 · Kiểm tra độ phủ và nhận định trong ca 2–3.**

- [x] So sánh ID qua từng lớp đọc đồ thị, [thu gọn bằng chứng](../../src/work_management_ai/agents/orchestrator/work_projection.py), bản nháp và [review](../../src/work_management_ai/agents/orchestrator/work_review.py) để xác định nơi mất bốn việc. Chấm đủ đích và đường đi theo dữ liệu nguồn. Phân biệt chưa đọc, không có điểm khả dụng, READY và STALE theo từng phiên bản.
- [x] Kiểm tra câu trả lời sau review. Không dùng hạn làm ngày hoàn thành hay thời điểm ngừng làm, không suy ra nguyên nhân từ cạnh phụ thuộc, không đánh đồng thiếu lịch hẹn với thiếu phản hồi. Chấm số liệu bằng kiểm thử xác định, rà soát riêng các nhận định và khuyến nghị.

**T35 · Đo lại và cập nhật quyết định T28.**

- [x] Tổng hợp thời gian và token đã quyết toán của cả năm lượt gốc, giữ ca thất bại và đối chiếu lại dữ liệu thu gọn. Chạy A/B/C bằng transport giả lập qua gateway.
- [ ] Chạy lại năm ca trước và sau từng thay đổi trên cùng bộ dữ liệu, giữ ca 3–4 trong cùng hội thoại mới cho mỗi lần lặp. Đo riêng chi phí tìm lại dự án, lượt đọc không thêm bằng chứng, sửa đầu ra và review. Chỉ loại bước thừa khi không làm giảm độ phủ hay bỏ xác minh.
- [x] [Báo cáo T35](parallel-agent-t35.md) ghi số lượt đúng, thiếu, thất bại, p50/p95 chờ và chạy, thời gian toàn lượt, token và chi phí. Giữ lỗi và ghi rõ khoản chưa đo được. Theo [ngưỡng phát hành T28](#kiểm-thử-và-phát-hành), giữ mặc định tuần tự.

[Kế hoạch T36–T42](parallel-agent-recovery-implementation-plan.md) tiếp nối T35 với các ca review thiếu lệnh kết thúc, Work trả lệnh lỗi liên tiếp và đồ thị chưa đủ độ sâu. [Khảo sát cơ chế phục hồi](parallel-agent-recovery-research.md) ghi kết quả đối chiếu OpenClaw, DeepSeek Harness và Claude Code cùng ba phép thử cục bộ.

## Kiểm thử và phát hành

| Lớp | Nơi đặt test | Ca bắt buộc |
|---|---|---|
| Orchestrator | `ai/src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py` | Chọn đúng nhóm, cờ tắt, gọi đơn, nhóm trộn, giới hạn, kết quả đảo thứ tự, nhánh lỗi và tổng hợp |
| Runtime | `ai/tests/runtime/test_delegate_agent_v2.py`, `test_tool_pipeline.py`, `test_tool_loop_budget.py` | Đích trùng qua hai ID, dữ liệu bị thu hồi, prompt injection trong bằng chứng, ngân sách biên, hủy |
| PostgreSQL | `backend/tests/test_orchestrator_{usage,delegation,recovery,session_log,isolation}_integration.py` | Tranh chấp, fencing, crash sau từng bước, phân tách tenant và idempotency |
| Worker | `backend/tests/test_orchestrator_tool_loop_worker_integration.py` | Hai nhánh thật, partial result, resume, kiểm tra lịch sử, không ghi nghiệp vụ |
| Work và timeout | `ai/tests/test_work_live.py`, `ai/tests/test_parallel_t34.py`, `ai/src/work_management_ai/agents/work_intelligence/tests/test_harness.py`, `ai/tests/runtime/test_specialist_tool_loop.py` | Phân trang, không tiến triển, hết hạn và xác minh phần đọc được |
| Tổng hợp | `ai/tests/test_openai_tool_gateway.py`, `ai/src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py` | Đầu ra sai, sửa có giới hạn, không phát lại lệnh, không rò rỉ bản nháp |
| Hàng đợi | `backend/tests/test_parallel_t33_queue.py`, `backend/tests/test_assistant_job_service.py`, `backend/tests/test_assistant_worker_integration.py` | Hai hội thoại, thứ tự trong một hội thoại, mất lease và tiếp quản |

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
