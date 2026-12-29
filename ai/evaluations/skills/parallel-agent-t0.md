# T0 · Đối chứng bàn giao tuần tự

Ngày 29/12/2026, nhánh `main`, SHA `6f598dd9d193c7a4476b1f431377fa06a9aa4ad9`. Checkout sạch lúc bắt đầu. Thay đổi cục bộ chỉ gồm kế hoạch, chương trình đo, kiểm thử và kết quả T0. Không sửa mã ứng dụng, prompt, quyền hay ngân sách.

**Quyết định sau T0** — Bắt đầu thiết kế T1. Giữ bàn giao tuần tự. Các ca đếm việc đã chạy được trên hai dự án. Tuy nhiên, khi đọc riêng một quan hệ phụ thuộc, quyền xem của người dùng có thể rộng hơn phạm vi giao cho một nhánh.

## Điều kiện đo

[Chương trình đo](../../../backend/tests/parallel_t0.py) tạo dữ liệu mới trên PostgreSQL 16.2 riêng, migration `0064_work_goal_recovery`. Manager được xem Pilot A và Pilot B, mỗi dự án có hai việc đang làm. A1 và A2 có đánh giá 75 điểm gắn với hai nguồn task riêng, tạo qua RiskService. Pilot X thuộc tổ chức khác. Mỗi lượt có hội thoại, run và khóa idempotency mới. Mọi kết quả đọc đều lấy từ dịch vụ của ứng dụng.

| Thành phần | Cấu hình |
|---|---|
| Driver | `tool_loop`, contract 2.1, `delegate_agent@2`, `work-investigation-v4` |
| Orchestrator | 2.0.0, `orchestrator-tool-loop.v21`, manifest `76c8655ec79f39d16d37413600cdbc634553d6979ac37379fea5114f10f171ca` |
| Work | 1.7.0, manifest `570b464e630797e88917473d21eb63b1891234bd07d75c4cf6021c25d6c3d3b5` |
| Risk | 1.2.0, manifest `be87b3d5c986e3c3405a61c1dd3e19ba196452714f1b2132b343fbc381fba44a` |
| Model | `mock` của ứng dụng tại SHA trên, không có endpoint mạng. Quyết định dựng sẵn. Mỗi lần gọi ghi giả lập 500 token vào, 80 token ra, 0 USD. |
| Locale và múi giờ | `en`, worker UTC, máy chạy Asia/Ho_Chi_Minh |
| Giới hạn | 8 lượt model gốc, 24 lượt model chung, 6 handoff, 24 tool theo [release](../../../backend/app/modules/assistant/adapters/tool_loop_runtime.py), 48.000/8.000 token vào/ra, 4 segment × 180 giây, tối đa 720 giây hoạt động, 1 retry và 1 repair theo hợp đồng |

## Kết quả

[Biên nhận](parallel-agent-t0.jsonl) ghi thời gian thực bằng đồng hồ đơn điệu. Thời gian toàn lượt tính từ khi worker bắt đầu nhận job đến khi xử lý xong, không gồm tạo hội thoại, xếp hàng, gọi model qua mạng hay truy vấn hậu kiểm. Thời gian nhánh tính trong `BackendDelegationTool.execute`, gồm kiểm tra và thực thi. Ghép bằng run ID, invocation ID và child ID. Đối chiếu thứ tự sự kiện trong nhật ký và xác nhận các khoảng thực thi không chồng lấn. Không ghép theo thời điểm tạo bản ghi vì đồng hồ hệ thống có thể bị hiệu chỉnh.

| Luồng tuần tự | Trung vị worker (ms) | Trung vị từng nhánh theo thứ tự (ms) | Model gốc / tổng | Tool kể cả handoff | Handoff | Token mô phỏng vào / ra |
|---|---:|---|---:|---:|---:|---:|
| work-work | 6108 | WA 584 → WB 582 | 6/6 | 6 | 2 | 3000/480 |
| dependent | 4965 | WA 524 → R1 580 | 5/6 | 6 | 2 | 3000/480 |
| risk-risk | 7350 | WA 549 → R1 565 → R2 649 | 6/8 | 9 | 3 | 4000/640 |
| work-risk | 8424 | WA 608 → WB 591 → R1 626 | 7/8 | 9 | 3 | 4000/640 |

