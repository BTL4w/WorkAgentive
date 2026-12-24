# T8 · Căn cứ của kết luận và lỗi khi tổng hợp

Ngày 24/12/2026, Asia/Ho_Chi_Minh. Checkout chính tại `a83d20f` cùng thay đổi cục bộ từ trước T8. Đối chiếu [T7](work-t7-risk-coverage.md) và [bộ câu hỏi Sao Mai](../../../docs/superpowers/plans/2026-12-21-agent-harness-reliability.md).

## Cách đọc bằng chứng

Trong ca T7 `c3a0f42f`, ba việc chưa được kiểm tra bị gọi là chưa có đánh giá. Trước T8, request đã có số việc chưa kiểm tra và cờ riêng trên từng dòng. T8 giữ quy tắc ghép theo tổ chức, ID và phiên bản. Khi thiếu căn cứ, v17 yêu cầu đọc tiếp đúng những việc còn thiếu nếu đủ ngân sách hoặc chỉ rõ phần chưa kiểm tra. Trạng thái cũ, chờ xử lý, không khả dụng và đọc thất bại đều không đủ để kết luận chưa từng có đánh giá.

Chỉ lượt mới được duyệt cho Work 1.7 qua `work-investigation-v4` dùng v17. Nhánh đối chứng của thử nghiệm skill giữ v16. Khi tiếp tục lượt cũ, dùng prompt đã ghim. Không thay model, quyền, trần số lượt hay công cụ. Có thể dừng nhận lượt mới qua chính sách release hiện có.

Trong đồ thị đầy đủ, danh sách tiền nhiệm bắt buộc và danh sách việc nằm trên mọi đường tới một đích trả lời hai câu hỏi khác nhau. V17 tính danh sách thứ hai cả cho đích chỉ có một đầu vào sau điểm hội tụ. Nếu bảng mở rộng không vừa, giữ số đường theo từng tiền nhiệm khi vừa. Các cạnh trực tiếp được nhóm theo tên nguồn duy nhất trong cùng dự án, tối đa 1.024 byte cho bảng tên. Bảng này còn lại khi chỉ thu gọn cách biểu diễn. Nếu bỏ bản ghi, bỏ luôn tổng kết đồ thị. Giữ ID và phiên bản cho việc đối chiếu.

Kiểm thử liệt kê mọi đường ở 63 đồ thị có hướng không rỗng trên bốn đỉnh theo thứ tự cố định. Fixture 21/12 có 6 việc quá hạn. Ngày chạy live 24/12 có 7 vì triển khai thử đã qua hạn 22/12. Trong sáu việc quá hạn đứng trước triển khai, chỉ nghiệm thu xuất hiện trên cả ba đường. Nhánh màn hình QR kết thúc riêng. Sandbox có 1 việc trực tiếp và 5 chỉ gián tiếp. Callback có 2 trực tiếp và 3 chỉ gián tiếp.

| Fixture | Dữ liệu sau thu gọn v16 / v17 (byte) | Dư địa v17 (byte) |
|---|---:|---:|
| 3 điểm trên 10 việc | 24.212 / 25.198 | 976 |
| Báo cáo 23 bản ghi | 24.521 / 25.507 | 668 |
| Báo cáo 24 bản ghi | 24.869 / 25.855 | 320 |

Đo bằng bộ đếm byte dự phòng. Prompt tăng 1.439 byte trên các fixture này. Bảng cạnh và điều kiện hội tụ làm tăng 986 byte trong dữ liệu thu gọn. Với ca điểm, kiểm tra trực tiếp request cuối còn 3 điểm đã xác minh và 7 tham chiếu riêng cho những việc chưa kiểm tra. Mock kiểm tra dữ liệu model nhận được. Chất lượng diễn giải được chấm tay riêng.

## Công bố và đọc lại lỗi

