# T6.1 · Lưu và khôi phục Evidence Set trong một run

- [RunEvidenceStore](../../src/work_management_ai/runtime/evidence_sets.py) dùng khóa gồm RunScope do runtime cấp (tổ chức, thành viên, cuộc trò chuyện, lượt, run) và invocation_id của delegate_agent@2. Mỗi lần giao việc có một tập riêng. ID không cấp quyền đọc.
- Khi chuẩn hóa kết quả Work 1.7, runtime kiểm tra work_grounding và đối chiếu từng dòng với nguồn. Tập chỉ xuất hiện khi nhật ký ghi nhận COMPLETED và có payload kết quả. Kết quả lỗi, chờ xử lý, yêu cầu chuyển tiếp hoặc vượt giới hạn không tạo tập. Dùng lại giao dịch, thời hạn và cơ chế chống ghi trùng của nhật ký PostgreSQL.
- Bản đọc giữ phiên bản agent, ID run con, lý do dừng, nguồn, thời điểm quan sát, dữ liệu đã công bố, giới hạn và read_coverage. Số dòng bị lược không cho phép phục dựng nội dung đã lược. Với truy vấn blocker rỗng, chỉ ghi nhận sự vắng mặt tại thời điểm đọc nếu đã đọc đủ trạng thái ALL cho đúng task.
- Mỗi lần load kiểm tra phạm vi, hạn dùng, fingerprint và xác minh lại quyền cùng độ mới của toàn bộ nguồn. Thiếu bản ghi phù hợp trả về None. Dữ liệu hỏng, hết hạn, thay đổi, bị thu hồi quyền hoặc lỗi xác minh đều chặn đọc. Nguồn còn hợp lệ cũng không chứng minh danh sách hiện tại chưa có bản ghi mới.
- Hợp đồng bàn giao và giới hạn kích thước hiện hành giữ nguyên đến T6.2. Kiểm thử ở [AI runtime](../../tests/runtime/test_evidence_sets.py), [delegation](../../tests/runtime/test_delegate_agent_v2.py) và [PostgreSQL](../../../backend/tests/test_orchestrator_session_log_integration.py).

## Kiểm tra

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
