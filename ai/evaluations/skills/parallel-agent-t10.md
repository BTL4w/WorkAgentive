# T10 · Khả năng chạy song song của bảy chuyên gia

Ngày 29/12/2026, kiểm toán mã tại `1473e0a` trên `main`. **Chỉ Work và Risk có thể tham gia nhóm hai nhánh trong thử nghiệm hiện tại.** Retrieve là ứng viên chỉ đọc gần nhất. Assignment, Planning và Reporting cần tách quyền theo thao tác. Daily Update hiện chỉ có bước chuẩn bị bản nháp.

T10 bổ sung kiểm thử và tài liệu. Giữ mặc định tuần tự, tối đa một nhóm hai nhánh mỗi run khi đủ điều kiện [T4](parallel-agent-t4.md). [T9](parallel-agent-t9.md) đo ba kiểu cặp độc lập với model mô phỏng, giảm 4,0–6,7% trung vị thời gian worker so với ngưỡng phát hành 20%. Chưa có số đo song song cho năm chuyên gia còn lại.

## Kết quả kiểm tra 49 cặp

Hàng là lời gọi thứ nhất, cột là lời gọi thứ hai. Dấu ✓ nghĩa là qua bước kiểm tra nhóm của adapter AI với hai đích phân biệt, đủ cờ thử nghiệm và các giả định bên dưới. Dấu × nghĩa là cả nhóm bị từ chối với `TOOL_BATCH_REQUIRES_READS` trước khi gọi chuyên gia.

| Lời gọi | Work | Risk | Retrieve | Assignment | Planning | Reporting | Daily Update |
|---|---|---|---|---|---|---|---|
| Work | ✓ | ✓ | × | × | × | × | × |
| Risk | ✓ | ✓ | × | × | × | × | × |
| Retrieve | × | × | × | × | × | × | × |
| Assignment | × | × | × | × | × | × | × |
| Planning | × | × | × | × | × | × | × |
| Reporting | × | × | × | × | × | × | × |
| Daily Update | × | × | × | × | × | × | × |

[Kiểm thử T10](../../../backend/tests/test_parallel_t10_audit.py) dùng [registry của worker](../../../backend/app/worker.py), vai trò MANAGER, mô phỏng đủ điều kiện web I3 và kiểm tra cả bảy đích đều hiện diện trong `available_specialists()`. Mỗi lời gọi có một tham chiếu tổng hợp. Bước kiểm tra chạy qua `ToolPipeline.preflight_delegations` và `DelegationAdapterV2`. Chính sách ngoài, nguồn xác minh, ngân sách và runner được mô phỏng. Cả 49 ca đều kiểm tra không gọi runner, không cấp ngân sách và không ghi nhật ký thực thi.

**4 ô được nhận tương ứng với 3 kiểu cặp** vì Work + Risk có hai thứ tự. 45 ô bị chặn ngay khi kiểm tra loại chuyên gia. Các ô này chưa kiểm tra đầu vào nghiệp vụ của từng thao tác. Ma trận cũng chưa xác minh dự án chứa task. [Kiểm thử worker T4](../../../backend/tests/test_parallel_t4_worker.py) dùng PostgreSQL để kiểm tra riêng cặp trùng đích, trùng dự án, dữ liệu cũ, cờ tắt và khôi phục. [Kiểm thử T3](../../../backend/tests/test_parallel_t3_worker.py) xác nhận hai Work thực sự chạy đồng thời.

## Phạm vi của 19 capability

Các liên kết ở cột đầu trỏ tới manifest đã ghim trong kiểm thử. Cột giới hạn ghi số lần gọi tool tối đa và thời gian tối đa của một chuyên gia. Ngân sách do cha cấp có thể thấp hơn. Tất cả có `max_handoffs = 0`. ADMIN và MANAGER có mặt trong cả bảy manifest. EMPLOYEE chỉ có trong Work, Risk, Retrieve và Daily Update. Quyền trên từng tài nguyên vẫn phải được xác minh khi chạy.

