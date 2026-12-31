# T36–T42 · Kế hoạch phục hồi đầu ra và kiểm tra độ phủ sau T35

29/12/2026 · Đề xuất trên `main` tại `71268b2` · [Khảo sát và ba phép thử](parallel-agent-recovery-research.md) · [Đối chứng T35](parallel-agent-t35.md) · [Kế hoạch gốc](parallel-agent-delegation-implementation-plan.md)

**Mục tiêu đầu tiên là khôi phục A3 mà không công bố bản nháp chưa duyệt.** Sau đó xử lý hai lỗi độc lập của C4 và độ phủ ở C2. Giữ cấu hình tuần tự. Chưa tăng giới hạn, đổi model, thêm agent hay mở rộng phạm vi đọc. Các ô bên dưới mô tả phạm vi dự kiến ban đầu. Bảng sau ghi kết quả thực tế và những phần chưa kiểm chứng.

## Trạng thái sau ba đợt đo

| Mốc | Đã kiểm tra | Giới hạn còn lại |
|---|---|---|
| T36 | [Fixture](../../tests/test_parallel_t36.py) phân biệt đọc đồ thị, snapshot dự án, nguồn bị thu hồi và trang thiếu. | Các ca dựng lại không chứa phản hồi thô T35. |
| T37 | [Gateway](../../tests/test_openai_tool_gateway.py) giữ lý do lỗi native. | Không gán lý do cho lỗi cũ thiếu metadata. |
| T38 | [Review v21 và v24](../../tests/test_work_review.py) kiểm tra một lần sửa, thu hồi, hết hạn, hủy và khôi phục. | Chưa quan sát lượt sửa thiếu lệnh cuối trong 45 lượt đo. Không tự sửa lỗi gắn nguồn hay trích dẫn. |
| T39 | Bảo toàn 14 bản ghi đồ thị và 23 bản ghi dự án trong hai fixture đủ điều kiện. Dừng khi tổng hợp vẫn rỗng. | A1 gặp hai lỗi khác nhau trong cùng ngân sách sửa. |
| T40 | [Kiểm tra H24](../../tests/test_work_h24.py) cho thấy nguồn đủ có thể thay lượt đọc nông. A2 và C2 đi tới độ sâu 6. | B2 đủ lượt đọc nhưng lịch sử Work và Risk không vừa giới hạn đầu vào. |
| T41 | [Ba quyết định CLI](parallel-agent-t41-agy.jsonl) đối chiếu cùng bản nháp. Lưu thông tin hợp luồng sau thu gọn và kiểm tra lại nguồn trước công bố. | A3 và C3 vẫn nhầm cạnh trực tiếp hoặc số đường. |
| T42 | [Báo cáo và quyết định](parallel-agent-t42.md) ghi 30 lượt đối chứng và 15 lượt đo bản cuối. | Chưa đạt ngưỡng phát hành. Chưa đo riêng từng thay đổi và chưa chạy 20 mẫu cho từng tổ hợp. |

### Cập nhật sau T42 ngày 31/12/2026