Trong 12 lượt tuần tự hợp lệ (3 lượt mỗi ca), cả 30 nhánh trả đúng nguồn. Cả 12 lượt hoàn thành bước tổng hợp và duyệt, không cần retry hay sửa quyết định. Ca dùng nhiều lượt gốc nhất cần 7/8 lượt, tính cả tổng hợp và duyệt. Ba lần Work chuẩn bị ở các ca kiểm tra nhóm cũng trả đúng nguồn. Không phát sinh phí nhà cung cấp.

WA và WB là các lần Work đọc A và B. R1 và R2 là các lần Risk giải thích A1 và A2. Với Risk + Risk, phải chạy WA trước để có hai tham chiếu. Với Work + Risk, WA cung cấp tham chiếu cho R1, sau đó chỉ WB và R1 có thể độc lập. Ca WA → R1 luôn có phụ thuộc. Hai lần khám phá dự án trong ca Work + Work cũng được gọi tuần tự.

Mỗi lượt hợp lệ đều kiểm tra đích, trạng thái và nguồn của từng nhánh từ `agent_runs`. Với Risk còn kiểm tra điểm, nguồn task có phiên bản và không dùng fallback. Kiểm tra số lần gọi, token và việc đóng các khoản cấp qua `orchestration_usage`. Bản trả lời và quyết định duyệt là dữ liệu dựng sẵn. Chưa đo chất lượng chọn nhánh của model thật, chi phí nhà cung cấp, HTTP 400 hay mức giảm độ trễ khi chạy đồng thời. Mẫu nhỏ này chỉ dùng để xác nhận tính khả thi. Ngưỡng 20 lượt mỗi chế độ trong kế hoạch dành cho giai đoạn so sánh bật/tắt.

### Khả năng giảm thời gian chờ

Nếu chỉ cho hai nhánh độc lập chạy trùng thời gian hoàn toàn và giữ nguyên mọi bước khác, thời gian tiết kiệm tối đa trong mỗi lượt bằng thời gian của nhánh ngắn hơn. Chia giá trị này cho thời gian worker của cùng lượt rồi lấy trung vị ba lượt, kết quả là **9,5%** cho Work + Work, **8,1%** cho Risk + Risk và **7,0%** cho Work + Risk. Phép tính loại WA chuẩn bị khỏi cặp nhánh ở hai ca sau.

Các ước tính này đều thấp hơn mục tiêu 20% trong điều kiện mô phỏng. Khi đo bật/tắt ở T4 cần tách riêng thời gian gọi model, số lượt Orchestrator giảm được và thời gian xử lý của từng specialist. Mạng, độ trễ model và tranh chấp tài nguyên có thể làm kết quả thay đổi.

### Các ca bị chặn

- Hai Work, hai Risk khác task, Work + Risk độc lập, hai Risk cùng task, Work + tool đọc, Work + đích chưa xác minh và Work + Planning đều bị chặn trước khi ghi yêu cầu của nhóm. Mỗi nhóm có một lượt sửa quyết định. Ba ca Risk có một Work chuẩn bị trước nhóm. Không nhánh nào trong nhóm bị từ chối tạo child run.
- Lời gọi riêng dùng ID dự án X làm tham chiếu chưa công bố bị từ chối với `DELEGATION_CONTEXT_DENIED`. Ledger tính một handoff nhưng không tạo child run. Kiểm thử backend riêng xác nhận tra cứu và liệt kê X không trả bản ghi.
- [Runner](../../src/work_management_ai/agents/orchestrator/runner.py) kiểm tra nhóm trước dispatch. [Pipeline](../../src/work_management_ai/runtime/tool_pipeline.py) chỉ cho nhóm đọc gồm bốn tool khám phá dự án, ngữ cảnh dự án, người dùng và khả năng agent. Việc từ chối cả nhóm hiện nay chưa chứng minh có kiểm tra sự độc lập giữa các nhánh.

