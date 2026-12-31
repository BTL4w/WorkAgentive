# Phục hồi khi model trả sai định dạng hoặc Work đọc thiếu dữ liệu

29/12/2026 · Khảo sát trên WorkAgentive `71268b2` · [Kế hoạch T36–T42](parallel-agent-recovery-implementation-plan.md)

**Ưu tiên sửa cách xử lý lỗi ở từng bước.** Một quyết định review thiếu lệnh kết thúc, một lệnh đọc sai định dạng và một câu trả lời rỗng cần ba cách xử lý khác nhau. Tăng số lần thử chung dễ làm lặp lại chi phí của ca C4. Giữ mặc định tuần tự và giới hạn hiện hành.

## T35 cho thấy điều gì?

Đếm lại [21 biên nhận](parallel-agent-t35.jsonl) được 176 yêu cầu và 0,100689633 USD. Trong 15 lượt gốc, 13 lượt có `ANSWERED` nhưng chỉ 7 đạt yêu cầu chính, 5 đạt một phần, 1 cần làm rõ và 2 thất bại. Sáu lượt còn lại đều lặp ca so sánh hai dự án. Cả hai lượt thất bại đều có `pair=false`. Chưa có cơ sở quy lỗi cho chạy song song.

Dưới đây, A3 nghĩa là chế độ A, ca 3. Mã lỗi chi tiết và đánh giá nội dung lấy từ [báo cáo T35](parallel-agent-t35.md). JSONL chỉ lưu số liệu và tóm tắt công cụ, không đủ để phát lại nguyên văn phản hồi của nhà cung cấp.

| Lượt | Quan sát | Hệ quả thiết kế |
|---|---|---|
| A3 · `c4efe883` | Work đã thực hiện 16 lượt gọi công cụ. Review thiếu `_submit_final`. A4 hỏi lại vì chưa công bố ưu tiên. | Chỉ sửa quyết định review. Bảo vệ bản nháp và giữ hành vi hỏi lại nếu chưa có câu trả lời được công bố. |
| C4 · `9c72af55` | Đã đọc task, phụ thuộc và blocker cấp dự án. Work gặp hai `malformed_tool_call`, mỗi lần 8.000 token. Sau lượt đọc bổ sung, cả hai lần tổng hợp đều rỗng. Tổng thời gian 153,506 giây. | Kiểm tra khả năng dùng lại kết quả đã xác minh trước khi đọc thêm. Đo riêng lỗi tổng hợp. Số token bằng trần chưa chứng minh bị cắt. |
| A2 / B2 / C2 | A và C đều dừng `BOTH` ở độ sâu 2. A còn đọc phụ thuộc toàn dự án. B đọc thêm `DOWNSTREAM` độ sâu 6. A và B nêu 6 việc, C chỉ nêu 3. | Kiểm tra độ phủ của từng nguồn. Tách hết trang khỏi hết độ sâu. Lệnh đọc cấp dự án chỉ là dấu hiệu, phải kiểm tra trang, cạnh và phiên bản trước khi kết luận đủ. |
| B2 / B3 / C3 | B2 phủ nhận đường qua lịch sử thanh toán. B3 và C3 coi callback có trên mọi đường tới nghiệm thu. C3 còn suy ra mốc dừng từ hạn. | Kiểm tra dữ kiện nào thực sự đến bước tổng hợp và review. Chấm riêng đường đi, điều kiện hoàn tất, lịch và nhận xét. |

## Đối chiếu ba hệ thống

Khảo sát tài liệu và mã công khai ngày 29/12/2026. Chưa chạy ba hệ thống trên tải của WorkAgentive. Khảo sát trước trong thư mục cục bộ `docs/research` đã xét điều phối song song và quyền khi phục hồi. Lần này tập trung vào điểm dừng và dữ liệu còn dùng được sau lỗi.