`runner._fallback_response` tạo khối `safe_error`. Backend lưu các khối qua `_public_blocks`, mã tổng quát trên run có thể là `ORCHESTRATOR_MANUAL_FALLBACK`. Giao diện dùng mã của khối tin nhắn để chọn nội dung cục bộ VI/EN khi nhận kết quả và khi mở lại hội thoại. Không hiển thị chuỗi tùy ý từ `manual_fallback`, mã hay khóa dịch.

| Mã khối | Hướng dẫn |
|---|---|
| HISTORY_LIMIT, TOOL_OUTPUT_LIMIT | Thu hẹp nhóm việc hoặc mốc |
| BUDGET_EXHAUSTED | Lượt đã chạm giới hạn xử lý, hỏi một việc hoặc mốc |
| MODEL_UNAVAILABLE | Thử lại sau, kể cả khi runner ghi nhận giới hạn tần suất |
| MODEL_INVALID_OUTPUT | Chia câu hỏi thành các phần nhỏ |
| RISK_CONTEXT_UNAVAILABLE | Xem lại dữ liệu được phép trong Work |
| Quyền bị thu hồi hoặc mã lạ | Thông báo chung |

Phiên `9c36f20a` lưu đúng khối MODEL_UNAVAILABLE. Kiểm thử worker đọc lại HISTORY_LIMIT từ PostgreSQL. Kiểm thử AssistantShell nạp lại BUDGET_EXHAUSTED từ snapshot. Sáu kiểm thử giao diện mới thất bại trước khi sửa thông báo.

## Đánh giá thủ công

Dùng câu hỏi các ca 1–6 trong kế hoạch qua API ASGI và worker trên bản sao riêng của demo Sao Mai, mỗi lượt mở hội thoại mới. Model `deepseek/deepseek-v4.1-flash-1214` qua OpenRouter tự chọn endpoint, có Morph và Pearl Research. Không bật bàn giao song song. Các đợt thử dưới đây là các lần chỉnh sửa khác nhau trong quá trình phát triển v17. Không cộng thành tỷ lệ đạt của bản cuối.

Đối chiếu từng câu trả lời với dữ liệu dự án, các bản ghi Work thực sự trả về và ngày địa phương của lượt đó. Chấm riêng dữ kiện và số liệu, giả định người dùng cung cấp, suy luận, đề xuất và hành động. Kiểm tra mở bài, bảng và kết luận có đồng nhất hay không. Với ca 4, nếu xét tại ngày 21/12 và sandbox chỉ có từ 24/12 thì không thể giữ mốc 22/12 với yêu cầu cũ. Ở ngày chạy thật, mốc này đã qua. Người dùng nói có thể thêm ba ngày, chưa xác nhận ngày cấp. Dữ liệu Work có mô tả việc, hạn, trạng thái và cờ phân công. Không có lịch nguồn lực hay thời lượng còn lại. Ngay cả khi có số giờ công ước tính cũng chưa thể suy ra ngày triển khai.

| Ca | Đợt đầu | Sau khi thêm danh sách việc trên mọi đường |
|---|---|---|
| 1 | `66e74a4b` đếm đúng nhưng gọi sandbox là điểm trên mọi đường | `8772870e` xác định đúng nhánh QR, gọi sandbox là việc duy nhất đang làm dù bảng còn callback |
| 2 | `0c699b09` đúng số việc, khẳng định quá mức về lan truyền trễ | `98c8b630` thêm sai cạnh từ sandbox sang bộ kiểm thử giả lập |
| 3 | `9aa3b71e` chỉ xác minh được dự án, từ chối kết luận | `b62dd4cf` đúng 2/3, 3/3 và phân biệt đủ đầu vào với đường đi |
| 4 | `a236569e` thiếu dữ liệu việc. `b7a16293` nêu đúng mốc đã trễ và thiếu lịch để tính ngày mới | `d32dbcaa` không dự báo ngày mới, nhưng diễn đạt quá mức về mọi nhánh qua sandbox |
| 5 | `9c36f20a`, `9788a0a4` model không khả dụng | `98dccc10` đủ 10 phân công, 9 đánh giá cũ và 1 chưa kiểm tra, không bịa điểm hay ngày |
| 6 | `1a71c90e` thiếu mô tả, chưa kết luận | `bd485de9` giữ yêu cầu 30 giao dịch và nhật ký sandbox, phân biệt mô tả và tiêu chí chính thức |