## Giới hạn phạm vi cần xử lý tại T1

[Kiểm thử PostgreSQL](../../../backend/tests/test_parallel_t0_integration.py) tạo hai dự án B và C cùng quyền xem và một dự án X ngoài tenant. Đối chiếu riêng hàm kiểm tra đích của [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) với [WorkToolExecutor](../../../backend/app/modules/assistant/adapters/work_tools.py). Test mô tả trạng thái hiện tại. Khi triển khai T1 cần kiểm tra riêng đường gọi đơn và đường có khóa dự án.

| Nhóm đọc | Kết quả hoặc giới hạn |
|---|---|
| `read_project_tasks`, `search_tasks` | Đích dự án khác bị loại ở Work. Hai trang của B chỉ trả hai ID thuộc B. Tìm tên việc của C trong B không có kết quả. |
| `read_project_dependencies`, `read_project_blockers` | Kiểm tra ID dự án. Danh sách quan hệ trong B không trả cạnh thuộc C. Bộ đọc [quan hệ](../../../backend/app/modules/work/planning/adapters/manual_repository.py) lọc cả hai đầu theo dự án khi có project ID. |
| `read_dependency_graph`, `read_blockers`, `risk.read` | Với một project đã ghim, Work giới hạn task theo bản ghi quan sát. Đã thử đích đồ thị ngoài dự án. Risk dùng bộ đọc riêng và cần kiểm tra lại nguồn khi mở rộng. |
| `read_my_tasks`, `recall_evidence` | Work loại danh sách cá nhân khi đã có dự án. Recall dựa vào đích đã quan sát và xác minh lại bằng chứng. Cần truyền khóa dự án qua cả hai đường nếu cho phép trong nhóm. |
| `read_resource` | Trong ca thử, kiểm tra đích theo dự án B chấp nhận ID của cạnh C1 → C2 và bộ đọc riêng trả cạnh này cho manager có quyền cả hai dự án. Cần xác minh dự án của cả hai đầu và task sở hữu tiêu chí nghiệm thu. Test này kiểm tra ranh giới đọc, không kết luận dữ liệu ngoài tenant đã bị công bố. |

T1 cần gắn phạm vi do runtime xác minh với từng nhánh và kiểm tra lại ở bộ đọc dữ liệu. T2 cần cấp ngân sách nguyên nhóm. [Cách cấp hiện tại](../../src/work_management_ai/runtime/delegation.py) tính phần cấp từng child từ số dư, giữ chỗ cho tổng hợp và có thể giữ thêm một lượt sửa. Hai lần đọc số dư độc lập không chứng minh đủ ngân sách cho cả nhóm. Work 1.7 đã có khôi phục nội tuyến. Risk 1.2 chưa nằm trong danh sách đó.

## Tái hiện

Từ gốc repo, dùng môi trường đã đồng bộ của từng dự án. Đặt `APP_DATABASE_URL` tới **PostgreSQL thử nghiệm riêng có thể xóa**. Chương trình tạo các tổ chức và bản ghi thật trong cơ sở dữ liệu thử nghiệm, không tự xóa. Dùng một cơ sở dữ liệu mới cho mỗi lần đo.

```bash
(
  cd backend
  export APP_ENVIRONMENT=test RUN_POSTGRES_INTEGRATION=1
  .venv/bin/python -m alembic upgrade head
  .venv/bin/python -m tests.parallel_t0 > /tmp/parallel-agent-t0.jsonl
  .venv/bin/python -m pytest -q tests/test_parallel_t0_integration.py
)
(cd ai && .venv/bin/python -m pytest -q tests/test_parallel_delegation_t0.py)
```

[Kiểm thử ngoại tuyến](../../tests/test_parallel_delegation_t0.py) đọc bộ biên nhận đã lưu trong repo và dựng lại hai nhóm bị từ chối bằng runner. ID và thời gian thay đổi khi đo mới.
