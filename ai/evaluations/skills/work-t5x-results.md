# T5.x · Đối chứng ngân sách Work 1.6

Ngày 21/12/2026 · **Bản thử nghiệm có kiểm soát**. Chưa bật cho tổ chức nào. Mốc đối chiếu là `1b71550` cộng [T5](work-t5-sao-mai.md) trong checkout chính. SHA-256 của `git diff -- ai backend` trước T5.x là `e5256574371bbc533539bd153333abadc15d9e4c6cc61c4bdffe8c8f74c3d9a3`. Đã chạy lại 6 test mốc trước khi sửa.

## Điều tra nguyên nhân

Đối chiếu `agent_runs.usage.budget_stop` với `orchestration_usage` trên bản sao PostgreSQL T4. Cả hai run có 12 lượt công cụ. Mỗi lần giao tính một lượt. Số chi bên dưới là số reservation công cụ trong khoảng chạy child, không suy từ số dòng kết quả.

| Ca lịch sử | Đã chi trước child, kể cả handoff | Đã cấp cho child | Phần run còn tự do lúc cấp | Số loop đã tính | Số lần giữ chỗ TOOL trong child | Nhóm đề xuất |
|---|---:|---:|---:|---:|---:|---:|
| 7 | 1 | 8 | 3 | 5 | 2 | 4 |
| 3 | 8 | 4 | 0 | 3 | 1 | 2 |

Cả hai đều có chênh lệch giữa bộ đếm loop và chi phí thực. Trace cũ không đủ để quy mọi chênh lệch cho một loại từ chối cụ thể. Vì vậy thử riêng hai tình huống bằng fixture có kiểm soát, gồm đã chi thật 5 lượt và bị chặn cục bộ trước khi chi. Khi thật sự đã chi 3/4 và không còn ngân sách tổng, đường sửa T5 vẫn cần thiết.

## Hành vi đã triển khai

- [Manifest Work 1.6](../../src/work_management_ai/agents/work_intelligence/agent.v1_6.yaml) ghim chính sách vào phiên bản. Chọn phương án A trong [kế hoạch](work-t5x-implementation-plan.md). Orchestrator hiện không cho chạy song song handoff với lệnh khác. Child nhận tối đa phần tự do còn lại qua allocation hiện có. Nếu đã chi một handoff và chưa chi gì khác thì trần thực tế còn 11. Phần giữ chưa dùng được trả khi đóng. Giữ trần chung và tách riêng ngân sách từng run.
- [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) bắt đầu ở mức thấp hơn giữa 8 và phần đã cấp. Sau nhóm có bằng chứng mới, hoàn tất phạm vi mới hoặc tiến thêm một trang hợp lệ, nhóm tiếp theo được dùng phần dư. Khi không tiến triển, giữ mức đã dùng hoặc mức đầu nếu lớn hơn. Luôn trừ số lượt xác minh Risk còn bắt buộc. Lệnh bị bác tại chỗ vẫn được ghi nhận và tính phí model, không chiếm chỗ đọc của backend.
- Phản hồi đầu tiên thiếu tiến triển nhắc model đổi hướng. Hai nhóm liên tiếp không tiến triển dừng với `NO_PROGRESS`. Đây là giá trị thử nghiệm trong giới hạn 5 lần gọi model của Work. Có thể đổi bằng phiên bản manifest mới. Không tái sử dụng bằng chứng ở child thất bại.
- [Vòng lặp](../../src/work_management_ai/runtime/specialist_tool_loop.py) giữ giới hạn gateway 4 lệnh mỗi phản hồi. Chạy nhóm đã duyệt theo đợt tối đa 2 lệnh, giữ thứ tự ghép kết quả và kiểm tra quyền mỗi lệnh. Khi một đợt lỗi cứng, không khởi chạy đợt tiếp theo. Không đảm bảo giao dịch nguyên tử sau dispatch.
- [Risk](../../../backend/app/modules/assistant/adapters/risk_tools.py) xác minh nhiều snapshot trong một giao dịch. Trước khi đọc, Work giữ một receipt cho mỗi mục. Backend kiểm tra actor, tập task, phiên bản và fingerprint, sau đó ghi riêng kết quả qua recorder. Mỗi kết quả chỉ được lấy một lần. Xác minh lại quyền trước khi công bố. Nếu không có factory, dùng đường kiểm tra từng mục cũ.
- [Adapter PostgreSQL](../../../backend/app/modules/assistant/adapters/session_usage.py) chuyển đúng lỗi cạn số dư khi cấp phát cạnh tranh thành lỗi ngân sách mà runtime hiểu được. Mất lease, sai tổ chức hoặc sai identity vẫn đi theo đường lỗi gốc.

### Khôi phục khi đổi worker

[Migration 0063](../../../backend/alembic/versions/0063_work_adaptive_recovery.py) cho phép Work 1.6 tiếp quản phiên theo cùng điều kiện như 1.4. Không mở cho 1.5. Worker đọc lại số dư thực từ ledger dưới lease mới. Khi dừng sau lúc tải skill và trước khi gọi model, worker kế tiếp hoàn tất với đúng một yêu cầu model của Work. Khi worker cũ đã nhận phản hồi nhưng chưa quyết toán, worker mới dừng với `SKILL_ATTEMPT_UNCERTAIN` và không phát lại yêu cầu.

