# T48 · Mô phỏng chuyển việc giữa các tuần

> Nếu chuyển việc Review của dự án Launch từ tuần 1 sang tuần 2 thì có giảm quá tải không?

Với 32 giờ khả dụng mỗi tuần và việc Review cần 6 giờ, [ca kiểm thử](../../../backend/tests/test_workload_simulation.py) cho kết quả sau.

| Tuần | Tải trước | Tải sau | Giờ vượt trước | Giờ vượt sau |
|---|---:|---:|---:|---:|
| 1 | 36 | 30 | 4 | 0 |
| 2 | 30 | 36 | 0 | 4 |

Tổng quá tải vẫn là 4 giờ. Nếu tuần 2 có 40 giờ khả dụng, tổng quá tải sau khi chuyển giảm về 0. Nếu người phụ trách nghỉ 8 giờ trong tuần đó, 4 giờ quá tải xuất hiện trở lại. Đây là phép so sánh tải. Dữ liệu này chưa đủ để dự báo ngày giao hàng.

## Cách chạy trong ứng dụng

Dùng tài khoản Manager hoặc Admin trong tổ chức đã bật Orchestrator tool loop, Adaptive Planning và Planning Skills. Nêu tên dự án, tên chính xác của công việc đang mở đã có người phụ trách và tuần đích. Tối đa năm việc trong cùng dự án cho mỗi phương án. Có thể dùng số tuần của dự án hoặc tuần ngay sau tuần đã xếp cho công việc. Với lựa chọn thứ hai, tuần kế tiếp phải có số tuần tăng một và ngày bắt đầu cách đúng bảy ngày.

- Orchestrator cung cấp tham chiếu dự án đã xác minh. Planning có thể chọn [công cụ mô phỏng](../../src/work_management_ai/tools/planning/simulate.yaml) trong lượt diễn giải yêu cầu hiện có. Phiên bản 2.6.0 hỗ trợ tra cứu công khai khi được phép. Phiên bản 2.6.1 chỉ dùng nguồn nội bộ. Các phiên cũ tiếp tục dùng phiên bản đã lưu.
- [Planning](../../src/work_management_ai/agents/planning/adaptive.py) chỉ cho phép mô phỏng riêng, trong ngân sách đọc. Kết quả đi qua nhánh chỉ đọc của `planning.explain`. Không gọi `planning.start`, không đổi người, không tạo đề xuất, không ghi lịch và không cấp quyền phê duyệt.
- [Backend](../../../backend/app/modules/people_capacity/adapters/simulation.py) kiểm tra lại thành viên, vai trò, tổ chức và phiên bản dự án trong giao dịch PostgreSQL chỉ đọc. Tên phải khớp duy nhất trong dự án. Backend tự phân giải ID. Nếu thiếu thông tin, trùng tên, công việc đã đóng hoặc tuần đã hoàn tất, không trả số liệu mô phỏng.
- [Bộ tính tải](../../../backend/app/modules/people_capacity/domain/workload_simulation.py) chỉ di chuyển đúng ID được chọn. Tải còn lại gồm cả việc mở ở dự án khác của cùng người trong cùng tổ chức có cùng ngày bắt đầu tuần. Không đưa tên hay ID của các việc khác vào kết quả. Giờ khả dụng tính theo cấu hình riêng của tuần nếu có, sau đó trừ giờ nghỉ.
- Mỗi dòng ghi số giờ đã biết, số việc chưa ước lượng và phần vượt tải trước và sau. `move_indices` trỏ đến các phần tử của `moves`, bắt đầu từ 0. Thiếu giờ khả dụng hoặc ước lượng khiến phần vượt tải tương ứng chưa xác định. Khi đó không công bố tổng vượt tải. Kết quả kèm thời điểm đọc và dấu vân tay của dữ liệu tính toán. Cần đọc lại nếu dữ liệu thay đổi.

## Kiểm tra

Từ thư mục `backend`, dùng PostgreSQL thử nghiệm riêng đã chạy migration cho lệnh cuối.

```bash
uv run --locked pytest -q tests/test_workload_{simulation,calculator,service}.py \
  tests/test_planning_project_context.py tests/test_orchestrator_driver_admission.py \
  tests/test_parallel_t10_audit.py ../ai/src/work_management_ai/agents/planning/tests
RUN_POSTGRES_INTEGRATION=1 uv run --locked pytest -q -m integration \
  tests/test_workload_simulation_integration.py \
  tests/test_orchestrator_tool_loop_worker_integration.py \
  tests/test_retrieve_specialist_worker_integration.py
```

Các ca Planning dùng phản hồi model giả lập để kiểm tra quyền chọn hoặc bỏ qua công cụ, phiên bản cũ, ngân sách, sai tham chiếu và xung đột với thao tác tạo bản nháp. Ca PostgreSQL kiểm tra dữ liệu thật trong môi trường thử nghiệm, bao gồm thu hồi vai trò, truy cập khác tổ chức, phiên bản cũ, tải ở dự án khác và thay đổi giờ khả dụng. Các ca này không đo tỷ lệ tự chọn công cụ của Luna hoặc Terra.