| Nguồn | Cơ chế đã kiểm tra | Áp dụng tại WorkAgentive |
|---|---|---|
| [OpenClaw, tool-loop detection](https://docs.openclaw.ai/tools/loop-detection) | Đếm chuỗi lệnh liên tiếp cùng tên và đối số, kể cả lệnh thất bại. Tách cảnh báo khỏi chặn, ghi sự kiện riêng và có ngoại lệ cho thao tác lặp có chủ đích. | Giữ bộ phát hiện lặp ở runtime. Một trang mới vẫn có thể chứng minh đã đọc hết dù không thêm dòng. Lỗi JSON trước thực thi chưa có lệnh hợp lệ để so sánh. Đếm riêng lỗi đó theo bước và lần sửa. |
| [DeepSeek Harness, repeat-tool-reminder](https://github.com/deepseek-ai/deepseek-harness/blob/c66d0951286d8351e85186dc50d660ae2703ba4c/packages/guard/repeat-tool-reminder/src/index.ts) | Chuẩn hóa đối số để nhận ra lệnh trùng dù thứ tự khóa khác nhau. Lời nhắc gửi model mang tính tư vấn. | Dùng lại khóa lệnh của specialist. Chỉ gửi mã lỗi an toàn và lựa chọn còn hợp lệ, không chép đối số lỗi vào lời nhắc hay log. Runtime chịu trách nhiệm giới hạn số lần sửa. |
| [DeepSeek Harness, llm-retry](https://github.com/deepseek-ai/deepseek-harness/blob/c66d0951286d8351e85186dc50d660ae2703ba4c/packages/llm/llm-retry/src/index.ts) và [chính sách provider](https://github.com/deepseek-ai/deepseek-harness/blob/c66d0951286d8351e85186dc50d660ae2703ba4c/packages/llm/llm/src/retry-policy.ts) | Chế độ thông thường xét mã lỗi tạm thời, hạn mức thử lại, thời gian chờ do provider yêu cầu và tín hiệu hủy. | Tách thử lại do lỗi truyền tải khỏi sửa một quyết định sai sau HTTP 200. Quyết toán mỗi lần vật lý. Không dùng chế độ thử vô hạn. |
| [Claude Code, vòng lặp](https://code.claude.com/docs/en/how-claude-code-works) và [Stop hooks](https://code.claude.com/docs/en/hooks#stop) | Vòng lặp thu thập, hành động và xác minh. Hook tại điểm dừng có thể yêu cầu tiếp tục và nhận `stop_hook_active` để tránh lặp. Lỗi API và ngắt từ người dùng có đường xử lý riêng. | Giữ một dấu hiệu lần sửa đã dùng ngay tại review. Chỉ cho phép tiếp tục trên đúng bản nháp, lược đồ và bằng chứng cũ. Đây là đề xuất cho Agentive, không phải mô tả cách Claude Code xử lý `_submit_final`. |

## Kiểm chứng trong mã nguồn

**Gateway làm mất độ chi tiết của lỗi khi chuyển lên trên.** [ChatCompletionsToolGateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py#L770) xét `finish_reason=length` trước `invalid_tool_calls`. Nhánh [chuyển đổi ngoại lệ](../../src/work_management_ai/model_gateway/chat_completions_tools.py#L895) ghi lý do nhưng với `missing_final_call` và `malformed_tool_call` chỉ chuyển tiếp lỗi schema chung. `empty_visible_answer` đã có dấu hiệu riêng. Cần giữ lý do có kiểu ngay tại gateway để runtime chọn đúng chính sách.

**Review có ranh giới an toàn hữu ích.** [Runner](../../src/work_management_ai/agents/orchestrator/runner.py#L1398) chặn mọi sửa khi đang review. [WorkReview](../../src/work_management_ai/agents/orchestrator/work_review.py#L547) ràng buộc chỉnh sửa với đoạn trích và nguồn. Phải giữ các ràng buộc này, kể cả khi cho sửa lỗi hình thức. Chuyển lại bước chuẩn bị thông thường có thể thay đổi bằng chứng và danh sách công cụ.

**Work đã có đường trả bằng chứng khi gặp sự cố.** [SpecialistToolLoop](../../src/work_management_ai/runtime/specialist_tool_loop.py#L206) mặc định cho một lần sửa. [Work fallback](../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L2586) xử lý một số lỗi timeout và thiếu tiến triển. Nhánh `MODEL_INVALID_OUTPUT` trên Work 1.7 có thể kết thúc trước khi trả bản ghi. Đặc biệt C4 chỉ đọc cấp dự án nên điều kiện `_has_graph_records()` đơn lẻ không bao phủ ca này.

**Đã có thuật toán đồ thị.** [Dịch vụ đọc](../../../backend/app/modules/work/planning/application/manual_service.py#L411) phân biệt còn trang với còn cạnh ở lớp sâu hơn. [pending_graph_pages](../../src/work_management_ai/agents/work_intelligence/contracts.py#L162) chỉ gợi ý trang kế. [Projection](../../src/work_management_ai/agents/orchestrator/work_projection.py#L215) tính trực tiếp và gián tiếp cho một lần duyệt DOWNSTREAM đủ trang, đồng thời có `_project_paths` và `_bypass_examples` cho DAG dự án. Nhiều phạm vi trong một lần bàn giao có thể làm mất bản tóm tắt do kiểm tra chung. T35 chưa ghi đủ dữ liệu để khẳng định đây là nguyên nhân của từng câu sai.

## Ba phép thử cục bộ

Dùng gateway giả lập trong môi trường Python của `ai`, không gọi model bên ngoài. Đây là phép thử cô lập trên bản gốc, chưa phải kết quả sửa lỗi.

| Cách dựng | Kết quả quan sát trên `71268b2` |
|---|---|
| [Harness review](../../tests/test_work_review.py#L38), ca `work`, 8 yêu cầu root, chèn `ModelInvalidOutputError` chung vào review, thử v21 và v24 | Cả hai dừng sau 4 yêu cầu, trả `safe_error` với `MODEL_INVALID_OUTPUT`, còn 4 yêu cầu root. Phép thử không xác định ngân sách còn lại của A3 thật. |
| [Fixture T34](ablation/parallel_t34.py#L36), Work 1.7, đọc hai trang DOWNSTREAM. So timeout ở bước 4 với lỗi đầu ra chung ở bước 4 và 5, mỗi lỗi ghi 8.000 token đầu ra | Mỗi nhánh gọi gateway 5 lần. Timeout trả `WORK_VERIFIED_EVIDENCE_ONLY` với 14 bản ghi. Hai lỗi đầu ra trả `MODEL_INVALID_OUTPUT` với 0 bản ghi. Đây là đối chứng có đồ thị, cần thêm fixture riêng dùng ba nguồn cấp dự án như C4. |
| Hai `WorkReadCoverage` cùng gốc, BOTH, độ sâu 2, giới hạn 5, trang 1 có `next_page=2`, trang 2 có `depth_limited=true` | Khi chỉ có trang 1, hệ thống gợi ý trang 2. Khi có cả hai, `coverage_gap` báo `WORK_DEPTH_LIMIT` nhưng danh sách gợi ý trống. |

Chuyển ba phép thử thành kiểm thử hồi quy trong T36. Đánh giá độc lập khả năng chuyển dữ kiện, tính chính xác của câu trả lời và chi phí. Không dùng số bản ghi trả về làm thước đo duy nhất.