| Chuyên gia | Trần quyền / duyệt khi ghi | Giới hạn | Thao tác và điều kiện |
|---|---|---|---|
| [Work 1.7.0](../../src/work_management_ai/agents/work_intelligence/agent.v1_7.yaml) | READ_ONLY / NEVER | 24 / 90 giây | `work.answer_question`, `work.read_project`, `work.read_task` phải nằm trong một dự án đã khóa. Tool `work.read_my_tasks` bị loại khỏi [danh sách đọc trong dự án](../../src/work_management_ai/tools/work/project_scope.py). |
| [Risk 1.2.0](../../src/work_management_ai/agents/risk/agent.v1_2.yaml) | READ_ONLY / NEVER | 8 / 90 giây | `risk.explain` chỉ giải thích đánh giá đã lưu cho một task. [Adapter Risk](../../../backend/app/modules/assistant/adapters/risk_tools.py) giới hạn đích. Tín hiệu đề nghị duyệt kế hoạch không tạo nhánh Planning. |
| [Retrieve 1.3.0](../../src/work_management_ai/agents/retrieve/agent.v1_3.yaml) | READ_ONLY / NEVER | 10 / 90 giây | `retrieval.search_web`, `retrieval.summarize_web` có thể xem xét khi chủ đề công khai đã độc lập và được phép gửi ra ngoài. Cần đối soát riêng ngân sách web và nguồn. |
| [Assignment 1.1.0](../../src/work_management_ai/agents/assignment/agent.v2.yaml) | EXPLICIT_WRITE / POLICY | 2 / 90 giây | Chỉ xem xét `assignment.analyze_workload` sau khi giới hạn quyền đọc. Giữ `assignment.recommend_team`, `assignment.revise_team`, `assignment.assign_task_explicitly` ngoài nhóm vì có thể tạo, sửa đề xuất hoặc ghi phân công. |
| [Planning 2.5.0](../../src/work_management_ai/agents/planning/agent.adaptive-skills.v5.yaml) | PROPOSAL_ONLY / ALWAYS | 12 / 150 giây | Chỉ xem xét `planning.explain` trên phiên bản kế hoạch xác định. `planning.create`, `planning.resume`, `planning.revise` tiếp tục đi qua luồng riêng có thể tạo đề xuất hoặc chờ job. |
| [Reporting 1.1.0](../../src/work_management_ai/agents/reporting/agent.v2.yaml) | PROPOSAL_ONLY / ALWAYS | 6 / 180 giây | Chỉ xem xét `reporting.explain_snapshot` trên bản chụp đã có và đúng kỳ. `reporting.draft` và `reporting.prepare_report` giữ luồng lập báo cáo riêng. |
| [Daily Update 1.1.0](../../src/work_management_ai/agents/daily_update/agent.v2.yaml) | PROPOSAL_ONLY / ALWAYS | 12 / 180 giây | `daily_update.prepare` chuẩn bị bản nháp cho chủ thể được xác minh. Giữ biên nhận và bước duyệt. Chưa có thao tác đọc độc lập để ghép. |

Bộ phiên bản này dùng để kiểm toán, mỗi tổ chức có thể dùng [cấu hình và phiên bản khác](../../../backend/app/modules/assistant/adapters/tool_loop_runtime.py). [Điều kiện kích hoạt Retrieve](../../src/work_management_ai/runtime/activation.py) gồm `core_exit_verified`, track I3 và `provider_ready`. Kiểm thử cũng xác nhận registry từ chối Retrieve khi thiếu kích hoạt.

## Các ràng buộc cần giữ khi mở rộng