Đã thử nâng từ 0062 lên 0063, quay về 0062 và nâng lại trên PostgreSQL cô lập. Chạy 0063 trước khi cho phép v3. Khi quay lui, dừng tiếp nhận v3 và chờ các job đã ghim v3 kết thúc trước khi gỡ gói hoặc hạ migration.

## Đối chứng bằng model giả lập

Các nhánh sửa là lựa chọn được lập trình trong fixture. Bảng đo khả năng thực thi, không dự đoán lựa chọn của model thật. Mỗi cặp số là **lượt model / lượt công cụ**, gồm cả xác minh.

| Ca | Work 1.5 | Work 1.6 | Kết quả quan sát |
|---|---:|---:|---|
| Câu hỏi đơn | 2 / 1 | 2 / 1 | Đọc đủ danh sách |
| 3, hai lệnh bị chặn cục bộ, cấp 4 | 4 / 2 | 3 / 3 | Bản mới đọc được cả phụ thuộc và blocker |
| 7, đã chi 5, cần 4, chỉ được cấp 8 | 5 / 6 | 5 / 6 | Cả hai từ chối toàn bộ nhóm rồi chọn lại một lệnh |
| 7, đã chi 5, cần 4, còn đủ ở run | 5 / 6 | 4 / 9 | Cùng có blocker. Bản mới bớt một lượt model nhưng đọc nhiều hơn ba lượt |
| 5, kiểm tra 5 ngữ cảnh Risk | 4 / 7 | 4 / 11 | Kiểm tra và xác minh được 3 so với 5 task. Điểm trong fixture đều không có, không suy ra điểm số |
| A→B→A→B | — | 4 / 2 | Lệnh lặp không chạm backend, dừng và không công bố dữ liệu |
| Đồ thị đã biết các cạnh | — | 5 / 5 | Đọc đầy đủ ba trang mà không nhầm với vòng lặp |

Ca 7 cho thấy đánh đổi chi phí. Có thêm chỗ thực thi chưa chứng minh được chất lượng câu trả lời tăng. Cần T6 để đối chiếu độ phủ và giảm đọc trùng. Ca 8 cần đánh giá riêng chất lượng diễn giải rủi ro ở đầu ra parent. Chưa kết luận về độ chính xác của model thật, giá tiền hoặc p95.

## Đo backend trên bản sao Sao Mai

Đối chiếu cùng actor, cùng snapshot và fingerprint. Đo riêng dịch vụ đọc, tính trung vị ba lượt mỗi cấu hình. Số liệu không bao gồm thời gian gọi model, ghi receipt hay tải bình thường của môi trường phát hành.

| Số task | SQL đọc riêng / nhóm | Thời gian đọc riêng / nhóm (ms) |
|---:|---:|---:|
| 1 | 17 / 17 | 26,6 / 27,7 |
| 2 | 37 / 35 | 63,4 / 59,3 |
| 5 | 97 / 89 | 143,0 / 108,2 |
| 10 | 203 / 185 | 296,6 / 242,6 |

Tập 10 task chỉ dùng để đo dịch vụ. Không thể suy ra một Work child có thể đọc và xác minh 10 điểm trong 12 lượt. Với 4 lượt đọc riêng, mức song song 1, 2, 4 lần lượt mất 241,1 / 239,0 / 249,4 ms sau lượt khởi động, khi máy cũng đang chạy kiểm thử. Dùng 2 để giới hạn tải đồng thời trong thử nghiệm. Chênh lệch này chưa chứng minh mức nào nhanh nhất.

## Kiểm tra và phát hành

- Sau khi sửa khôi phục, 413 test AI qua. Chạy lại riêng bộ manifest sau khi thêm 9 ca âm tính, 31/31 qua. Backend qua 112/112 test trong các nhóm database, skill decisions, usage, assistant risk và driver admission với PostgreSQL cô lập. Ruff và Pyright qua trên các tệp Python thay đổi. Bộ AI đầy đủ không gọi provider đã qua 1.968 test trước bản sửa khôi phục, chưa chạy lại toàn bộ trên bản cuối.
- Xem các lệnh trong [kế hoạch](work-t5x-implementation-plan.md). Test đối chứng nằm ở [Work](../../tests/test_work_live.py), [scheduler](../../tests/runtime/test_specialist_tool_loop.py), [admission](../../../backend/tests/test_orchestrator_driver_admission.py), [ledger](../../../backend/tests/test_orchestrator_usage_integration.py), [Risk](../../../backend/tests/test_assistant_risk_integration.py) và [worker](../../../backend/tests/test_skill_decisions_integration.py).
- Chính sách hiện hành phải cho phép thử nghiệm trên đúng tổ chức, actor, skill và release `work-investigation-v3`. Worker phải có manifest khớp fingerprint. Khi chưa chọn v3, giữ đường hiện hành. Để dừng nhận run mới, ngừng cấp v3 qua chính sách hoặc quay lại release v2. Các run đã ghim vẫn phải có gói tương ứng và qua kiểm tra quyền hiện tại.
- Trước khi mở rộng, chốt chi phí và thời gian cho thử nghiệm live. Trên bản sao cô lập chạy tối thiểu 3 lần mỗi nhánh cho ca 3, 5, 7, 8 với cùng model, mốc dữ liệu và quyền. Đối chiếu chất lượng câu trả lời, số lượt đọc thừa, độ trễ và chi phí. Dừng nếu vi phạm quyền, trần tổng, replay hoặc hoàn tất sai. Chưa gọi nhà cung cấp bên ngoài trong T5.x.