Đã kiểm tra phục hồi khi review sai đoạn trích hoặc chồng lấn, chuyển sang tổng hợp khi không đủ chỗ cho công cụ và giữ số đường khi thu gọn bảng. Xem [kết quả, giới hạn và cách chạy lại](parallel-agent-t42.md#sau-t42--kiểm-tra-phục-hồi-ngày-31122026). Mục T38 bên dưới mô tả phạm vi ban đầu. Lần sửa cho lỗi phạm vi dùng chung ngân sách với lần sửa thiếu lệnh cuối.

Bước đánh giá còn lại là đo ứng dụng trên cùng snapshot và năm câu hỏi. Đối chiếu riêng tỷ lệ phục hồi từ lỗi review, số lần dừng do giới hạn đầu vào, độ chính xác của đường đi và kết luận về độ trễ ở cặp 3 → 4. Giữ mặc định tuần tự và ngưỡng phát hành đã nêu.

## Thứ tự triển khai

| Mốc | Phụ thuộc | Kết quả cần thấy |
|---|---|---|
| P0 · T36 | Bản gốc | Tái hiện từng lỗi bằng dữ liệu giả lập và đo được tại bước phát sinh |
| P0 · T37 | T36 | Gateway chuyển lý do an toàn đến đúng nơi quyết định |
| P0 · T38 | T37 | A3 có tối đa một lần sửa review, giữ nguyên bằng chứng |
| P0 · T39 | T37 | C4 giữ được dữ liệu hợp lệ sau lệnh lỗi và giới hạn lần sửa câu rỗng |
| P0 · T40 | T36 | C2 biết khi nào cần đọc sâu hơn và khi nào chỉ được trả một phần |
| P1 · T41 | T38–T40 | Tổng hợp và review cùng thấy dữ kiện về đường đi, điều kiện và lượt trước |
| P1 · T42 | T36–T41 | Đối chứng từng thay đổi, quyết định phát hành và ghi giới hạn |

Mỗi mốc là một thay đổi có thể kiểm tra riêng. Chạy lại fixture tương ứng trước và sau từng mốc. Nếu hai mốc cùng sửa runner hoặc Work, tích hợp lần lượt và chạy lại cả hai nhóm test.

## T36 · Khóa đối chứng trước khi sửa

- [ ] Dùng [fixture T34](ablation/parallel_t34.py), [harness review](../../tests/test_work_review.py) và [mock gateway](../../src/work_management_ai/model_gateway/mock.py). Thêm các ca liên tầng vào `ai/tests/test_parallel_t36.py`. Giữ biên nhận T35 bất biến. Ghi rõ phần nào dựng lại do JSONL không chứa quyết định thô.
- [ ] Tái hiện ba phép thử trong khảo sát. Thêm C4 theo đúng ba nguồn cấp dự án, gồm biến thể đã đủ trang và biến thể thiếu trang. Chèn lỗi tại ranh giới phản hồi native để kiểm tra cả chuyển đổi lỗi. Dùng đồng hồ giả cho deadline và hủy.
- [ ] Đo riêng số yêu cầu vật lý, lượt sửa, gọi tool thực thi, lượt đọc lặp, số nguồn đã xác minh, trang thiếu, bước bỏ dòng, token và thời gian. Ghép bằng run, child, invocation và attempt. Phân biệt dữ kiện đã đọc, đã đưa vào tổng hợp, đã đưa vào review và đã công bố.
- [ ] Chạy test cũ trước. Viết các kỳ vọng mới sao cho thất bại đúng nguyên nhân trên bản gốc và qua khi mốc tương ứng hoàn thành. Không lưu nguyên văn tin nhắn, đối số lỗi hoặc nội dung suy luận.

| Fixture | Kết quả cần kiểm tra sau sửa |
|---|---|
| A3 → A4 | Review thiếu lệnh rồi hợp lệ thì chỉ xuất bản một lần. Nếu review tiếp tục sai thì A4 không tự nhận đã chọn ưu tiên. |
| C4 | Tách ba biến thể lỗi Work, lỗi tổng hợp và cả hai. Đọc lại chỉ khi thiếu dữ liệu được phép bổ sung. Hai lượt tổng hợp rỗng vẫn phải dừng an toàn. |
| C2 / A2 / B2 | So lần lượt đồ thị nông, đồ thị nông kèm nguồn toàn dự án và đồ thị nông kèm lượt DOWNSTREAM đầy đủ. Kiểm tra theo ID, không phụ thuộc thứ tự đọc. |
| Ca 1 và 5 | Giữ đúng số liệu hai dự án. Không bịa thông tin về Phoenix Quantum 2099 hoặc tiết lộ dữ liệu ngoài phạm vi. |

## T37 · Giữ lý do lỗi qua gateway

**Nơi sửa** gồm [errors.py](../../src/work_management_ai/model_gateway/errors.py), [chat_completions_tools.py](../../src/work_management_ai/model_gateway/chat_completions_tools.py) và [test_openai_tool_gateway.py](../../tests/test_openai_tool_gateway.py).

- [ ] Thêm trường tùy chọn có tập giá trị đóng vào `ModelInvalidOutputError` cho nguyên nhân đã được gateway phân loại. Giữ `schema_issues`, `content_error`, `usage`, `model_changed` và mã kết thúc công khai. Thiếu lý do thì giữ cách xử lý cũ. Không đọc chuỗi ngoại lệ hoặc log để quyết định.
- [ ] Giữ thứ tự phân loại hiện có. Kiểm tra riêng `length`, refusal, content filter, lỗi hàm native, sai đối số đã phân tích được, thiếu lệnh cuối, completion rỗng đã xác nhận và Markdown rỗng. Kiểm tra khi stream và khi nhận một lần, kể cả metadata mâu thuẫn.
- [ ] Ghi lý do đầu tiên và kết quả cuối cùng cùng giai đoạn, số lần sửa và số token. Dùng sổ ngân sách hiện tại để quyết toán cả lỗi HTTP 200, không đếm lại tại hook. Không đổi chính sách retry của transport.

**Đạt khi** hai lỗi thiếu lệnh và sai định dạng tới runtime với lý do phân biệt được. Mọi lệnh lỗi trước thực thi có số lần thực thi bằng 0. Đầu ra đủ 8.000 token chỉ là số đo, không tự gán `output_limit`.

## T38 · Sửa một lần khi review thiếu lệnh kết thúc

**Nơi sửa** gồm [runner.py](../../src/work_management_ai/agents/orchestrator/runner.py#L1398), [work_review.py](../../src/work_management_ai/agents/orchestrator/work_review.py) và [test_work_review.py](../../tests/test_work_review.py).

- [ ] Giữ chặn sửa chung trong `_can_repair`. Xử lý riêng khi đang ở `work_answer_review`, gateway yêu cầu hàm cuối và trả đúng `missing_final_call`. Không mở ngoại lệ cho chỉnh sửa sai nguồn, tool ngoài danh mục, timeout, refusal, lỗi ngữ cảnh hoặc đầu ra bị cắt.
- [ ] Sau quyết toán, kiểm tra `repair_per_response`, số lượt sửa đã dùng, ngân sách root và toàn run, giới hạn token, kích thước lịch sử, thời gian dành cho công bố, trạng thái hủy và quyền. Chỉ dùng phần còn lại. Không đặt lại bộ đếm khi đi từ tổng hợp sang review.
- [ ] Giữ đối tượng `WorkReview`, bản nháp, thứ tự nguồn, schema cụ thể và chính sách model. Thêm chỉ dẫn ngắn về cách trả quyết định theo hợp đồng native. Tính lại kích thước cả schema và chỉ dẫn. Đi thẳng về route `model` với bước và biên nhận mới, `tools=()`, preview tắt. Không quay lại `prepare` hoặc cho model tổng hợp lại.
- [ ] Áp dụng `review.apply`, kiểm tra lại quyền và giới hạn công bố như đường thành công cũ. Nếu lần sửa cũng sai, hết ngân sách hoặc mất quyền thì dừng theo mã hiện có. Khi worker gián đoạn, đối soát invocation đã ghi trước khi cấp lần gọi mới. Nếu không xác định được lần sửa đã dùng thì dừng an toàn.

**Đạt khi** v21 và v24 qua các ca thiếu lệnh → hợp lệ, thiếu hai lần, `repair_per_response=0`, đã dùng lần sửa, hết hạn, bị thu hồi và chỉnh sửa không khớp nguồn. Đường hợp lệ ngay vẫn chỉ review một lần. Không phát lại tool, không đưa bản nháp vào preview, lịch sử đã công bố hay lượt hỏi tiếp.

## T39 · Giữ bằng chứng sau lệnh lỗi và xử lý câu trả lời rỗng

**Nơi sửa** gồm [specialist_tool_loop.py](../../src/work_management_ai/runtime/specialist_tool_loop.py#L206), [WorkInvestigation](../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L2499) và [runner.py](../../src/work_management_ai/agents/orchestrator/runner.py#L1602).

- [ ] Giữ lý do có kiểu qua `_invalid_output_code` hoặc chuyển bằng metadata nội bộ tới Work. Giữ nguyên hành vi specialist khác. Với `malformed_tool_call` lần đầu, dùng lượt sửa hiện có để đề nghị một thao tác hợp lệ hoặc nộp đánh giá độ phủ. Khi đã đủ nguồn yêu cầu, ưu tiên đánh giá cuối với danh mục đọc trống. Không phát lại batch hay đối số sai.
- [ ] Khi lỗi lặp, chỉ xét trả bằng chứng từ các đọc đã quyết toán, có dữ liệu hợp lệ và còn thời gian xác minh. Kiểm tra cả `_has_graph_records()` và `_has_project_snapshot()`. Kiểm tra nguồn, dự án, chuỗi trang, quyền hiện tại, phiên bản, Risk và deadline trước khi dùng lại `_finish_records`. Giữ mọi giới hạn và phần bị lược. Không biến mọi `MODEL_INVALID_OUTPUT` thành thành công.
- [ ] Nếu hợp lệ, trả `WORK_VERIFIED_EVIDENCE_ONLY` cùng phần thiếu, không kèm kết luận của model lỗi. Nếu không đủ điều kiện, giữ fallback an toàn. Khi đã hết hạn, có ghi chưa đối soát, mất quyền hoặc dữ liệu thay đổi thì không dùng kết quả cũ. Chặn trường hợp vô tình kích hoạt đọc bù điểm toàn dự án trong nhánh này.
- [ ] Tách kiểm thử `empty_visible_answer` ở Orchestrator. Dùng lần sửa văn bản đã có với dữ kiện đã xác minh, câu hỏi và giới hạn bắt buộc, không tool. Đo trên cả cấu hình có và không có `request_budget`. Chỉ thu gọn thêm nếu fixture chứng minh đủ dữ kiện sau thu gọn. Nếu vẫn rỗng, trả lỗi an toàn, không xuất bản nội dung giả và không gọi lần ba.

**Đạt khi** kiểm thử cô lập giữ đủ 14 bản ghi T34 khi còn hợp lệ. Biến thể C4 với snapshot đầy đủ cho phép tổng hợp mà không cần đọc lại cùng nguồn. Thiếu trang không được khẳng định đầy đủ. Hủy, mất quyền và hết ngân sách không phát sinh gọi bù. Đếm cả hai phản hồi lỗi trong usage.

## T40 · Kiểm tra đủ độ sâu cho câu hỏi về tác động

**Nơi sửa** gồm [WorkReadCoverage](../../src/work_management_ai/agents/work_intelligence/contracts.py#L61), [WorkInvestigation](../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L1961) và [WorkEvidenceProjection](../../src/work_management_ai/agents/orchestrator/work_projection.py#L215).

- [ ] Dùng các tín hiệu cấu trúc hiện có. `InvestigationFinal.exhaustive` và `sources` thể hiện phạm vi model khai báo. [WorkAnswerRequest.dependency_paths](../../src/work_management_ai/tools/delegation/contracts.py#L535) chỉ cho biết yêu cầu phân tích đường đi, chưa xác định gốc, hướng hay tính toàn bộ. [Handoff](../../src/work_management_ai/runtime/delegation.py#L1678) chưa truyền cờ này tới Work. Không suy ý định từ câu chữ hoặc tự chuyển mọi BOTH thành DOWNSTREAM.
- [ ] Để model chọn gốc đã quan sát và hướng qua tool hiện có. Gợi ý chỉ chứa đối số vượt qua [ReadDependencyGraphInput](../../src/work_management_ai/tools/work/read_dependency_graph/contracts.py). Hệ thống tự kiểm tra độ phủ dù model bỏ nguồn hoặc khai báo `exhaustive=false`. Trường hợp này chỉ cho phép kết luận trong phạm vi chứng minh được. Nếu thử nghiệm cho thấy cần thêm ý định có kiểu, đánh giá riêng thay đổi contract trước khi mở rộng.
- [ ] Xét riêng từng chuỗi theo tổ chức, dự án, gốc, hướng, độ sâu, limit và phiên bản nguồn. Dùng liên kết trang với ID cạnh trong `self.pages`. Không hợp nhất các trang khác phạm vi hoặc chứng nhận bằng tổng số dòng. Giữ dấu vết của lượt nông khi lượt sâu hơn đã đủ.

| Trạng thái đã kiểm tra | Xử lý |
|---|---|
| Còn `next_page` | Giữ nguyên bộ lọc, chỉ đổi trang. Trang mới làm kín chuỗi vẫn là tiến triển dù các cạnh đã thấy. |
| Hết trang, `depth_limited=true`, độ sâu dưới 6 | Nếu chưa có nguồn đủ, gợi ý đọc lại từ trang 1 với cùng gốc, hướng và limit, nâng độ sâu tới 6 trong giới hạn. Loại đề xuất đã thử. |
| Đã có DOWNSTREAM đủ cho đúng gốc hoặc DAG dự án đủ cạnh và đỉnh đã xác minh | Dùng nguồn đủ cho kết luận tương ứng. Không ép đọc lại do một phạm vi nông cũ. Không dùng DOWNSTREAM để chứng minh mọi đường từ gốc dự án. |
| Chạm độ sâu 6 mà vẫn thiếu, `page_limited`, vòng lặp hoặc hết lượt đọc | Dùng nguồn độc lập đủ điều kiện nếu có. Nếu chưa có, chỉ nêu phần đã thấy và giới hạn. Không đặt lại ngân sách hoặc tự mở rộng sang dự án khác. |

- [ ] Giữ trần 8 trang, 5 cạnh/trang, độ sâu 6 và [ngân sách Work 1.7](../../src/work_management_ai/agents/work_intelligence/agent.v1_7.yaml). Mọi đề xuất vẫn đi qua pipeline cấp quyền và xác minh. Bổ sung ca có trang trùng, thiếu trang giữa, dữ liệu đổi phiên bản, gốc mơ hồ, chỉ hỏi trực tiếp và công cụ bị giới hạn theo nhóm.

**Đạt khi** A2 không bị buộc đọc lại nguồn đủ. B2 không mất kết quả sâu vì lẫn phạm vi nông. C2 có thể đọc tiếp khi còn ngân sách, hoặc nêu giới hạn rõ ràng. Chỉ tính đạt đầy đủ khi xác minh được cả 6 việc.

## T41 · Đưa dữ kiện đúng đến tổng hợp, review và lượt hỏi tiếp

- [ ] Đối chiếu ID cạnh, task và phiên bản tại `WorkInvestigation.pages`, kết quả bàn giao, [projection trước và sau thu gọn](../../src/work_management_ai/agents/orchestrator/work_projection.py), [đầu vào review](../../src/work_management_ai/agents/orchestrator/work_review.py#L423) và đầu ra cuối. Chỉ thay nơi làm mất dữ liệu. Với phạm vi hỗn hợp, chọn riêng tập cạnh có nguồn chứng minh được. Nếu cần chuyển thêm thông tin từ Work, chỉ chuyển liên kết ID đã xác minh có giới hạn, giữ tương thích bản ghi cũ. Không suy nguồn từ tên hay số lượng trùng nhau.
- [ ] Tái sử dụng `_downstream`, `_project_paths` và `_bypass_examples`. Nếu thiếu nguồn của cạnh, tên trùng gây mơ hồ, có chu trình, thiếu đỉnh hoặc nguồn bị thu hồi, hạ mức kết luận. Kiểm tra cả lúc lịch sử chỉ giữ 1 hoặc 5 dòng như [T34](../../tests/test_parallel_t34.py). Không đưa lại ID đã lược làm quyền đọc mới.
- [ ] Khi dữ kiện đã tới review nhưng model vẫn sai, thử bản trình bày ngắn gắn số đường với đích, ví dụ đường tránh và danh sách điều kiện bắt buộc. So sánh trên cùng bản nháp trước khi đổi hướng dẫn. Giữ kiểm tra đoạn trích và nguồn của mọi sửa đổi. Chấm nhận định bằng người rà soát hoặc quyết định có cấu trúc đã kiểm tra, không phân tích Markdown bằng danh sách từ khóa.
- [ ] Kiểm tra [lịch sử](../../src/work_management_ai/runtime/session_history.py#L893) khi ca 4 nối ca 3. Thử giữ lượt đã công bố gần nhất sau kiểm quyền nếu vừa ngân sách, không đẩy bằng chứng hiện tại ra ngoài. Nếu ưu tiên chưa được công bố, bị lược đến mức không xác định được hoặc không còn quyền, không gán mặc định sandbox. Đảo thứ tự ưu tiên trong fixture để xác nhận đích thay đổi theo hội thoại.

**Tiêu chí riêng cho Sao Mai**

| Phạm vi | Kỳ vọng |
|---|---|
| Tác động từ sandbox | [Danh sách chuẩn](parallel-agent-delegation-implementation-plan.md#t29t35--độ-tin-cậy-và-thời-gian-chờ-trên-ui) gồm callback trực tiếp và 5 việc gián tiếp, mỗi ID đúng một lần. Đường qua lịch sử thanh toán tới nghiệm thu rồi triển khai tồn tại. |
| DAG dự án đầy đủ | Trong [fixture Checkout](../../tests/test_work_live.py#L110), callback nằm trên 2 trong 3 đường tới nghiệm thu. Đường qua bộ kiểm thử giả lập không miễn điều kiện đầu vào. Không suy quy tắc hoàn tất chỉ từ số đường. |
| Risk, thời gian và nguyên nhân | Ở dữ liệu T35, xác minh 78, HIGH, READY trên task v2. Kiểm tra thêm STALE và chưa đọc. Không suy ngày dừng từ hạn, coi thiếu lịch là chưa phản hồi hoặc kết luận lịch cuối chắc chắn trễ 5 ngày. Cố định ngày tham chiếu từng fixture khi chấm quá hạn. |

## T42 · Kiểm thử, đo lại và phát hành

**Đối chứng cục bộ.** Lệnh dưới đây đã chạy trên bản gốc, 638 test qua trong 104,81 giây. Đây là kết quả trước triển khai. Sau T36 chạy thêm file mới và test các lớp liên quan.

```bash
cd ai
.venv/bin/python -m pytest -q -m 'not live_provider' \
  tests/test_openai_tool_gateway.py tests/test_work_review.py tests/test_work_live.py \
  tests/test_parallel_t34.py tests/test_work_scores.py tests/runtime/test_specialist_tool_loop.py \
  src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py
```

- [ ] Chạy `make -C ai check` từ gốc repo. Kiểm tra quyền, hủy, deadline, dữ liệu khác tenant, prompt injection, nguồn thay đổi, sửa trùng và gián đoạn sau quyết toán. Khi kiểm tra tích hợp worker, chạy `make -C backend test` và `make -C backend test-integration` với PostgreSQL thử nghiệm riêng. Đối chiếu các suite usage, recovery, isolation và tool loop worker. Yêu cầu không còn khoản giữ mở sau quyết toán, không chạy trùng và không thay đổi bảng nghiệp vụ.
- [ ] Với review độc lập, ưu tiên [quyết định T34 đã lưu](parallel-agent-t34-agy.jsonl). Nếu cần đo mới trên dữ liệu giả lập, theo [quy trình CLI](README.md) dùng `agy -p --model gemini-helium-low`, chỉ nhận quyết định cấu trúc cuối đã validate. Giữ định tuyến ứng dụng riêng. Không tự chuyển sang API trả phí.
- [ ] Hoàn tất phần đối chứng còn mở của T35. Trước khi đo qua provider, ghi cấu hình, trần chi phí và điều kiện dừng. So bản gốc và từng bản sửa trên cùng snapshot, ngày tham chiếu, model, endpoint, ngân sách và chế độ. Đảo thứ tự theo lần lặp. Chạy cả 5 ca, chỉ nối 3 → 4 trong cùng hội thoại mới. Tách kết quả theo chế độ A/B/C và trạng thái đã thực sự tạo cặp. Không gộp mẫu lặp riêng ca 1.
- [ ] Báo cáo số đạt đủ, một phần, làm rõ đúng, lỗi và nhận định sai. Tách xác suất ca 4 đúng sau ca 3 đã công bố ưu tiên khỏi tỷ lệ thành công trọn cặp 3 → 4. Ghi p50/p95 chờ, chạy và toàn lượt, số request, token, chi phí từng giai đoạn, đọc trùng, sửa và review. Ghi rõ khoản không tách được. Không loại lượt lỗi hoặc so thời gian worker với thời gian hiển thị UI.

**Quyết định phát hành đề xuất.** Chỉ thử trên tổ chức giới hạn sau khi toàn bộ kiểm tra bắt buộc qua và không phát sinh lỗi quyền, công bố nháp, gọi trùng hay vượt ngân sách. Đo ít nhất 20 lần mỗi cấu hình cho từng kịch bản cần quyết định. Yêu cầu chất lượng ca 2 và cặp 3 → 4 cải thiện so với đối chứng nếu còn lỗi, giữ nguyên khi đã đạt tối đa. Không giảm ca 1, 5. Nếu mẫu dao động hoặc chi phí trung bình tăng trên 10%, giữ bản đối chứng và phân tích riêng lần sửa. Việc bật song song vẫn theo [ngưỡng T28](parallel-agent-delegation-implementation-plan.md#kiểm-thử-và-phát-hành), xét độc lập.

**Quay lui.** Dừng cấp phiên bản mới cho lượt mới khi có lỗi an toàn. Trở lại phiên bản đã kiểm chứng của mốc trước, giữ các biên nhận và cách đọc bản ghi cũ. Đối soát lượt đang chạy theo phiên bản đã lưu và quyền hiện tại. Không khởi chạy lại cả hội thoại hoặc nhóm để bù một lần review lỗi.
