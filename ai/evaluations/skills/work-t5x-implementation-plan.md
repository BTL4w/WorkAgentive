# T5.x · Điều phối ngân sách theo tiến triển của Work Agent

**Trạng thái** · Ngày 21/12/2026 đã triển khai bản thử nghiệm Work 1.6 theo phương án A. Xem [kết quả, giới hạn và hướng dẫn quay lui](work-t5x-results.md). Chưa chạy đối chứng live T5.5. Mốc đối chiếu là `1b71550` cộng thay đổi [T5 trong checkout hiện tại](work-t5-sao-mai.md).

**Mục tiêu** · Một cuộc điều tra còn thu được dữ liệu mới có thể tiếp tục khi ngân sách chung còn đủ. Một cuộc điều tra lặp lại, mất quyền hoặc không còn đủ điều kiện xác minh phải dừng đúng nguyên nhân. Người dùng nhận được câu trả lời có căn cứ, kể cả khi phạm vi trả lời phải thu hẹp.

**Phạm vi đầu tiên** · Work Intelligence chỉ đọc, chạy trực tiếp trong lượt của Orchestrator. Giữ nguyên hành vi ghi, phê duyệt, job nền, specialist khác và phiên bản đã ghim. T6 xử lý độ phủ giữa các lần giao việc. T7 xử lý chất lượng điều tra Risk. T5.x chỉ cung cấp số liệu và điểm tích hợp cho hai phần đó.

## 1. Chẩn đoán trước khi sửa

| Lớp | Hiện trạng trong repo | Hệ quả |
|---|---|---|
| [Gateway](../../src/work_management_ai/model_gateway/tool_contracts.py) | `MAX_TOOL_CALLS_PER_STEP = 4` | Tối đa 4 lệnh trong một phản hồi. Đây là ràng buộc định dạng. |
| [Work 1.5](../../src/work_management_ai/agents/work_intelligence/agent.v1_5.yaml) | 8 lượt công cụ, 5 lần thử model, 6 vòng, 90 giây, checkpoint tạm thời | Nếu hết lượt model, cấp thêm lượt đọc cũng không giúp hoàn thành. |
| [Phân bổ](../../src/work_management_ai/runtime/delegation.py) | `_inline_child_budget` lấy mức thấp hơn giữa trần child và số dư run. Có đường dành lượt model cuối cho parent. | Work có thể nhận ít hơn 8. Sau khi cấp, tăng riêng biến trong Work sẽ lệch với ledger. |
| [Giới hạn run](../../src/work_management_ai/runtime/tool_loop_contracts.py) và [sổ ngân sách](../../../backend/app/modules/assistant/domain/session_usage.py) | Mặc định và trần hiện tại là 12 lượt công cụ, 24 yêu cầu model tổng, 8 ở root. HANDOFF cũng tiêu thụ một lượt công cụ. | Nếu chỉ có một handoff và chưa dùng công cụ khác, tối đa còn 11 lượt. Ví dụ 30 lượt trong thảo luận trước chỉ là minh họa. |
| [Vòng lặp](../../src/work_management_ai/runtime/specialist_tool_loop.py) và [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) | Chuẩn hóa, loại trùng, tính chỗ xác minh, cho sửa một lần theo T5. Lệnh đã xếp lịch có thể bị chặn trước khi chạm backend. | Ghi riêng số đề xuất, số lệnh mới, số xếp lịch, số đã giữ chỗ và số đã hoàn tất. |
| [RiskReadService](../../../backend/app/modules/risk/application/read_service.py) | `read_many` nhận 1–20 task, dùng một giao dịch, vẫn đọc từng context. | Có thể gom xác minh. Phải đo số truy vấn và độ trễ, không mặc định một giao dịch tương đương một truy vấn. |

**Quyết định kiến trúc** · Model chọn dữ liệu cần đọc, quyết định thu hẹp, hỏi lại hoặc kết luận. Runtime tính khả năng thực thi từ trạng thái đáng tin cậy. Backend quyết định quyền và số dư có thể chi. Không yêu cầu model tính phí xác minh, không cấp thêm quyền bằng prompt, không suy đoán độ khó từ từ khóa của người dùng.