Hai đợt có 59 và 39 biên nhận, chi phí ghi nhận lần lượt 0,03312 và 0,02435 USD. Đợt đầu thiếu hai biên nhận, chưa tính phí các yêu cầu đó. Cả hai đợt giữ nguyên số dòng và digest của dự án, việc, phụ thuộc, blocker và đánh giá.

Đợt thứ ba nhóm cạnh theo nguồn, 50 biên nhận, 0,03630 USD. Cả sáu lượt trả lời, digest giữ nguyên. Ca 1 `93a9be6b` tách đúng nhánh QR nhưng khẳng định quá mức rằng các việc khác đã dừng. Ca 2 `4f8eeb06` khôi phục đúng 1+5 và 2+3 nhưng quy mọi chậm trễ cho sandbox. Ca 3 `6e8cbe62` đếm đúng đường lại nói chỉ cần một đầu vào để hoàn tất. Ca 4 `6ce7e8c8` không bịa ngày ra mắt nhưng suy diễn đây là lịch cấp đầu tiên. Ca 5 `08da9f8e` nêu đúng 6 đánh giá cũ và 4 việc chưa kiểm tra. Ca 6 `1ae9c5a7` giữ hai yêu cầu sandbox nhưng nối sai kiểm thử đầu cuối sang lịch sử thu ngân.

### Bản cuối

Bổ sung điều kiện bắt buộc đủ đầu vào ngay tại từng điểm hội tụ. Tách khả năng ảnh hưởng theo phụ thuộc khỏi nguyên nhân đã được xác nhận tại một việc. Mỗi ca chỉ chạy một lần trên bản này.

| Ca | Run | Giây | Đọc tay |
|---|---|---:|---|
| 1 | `e0020ecb` | 72 | Đúng 10 việc, 3 xong, 7 trễ, 11 cạnh, 1 blocker mở và nhánh QR riêng. Đã phân biệt nguyên nhân của callback là suy luận. Vẫn đồng nhất chưa thể hoàn tất với chưa thể bắt đầu. |
| 2 | `d9138420` | 65 | Đúng hai nhánh và các tổng trong bảng. Phần cuối gọi yêu cầu dữ liệu sandbox là phụ thuộc trực tiếp của kiểm thử, dễ hiểu thành một cạnh trái với bảng. |
| 3 | `35312a8b` | 82 | Đúng 2/3 và 3/3, cần đủ đầu vào, không báo thiếu trang. Một câu phụ về blocker dùng 5 việc còn lại mà không ghi rõ đang loại đích triển khai. |
| 4 | `d4a298d6` | 65 | Giữ ba ngày là ước lượng, mốc 22/12 đã trễ, không bịa ngày mới. Đề xuất chuẩn bị bằng giả lập và nói rõ cần duyệt nếu giảm phạm vi. Ngày cạnh ba việc đã xong chưa ghi rõ là hạn. |
| 5 | `af5a8090` | 91 | Đủ 10 phân công. Ghép theo ID và phiên bản xác nhận đúng 9 đánh giá cũ, riêng triển khai thử chưa kiểm tra. Không đoán ngày. Vẫn gọi cả 7 việc là điểm nghẽn dù chỉ có một blocker mở. |
| 6 | `1f2a0584` | 83 | Giữ 30 giao dịch, nhật ký, phân biệt mô tả với tiêu chí chính thức. Nêu đúng đối soát trước lịch sử và lịch sử trước nghiệm thu ở hai đoạn khác nhau. Chỉ đề xuất chuẩn bị bằng giả lập. |

