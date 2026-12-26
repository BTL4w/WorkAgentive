# H1 · Kiểm tra đánh giá Risk của từng việc trong dự án

[H5](work-h5-batch-risk.md) cập nhật cách đọc điểm theo nhóm. Các số liệu dưới đây thuộc phiên bản trước H5.

[T7](work-t7-risk-coverage.md) và [giai đoạn G](v18-synthesis.md) cho thấy Work có thể kết thúc sau khi mới đọc 6 hoặc 9 đánh giá trên 10 việc. Kiểm tra nguồn chỉ xác nhận đã dùng Risk. Việc gọi theo từng nhóm còn phụ thuộc cách model chọn ID, chia nhóm và dành ngân sách cho xác minh.

## Hành vi

Work 1.7 cho phép model chọn `check_all_task_risks=true` trong [quyết định cuối](../../src/work_management_ai/agents/work_intelligence/contracts.py) khi người dùng yêu cầu điểm đã lưu của mọi việc. Lựa chọn này đòi hỏi `exhaustive=true` và cả hai nguồn `work__read_project_tasks`, `risk__read`. Mặc định là false. Câu hỏi về nguy cơ chậm tiến độ hoặc một việc riêng vẫn có thể dùng các lượt đọc thông thường. Không phân loại câu hỏi bằng chuỗi hay regex.

[Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) ở H1 chỉ đưa lựa chọn vào schema khi có một dự án đã xác định trong bàn giao, không giới hạn vào việc cụ thể, đã đọc hết danh sách không lọc theo người nhận và vẫn có công cụ Risk. Không lấy ID từ mô tả hay từ các đầu mút phụ thuộc. Các bản Work cũ giữ hợp đồng trước. Không cần bật v18 để dùng H1.

Khi model chọn kiểm tra toàn bộ, runtime đọc tuần tự các việc còn thiếu qua `risk.read@1` trong phạm vi hiện tại. Không đọc lại việc đã thử trong bước bổ sung, kể cả lần đọc bị từ chối. Từng lượt đọc vẫn kiểm tra quyền và ngân sách. Mỗi kết quả thành công giữ một lượt để xác minh phiên bản và fingerprint trước khi trả bằng chứng. Không tính lại điểm hay ghi đánh giá. Điểm chỉ hiện khi trạng thái và quyền cho phép.

Nếu không đủ lượt hoặc có lần đọc bị từ chối, trả `WORK_VERIFIED_EVIDENCE_ONLY` với mã `WORK_RISK_INCOMPLETE` cùng giới hạn phạm vi khi có thể xác minh các dòng đã đọc. Nếu danh tính việc không khớp hoặc xác minh thất bại, không xuất tập bằng chứng đó. Khi tổng hợp, kiểm tra `visible_task_risk.unchecked` và `risk_context_in_call` trên từng việc. Đã kiểm tra không đồng nghĩa có điểm công bố.

[H4](work-h4-call-profile.md) bổ sung lựa chọn ngay trước lượt đọc đầu tiên nếu bàn giao chỉ có một dự án và model chỉ yêu cầu danh sách việc cùng điểm đã lưu. Runtime tự đọc danh sách trước khi lấy bất kỳ điểm nào. Những giới hạn về phạm vi, xác minh và ngân sách vẫn áp dụng.

## Kết quả kiểm thử ngoại tuyến

| Tình huống trong [kiểm thử Work](../../tests/test_work_live.py) | Kết quả |
|---|---|
| Đã đọc 0, 6 hoặc 9 Risk sau danh sách và blocker | Đủ 10/10, mỗi ID được đọc và xác minh một lần, tổng 22 lượt công cụ. Không thêm lần gọi model sau quyết định. |
| Danh sách chia hai trang, mỗi trang 5 việc | Chỉ có lựa chọn sau trang hai. Khi chọn, đủ 10/10 với 22 lượt. Khi không chọn, chỉ có 2 lượt danh sách. |
| Trạng thái hỗn hợp, gồm điểm 0, STALE, PENDING, UNAVAILABLE, READY thiếu điểm và phạm vi cá nhân | 10/10 được kiểm tra với 21 lượt. Chỉ một điểm 0 được công bố. |
| Ngân sách 20 lượt, gồm một lượt danh sách | 9/10 với 19 lượt. Không dùng lượt lẻ để đọc khi không còn chỗ xác minh. |
| Một lần đọc bị từ chối | 9/10 với 20 lượt. Không tự thử lại việc bị từ chối. |
| Đổi ID trả về hoặc bị từ chối khi xác minh | Dừng với WORK_CONTEXT_CHANGED, không xuất bằng chứng. |

Giới hạn hiện tại vẫn áp dụng. Khi ngân sách là 22 lượt, đọc hơn hai nguồn khác sẽ không còn đủ cho 10 lần đọc và 10 lần xác minh. Nếu model bỏ qua lựa chọn, hết thời gian hoặc phải thu gọn kết quả, có thể vẫn thiếu dữ liệu. [Đối chứng live ngày 27/12](v19-live.md) ghi nhận 9/10 việc được đọc và xác minh ở cả sáu lượt ca 5. Mỗi lượt Work dùng 3–4 lần đọc ngoài Risk nên không đủ chỗ cho cặp đọc và xác minh thứ mười. Chưa xác định tỷ lệ model chọn kiểm tra toàn bộ từ những kết quả này.

## Chạy lại

Dùng PostgreSQL kiểm thử riêng đã áp dụng migration cho lệnh backend.

```bash
(cd ai && .venv/bin/python -m pytest -q -m 'not live_provider' tests/test_work_live.py src/work_management_ai/agents/work_intelligence/tests tests/test_work_t9.py tests/test_context_replay.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py tests/test_openai_tool_gateway.py)
(cd backend && RUN_POSTGRES_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_assistant_risk_integration.py tests/test_phase4_context_permissions.py)
```