1. **Phụ thuộc và phạm vi.** [Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py) dùng [offer_pairs](../../src/work_management_ai/runtime/delegation_budget.py) để lọc theo phiên bản được phép, tham chiếu có phiên bản cần xác minh lại và ngân sách. Hai Work cần hai dự án, hai Risk cần hai task khác nhau. TASK và RISK_CONTEXT của cùng task là một đích. [Backend](../../../backend/app/modules/assistant/adapters/delegation_tools.py) xác minh task của Risk nằm ngoài dự án Work trong cặp hỗn hợp. Nếu Work phải tìm task cho Risk hoặc Reporting cần kết quả từ các nhánh, phải đợi nguồn dữ liệu hoàn tất.
2. **Quyền trước khi thực thi.** [Đầu vào delegate_agent@2](../../src/work_management_ai/tools/delegation/contracts.py) truyền mục tiêu và tham chiếu. Mục tiêu bằng văn bản không ràng buộc được hành động mà chuyên gia sẽ chọn. [Preflight](../../src/work_management_ai/runtime/delegation.py) kiểm tra đúng phiên bản, workflow, quyền chỉ đọc, không ghi, không bàn giao tiếp và cùng lease. [Hợp đồng bàn giao](../../src/work_management_ai/runtime/contracts.py) chỉ khóa dự án cho Work và task cho Risk. Mỗi kiểu đọc mới cần đích xác thực được và giới hạn tool tại runtime.
3. **Ngân sách và khôi phục.** [Pipeline](../../src/work_management_ai/runtime/tool_pipeline.py) kiểm tra cờ, biên nhận và số nhóm trước khi [adapter ngân sách](../../../backend/app/modules/assistant/adapters/session_usage.py) cùng [dịch vụ](../../../backend/app/modules/assistant/application/session_usage_service.py) giữ ngân sách cho cả nhóm. Phép tính tối thiểu hiện chỉ biết Work và Risk. Nhóm dùng `delegation_allocation_id` theo UUIDv5, còn Retrieve đơn dùng `_child_allocation_id` riêng theo SHA-256 của `retrieve-child-budget` và ID biên nhận. Retrieve có thể khôi phục khi chạy đơn. Cần thống nhất cách tra khoản cấp khi giữ chỗ, thực thi và khôi phục nhóm, đồng thời đọc đúng biên nhận cũ.
4. **Cách ly và dừng.** Mỗi nhánh cần session, bằng chứng, phạm vi và phần ngân sách riêng. Giữ thứ tự kết quả theo lời gọi. Kiểm tra lại quyền và độ mới trước khi dùng lại kết quả. [Các ca dừng nhóm](../../../backend/tests/test_parallel_t3_stops.py) bao gồm mất quyền, bị hủy, hết thời gian và phát sinh yêu cầu chờ.

## Điều kiện cho các bước tiếp theo

- **T11** — Dùng hợp đồng đọc có kiểu dữ liệu cụ thể cho từng thao tác, đích và phiên bản. Áp dụng cùng điều kiện khi đề xuất, xác minh, giữ ngân sách, chạy tool và khôi phục. Mặc định từ chối đích chưa hỗ trợ. Giữ các ca đối chứng Work và Risk, thêm ca đổi quyền, hết ngân sách, đích trùng qua bí danh và gián đoạn sau khi một nhánh hoàn tất. Xác minh không ghi nghiệp vụ hoặc tính phí lại.
- **T12** — Thử Work + Retrieve với câu hỏi công khai độc lập. Chặn rò rỉ dữ liệu dự án, chỉ dẫn độc hại từ web và nguồn hết hạn. Kiểm tra [ngân sách web](../../../backend/app/modules/assistant/adapters/retrieval_runtime.py) sau gián đoạn. Với Assignment, chỉ cho phép `assignment.read_workload@1` trong dự án đã khóa và kiểm tra lại fingerprint. [read_workload](../../../backend/app/modules/assistant/adapters/assignment_tools.py) hiện lấy trang đầu tối đa 100 tuần và 100 thành viên rồi đọc theo từng cặp tuần và thành viên. Cần thử dữ liệu vượt từng giới hạn, kiểm soát số lần đọc và tránh báo tổng đầy đủ khi thiếu trang.
- **T13** — Xác minh [Planning](../../src/work_management_ai/agents/planning/adaptive.py) không chuyển từ giải thích sang tạo kế hoạch hoặc tự gọi `retrieve_evidence@1` ngoài ngân sách. [Reporting](../../src/work_management_ai/agents/reporting/harness.py) dùng chung `reporting.chat@1` cho giải thích và chuẩn bị báo cáo, nên phải kiểm tra cả hành động. Daily Update cần ca kiểm thử từ chối đưa bản nháp vào nhóm. Chỉ mở thêm thao tác đọc nếu có nhu cầu độc lập và hợp đồng tương ứng.
- **T14–T15** — Chỉ xem xét ba nhánh trở lên sau khi các cặp mới vượt kiểm thử phạm vi, hủy, khôi phục và chi phí. Đo lại theo từng tổ hợp với đối chứng tuần tự, kiểm tra cả phụ thuộc, chất lượng, p95 và chi phí trước khi đổi mặc định.