Học cách tách mức chạy đồng thời khỏi vòng lặp của [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/README.md), cách [nhắc model khi lặp](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/guard/repeat-tool-reminder/README.md) và [bảo vệ vòng lặp của OpenClaw](https://github.com/openclaw/openclaw/blob/66a63b28250ec3de9704a7f7ceea0496bde26259/docs/tools/loop-detection.md). Dùng dữ liệu Work để hiệu chỉnh. Không sao chép các ngưỡng mặc định của hai dự án.

## 2. Luồng quyết định mục tiêu

1. Trước mỗi lượt model, dựng danh sách công cụ từ quyền hiện tại, phạm vi, thời gian còn lại, chi phí xác minh bắt buộc và khả năng kết thúc. Khi hết hạn mức mềm nhưng có khả năng cấp thêm, vẫn cho model đề xuất nhóm đọc. Bảo vệ lượt kết luận của Work và lượt tổng hợp của parent.
2. Sau phản hồi, tính phí model kể cả đề xuất bị từ chối. Kiểm tra schema, ID, quyền và phạm vi có thể xác định trước khi chạy. Chuẩn hóa, loại trùng và xác định các lệnh độc lập. Mọi lệnh vẫn phải được kiểm tra quyền tại thời điểm thực thi.
3. Tính nhu cầu của **cả nhóm** gồm các lần đọc mới và chi phí xác minh còn thiếu. Tách số chỗ xác minh đã giữ khỏi phần cần xin thêm. Không trừ hai lần một khoản. Kiểm tra riêng lượt model, token, deadline, hạn mức của phiên bản, số dư child và run. Có thể dùng độ trễ quan sát để dự kiến thời gian, vẫn giữ deadline cứng.
4. Nếu đủ, xếp lịch. Nếu thiếu cục bộ và có tiến triển, xin đúng phần thiếu. Khi không thể cấp thêm vì hạn mức và chưa chạy lệnh nào, dùng đường sửa T5 nếu còn cơ hội. Không tự cắt N lệnh đầu. Phân biệt từ chối cấp thêm trước dispatch với lỗi giữ chỗ thực tế, mất quyền, hết hạn, hủy và hiệu ứng chưa rõ.
5. Sau khi chạy, ghi receipt và cập nhật độ phủ từ kết quả đã xác minh. Nếu có nguồn mới, tiếp tục theo lựa chọn của model. Nếu hết cơ hội, chỉ trả phạm vi đã xác minh theo hợp đồng hiện hành. Khi không chứng minh được, để child thất bại và giữ nguyên mã dừng.

**Ví dụ nghiệm thu** · Work đã dùng 5/8, đề xuất 4 lần đọc mới, có tiến triển và run còn 1 lượt tự do ngoài phần đã cấp. Cấp đúng 1, chạy cả 4, tổng 9. Cùng đầu vào nhưng số dư tự do bằng 0 thì chạy 0 lệnh từ nhóm gốc và cho sửa theo T5. Trường hợp 3/4 xin 2 cũng phải kiểm tra cả hai nhánh. Nếu 4 chính là toàn bộ số dư còn lại khi giao, không tự giả định có thể lấy thêm.

## 3. Các phần triển khai theo thứ tự

### T5.0 · Đóng băng đối chứng và đo điểm nghẽn

- [ ] Dùng fixture trong [test_work_live.py](../../tests/test_work_live.py), [work_live.py](ablation/work_live.py) và các ca 3, 5, 7, 8 từ bộ đánh giá Sao Mai. Tái hiện 4/3, 2/1, đọc Risk, truy vấn nhiều trang và câu hỏi đơn giản. Ghi bản cấu hình, prompt, model, mốc dữ liệu, actor và giới hạn thực dùng.
- [ ] Tách các nguyên nhân dừng theo tầng. Đo thời gian model, chờ công cụ, SQL, xác minh, số lượt sửa, byte đầu ra, token thực hoặc ước lượng, chi phí nếu có bảng giá. Ghi số nguồn mới, độ phủ, lượt lặp, số dư đang giữ và tự do theo run, child và bước. Không ghi đối số thô, nội dung tài liệu hay suy luận riêng.
- [ ] Mô phỏng trên trace đã khử dữ liệu nhạy cảm. Với từng lỗi, xác định liệu có đủ phần dư để tiếp tục, còn lượt kết luận và đủ thời gian xác minh hay không. Đo cả tỷ lệ hết ngân sách tổng.

**Điều kiện qua** · Khớp số liệu T5 và đối soát được từng chênh lệch giữa số lệnh trong loop và ledger. Nếu mọi ca đều hết ngân sách chung, ưu tiên T5.4 và T6 trước khi thêm cơ chế tăng hạn mức.

### T5.1 · Đánh giá tiến triển và phát hiện lặp

**Điểm sửa** · `runtime/specialist_tool_loop.py`, `agents/work_intelligence/tool_loop.py`, `WorkReadCoverage`. Ban đầu chỉ ghi nhận quyết định dự kiến.

- [x] Sau mỗi nhóm, so sánh bằng chứng theo loại tài nguyên, ID, phiên bản, fingerprint, phạm vi bộ lọc và trạng thái trang. Tính tiến triển khi có bản ghi mới hợp lệ, hoàn tất phạm vi kể cả kết quả rỗng có thẩm quyền, hoặc giải quyết khoảng trống đã biết.
- [ ] Nhận diện lặp A→A và A→B→A trên khóa chuẩn hóa trong cùng phạm vi. Đổi call ID, thứ tự khóa hoặc thêm giá trị mặc định không tạo tiến triển. Không coi trang tiếp theo hợp lệ, truy vấn có phạm vi khác thực sự hoặc xác minh bắt buộc là lặp. Dữ liệu đổi phiên bản phải đi qua kiểm tra độ mới.
- [ ] Dùng phản hồi sửa hiện có khi còn cơ hội. Không cấp thêm cho chuỗi không có tiến triển. Giữ đường dừng `NO_PROGRESS` và phân biệt lỗi hạ tầng. Chọn ngưỡng từ đối chứng, cấu hình theo phiên bản. Không cần thêm lần gọi model để chấm tiến triển.

**Điều kiện qua** · Test lặp, đổi tham số vô nghĩa, trang cuối rỗng, nhánh độc lập, nguồn cũ và thu hồi quyền. Chạy chế độ quan sát không làm đổi số lượt hoặc kết quả. Chỉ bật cưỡng chế khi không chặn nhầm các ca hợp lệ trong bộ đối chứng.

### T5.2 · Phân bổ linh hoạt từ ngân sách chung

Đã chọn A vì handoff hiện chạy độc quyền trong bước của parent. Các mục riêng của B chỉ cần xem lại nếu nhiều child cùng tranh phần dư trong một bước. Migration 0063 chỉ thay đổi điều kiện tiếp quản phiên.

**Điểm sửa** · [run_budget.py](../../src/work_management_ai/runtime/run_budget.py), `runtime/delegation.py`, Work, [adapter PostgreSQL](../../../backend/app/modules/assistant/adapters/session_usage.py), [RunUsageService](../../../backend/app/modules/assistant/application/session_usage_service.py), `domain/session_usage.py`.

- [x] Tạo cấu hình Work thử nghiệm có phiên bản riêng. Tách mức khởi đầu khỏi trần an toàn được phép. Dùng 8 làm mốc đối chứng ban đầu, giới hạn trần mới theo run. Giữ nguyên Work 1.5, checkpoint cũ và các trần tổng. Kiểm tra đăng ký phiên bản trong `tool_loop_runtime.py`, `skill_release.py`, lịch sử và chiếu bằng chứng.
- [ ] So sánh hai phương án trên cùng trace. **A** cấp trước phần có thể dùng trong giới hạn chung cho child chạy độc quyền, mở mức mềm theo tiến triển, trả phần chưa dùng khi đóng. **B** tăng allocation đang mở theo đúng phần thiếu trong một giao dịch. Chọn A nếu không làm thiếu ngân sách của nhánh khác và cùng đạt nghiệm thu. Chỉ thêm B khi có nhu cầu chia sẻ thực tế hoặc A giữ dư gây chặn.
- [x] Với A, giới hạn phần giữ trước theo quyền phân bổ của parent và chi phí bắt buộc còn lại. Không gọi phần đã giữ là số dư tự do. Tính lại mức được dùng từ receipt và trạng thái đã khôi phục. Nếu không khôi phục được bằng chứng tiến triển, không mở rộng mức mềm.
- [ ] Với B, bổ sung thao tác nội bộ cho ledger. Xác thực tenant, actor, run, lease, interval, child đang mở, phiên bản chính sách và quyền sở hữu. Khóa theo thứ tự hiện có. Dưới khóa, đọc lại số dư, kiểm tra trần và cấp toàn bộ phần thiếu hoặc từ chối. Không sửa fingerprint của allocation gốc. Dùng ID ổn định theo allocation và quyết định đã lưu, cùng ID khác nội dung phải bị từ chối. Retry trả cùng receipt.
- [ ] Nếu B cần dòng cấp bổ sung, cập nhật đồng bộ ràng buộc DB, model, migration, `balances`, `_child_available`, đóng, khôi phục và kiểm toán. Khoản tăng là phần giữ chỗ, không phải chi tiêu. Không cộng nó lần thứ hai như một lần gọi. Cấm cấp mới cho allocation đã đóng hoặc do job sở hữu.
- [ ] Đồng bộ số dư đã xác nhận với `prepare_step`, kiểm tra nhóm, `read` và giới hạn của vòng lặp. Không dùng giá trị khởi tạo bất biến làm trần mềm ở một nhánh khác. Kiểm tra tình huống chạm đúng mức mềm trước khi model có thể đề xuất lượt đọc tiếp.
- [x] Dùng đường giữ chỗ và quyết toán hiện có cho từng thao tác. Nếu lỗi sau khi đã chạy một phần, lưu receipt thực, hủy phần chưa chạy khi cần và không phát lại cả nhóm. Không tự tăng ngân sách model, token, thời gian và số lần sửa.

**Bất biến** · Với mỗi chiều ngân sách, tổng ban đầu bằng phần đã tính cộng phần giữ chưa dùng cộng phần tự do. Đóng child chỉ giải phóng phần chưa dùng. Không dùng `remaining().available` của parent như thể đó là số dư của child.

**Điều kiện qua** · Test PostgreSQL cho cấp vừa đủ, thiếu một lượt, hai yêu cầu tranh phần dư cuối, lease cũ, khác tenant, đóng đồng thời, mất kết nối sau commit, tiếp tục sau khi đổi worker và phát lại receipt. Với A, kiểm tra hai child tranh quyền giữ trước. Với B, kiểm tra cấp bổ sung đồng thời. Không thu phí hai lần, không có số dư âm, không mất lượt tổng hợp cuối.

### T5.3 · Tách mức song song khỏi hạn mức đọc

- [x] Tại `SpecialistToolLoop._execute_calls`, thêm giới hạn đồng thời theo cấu hình Work. Chỉ áp dụng cho nhóm đã được chấp nhận và độc lập. Giữ tách biệt giới hạn giao thức 4 lệnh mỗi phản hồi. Chưa mở rộng gateway.
- [ ] Kiểm tra an toàn khi dùng chung session, transaction và trạng thái Work. Tuần tự hóa các lệnh có phụ thuộc hoặc không an toàn khi chạy chung. Kiểm tra quyền và thời gian lại trước khi bắt đầu lệnh đang chờ. Giữ thứ tự kết quả theo đề xuất, ghép đúng call ID, hủy và thu hồi task còn lại khi lỗi.
- [x] Đo nhóm 4 lệnh với mức song song 1, 2 và 4. Nếu mức 2, chạy tối đa 2 đồng thời và hoàn thành đủ 4 khi thành công. Một nhóm vượt ngân sách cứng vẫn có 0 dispatch. Giữ quy tắc riêng của Orchestrator với nhóm chứa giao việc hoặc ghi.

**Điều kiện qua** · Không đổi số lần tính phí, không ghi sai cặp call/result. Đo độ trễ và áp lực lên DB trước khi chọn mặc định. Nếu không có lợi ích, giữ cấu hình hiện tại.

### T5.4 · Xác minh Risk theo nhóm ở backend

- [ ] Đo riêng chi phí đọc và xác minh với 1, 2, 5, 10 task. Đối chiếu [R2](risk-r2-sao-mai.md), [adapter Risk](../../../backend/app/modules/assistant/adapters/risk_tools.py) và `WorkInvestigation.revalidate_risk`. Chạy benchmark backend độc lập cho tập lớn hơn ngân sách thực của Work.
- [x] Dùng cổng xác minh nội bộ gọi `RiskReadService.read_many` dưới actor hiện tại. Chỉ nhận mục tiêu từ bằng chứng đã đọc. Phát hiện cùng ID khác phiên bản hoặc fingerprint trước khi tạo map. So khớp chính xác tập ID, phiên bản, fingerprint và quyền sau khi đọc. Thiếu một mục hoặc mất quyền thì không công bố tập chưa xác minh.
- [ ] Kiểm tra mọi đường kết thúc, gồm yêu cầu chuyển việc, hỏi thêm và kết quả thiếu phạm vi. Không gửi toàn bộ context Risk cho model. Tách lần xác minh khỏi bộ phát hiện lặp. Giữ nguyên kiểm tra đầu ra và quyền của parent.
- [x] Giai đoạn đầu giữ cách tính phí hiện tại để đo riêng hiệu quả gom giao dịch. Chỉ đổi chính sách tính phí nếu số liệu ủng hộ. Khi đó cùng một hàm dự toán phải được dùng cho bước nhận nhóm và bước quyết toán. Ghi số mục, nhóm, SQL và thời gian, áp trần tài nguyên backend. Không coi một lần gọi nội bộ là quyền đọc miễn phí không giới hạn.

**Điều kiện qua** · Kết quả tương đương đường đọc đơn trên cùng snapshot. Kiểm thử 0, 1, 20, 21 mục, trùng, thiếu, thay đổi dữ liệu giữa hai lượt, thu hồi quyền, khác tổ chức và timeout. Không tự chia nhóm vượt 20 nếu chưa có hợp đồng đảm bảo nhất quán giữa giao dịch.

### T5.5 · Đánh giá, phát hành và quay lui

- [ ] So sánh lần lượt T5, T5.1 quan sát, T5.2, T5.3 và T5.4. Chỉ thay đổi một yếu tố mỗi lần. Chạy fixture trước. Khi có ngân sách live đã xác định, dùng bản sao cô lập và cùng cấu hình, ít nhất 3 lần mỗi ca mỗi phiên bản cho ca 3, 5, 7, 8. Báo cả thất bại và độ phân tán. Không suy ra p95 đáng tin cậy từ ba lượt.
- [ ] Chấm ca 3 theo độ phủ quan hệ, ca 5 theo số việc có điểm Risk được xác minh, ca 7 theo đúng dự án và nội dung tiếp nối, ca 8 theo khả năng phân biệt rủi ro với kết luận chắc chắn. Thêm câu đơn giản để bắt hồi quy về chi phí.
- [ ] Điều kiện bắt buộc là không vượt hạn mức, không rò dữ liệu, không phát lại hiệu ứng, không hoàn tất sai, không giảm độ đúng trong fixture. Câu đơn giản không tăng lượt model hoặc tool. Cho phép thêm lượt đọc ở ca khó nếu tăng độ phủ đã xác minh hoặc giảm số thất bại. Chốt ngưỡng chi phí và thời gian từ T5.0 trước khi chạy live.
- [ ] Ghim chính sách theo run, thử trên phạm vi nội bộ trước. Tắt từng thay đổi độc lập cho run mới nếu vi phạm điều kiện. Run cũ giữ phiên bản đã ghim. Nếu có migration, triển khai bộ đọc tương thích trước bộ ghi và giữ khả năng đọc receipt mới khi quay lui. Không xóa ledger, không reset checkpoint.
- [ ] Bàn giao báo cáo đối chứng, bảng các lỗi còn lại, phiên bản đã chọn và dữ liệu độ phủ cho T6. Nếu nút thắt thực là 12 lượt toàn run, lập đề xuất riêng có số liệu về chi phí và giới hạn hạ tầng. Không nâng trần trong T5.x.

## 4. Lệnh kiểm tra dự kiến

Chạy từ thư mục gốc của checkout chính trên `main`. Các lệnh dưới đây là kế hoạch kiểm thử cho thay đổi tương lai. Dùng PostgreSQL kiểm thử cô lập đã migration cho nhóm integration.

```bash
(
  cd ai
  uv run --locked python -m pytest -q tests/test_work_live.py \
    tests/runtime/test_specialist_tool_loop.py tests/runtime/test_tool_loop_budget.py \
    tests/runtime/test_delegate_agent_v2.py tests/runtime/test_tool_loop_history.py \
    tests/runtime/test_manifest_registry.py src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py
  uv run --locked python -m pytest -m "not live_provider"
  uv run --locked ruff check src tests
  uv run --locked ruff format --check src tests
  uv run --locked python -m pyright
)
(
  cd backend
  RUN_POSTGRES_INTEGRATION=1 uv run --locked python -m pytest -m integration \
    tests/test_orchestrator_usage_integration.py tests/test_orchestrator_delegation_integration.py \
    tests/test_orchestrator_tool_pipeline_integration.py tests/test_assistant_risk_integration.py \
    tests/test_skill_decisions_integration.py
  uv run --locked python -m pytest -q tests/test_database.py tests/test_orchestrator_driver_admission.py
  uv run --locked ruff check app tests alembic
  uv run --locked ruff format --check app tests alembic
  uv run --locked python -m pyright
)
```

**Bước bắt đầu** · T5.0 và chế độ quan sát T5.1. T5.2 phụ thuộc kết quả đo. Có thể đo T5.4 độc lập, nhưng chỉ kết hợp chính sách tính phí mới sau khi kiểm tra bất biến của T5.2. Mỗi phần có thay đổi code cần test đi kèm và đối chứng riêng.