Bản cuối có 6/6 lượt trả lời, 41 biên nhận với chi phí khoảng 0,02687 USD. Cả hai nhóm ca 1–3 và 4–6 giữ nguyên digest năm bảng nghiệp vụ. Không có biên nhận thay đổi lịch, hạn hay blocker. Tất cả lượt live T8 cộng lại có 26 phiên, chi phí đã ghi nhận khoảng 0,12065 USD. Không dùng số phiên trả lời để kết luận độ đúng.

**Quyết định** · Giữ phạm vi thử nghiệm. Chưa đủ căn cứ mở rộng. Khi đối chứng ở T9, chấm lại riêng việc suy diễn nguyên nhân, phân biệt yêu cầu dữ liệu với cạnh trực tiếp và độ phủ điểm. Ghi nhận cả các câu phụ trái với bảng số liệu. Không dùng regex hoặc so khớp câu văn để quyết định đạt.

## Kiểm thử và giới hạn tương thích

- Trong quá trình sửa, 2.179 bài AI ngoài live đã qua. Sau lần sửa cuối, 507 bài đúng phạm vi kế hoạch gồm cả checkout đã qua. Đánh giá Orchestrator bằng mock đạt 12 ca, 0 vi phạm. Ruff, kiểm tra định dạng, Pyright AI và backend đều đạt. Các script pytest và Pyright trong môi trường ảo trỏ đến đường dẫn checkout cũ, nên dùng Python của môi trường để chạy module.
- PostgreSQL riêng đạt 40 bài và bỏ qua ba ca dùng bộ đếm. Chạy lại đúng ba ca với đường dẫn tài nguyên DeepSeek 1017 cục bộ, cả ba đạt. Phép đo này chỉ áp dụng cho fixture 1017.
- Giao diện đạt 54 bài trong hai file test, TypeScript và ESLint đều đạt.
- Backend ngoài integration có 3.305 bài qua và 4 lỗi thiết lập chung ở `old_pin_json`. Đã tái hiện cùng hash `a025c287…` khi nạp lại ba module runtime liên quan từ `a83d20f`. Thay riêng hợp đồng delegation bằng bản `db58f7d` trong tiến trình kiểm thử thì `test_pin_roundtrip` đạt. Schema công cụ hiện tại có thêm `evidence_set_ref`. Giữ nguyên kiểm tra hash `ef7a6261…`. Chưa xác minh được việc tiếp tục pin lịch sử trước thay đổi schema đó. Kiểm thử chọn v17 cho lượt mới và tiếp tục v16 cùng hợp đồng hiện tại đều đạt.

Chạy lại từ checkout chính. Lệnh PostgreSQL cần `APP_DATABASE_URL` trỏ tới DB thử riêng đã áp dụng migration.

```bash
(cd ai && .venv/bin/python -m pytest -q -m 'not live_provider' \
  tests/runtime/test_tool_loop_history.py tests/runtime/test_tool_loop_budget.py \
  tests/runtime/test_specialist_tool_loop.py tests/test_work_live.py tests/test_checkout_history.py \
  src/work_management_ai/agents/orchestrator/tests/{test_tool_loop,test_work_projection}.py)
(cd backend && .venv/bin/python -m pytest -q tests/test_orchestrator_driver_admission.py -k adaptive_work)
(cd backend && RUN_POSTGRES_INTEGRATION=1 \
  APP_AI_DEEPSEEK_ASSETS="$HOME/.cache/workagentive/deepseek-v4.1-flash-1017" \
  .venv/bin/python -m pytest -q tests/test_orchestrator_tool_loop_worker_integration.py \
  tests/test_phase4_context_permissions.py)
(cd frontend && pnpm test src/features/assistant/{blocks/blocks,assistant-shell}.test.tsx && pnpm typecheck && pnpm lint)
```
