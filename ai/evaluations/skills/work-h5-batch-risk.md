# H5 · Đọc điểm Risk theo nhóm trong Work 1.7

[H6](work-h6-answer-review.md) đo tiếp từ yêu cầu của người dùng tới câu trả lời đã lưu, trên cả hai bộ đánh giá còn hiệu lực và đã cũ.

27/12/2026 · [Đối chứng H4](work-h4-call-profile.md) · [Nhật ký H5](work-h5-trials.csv)

**Cả 3 lượt ca 5 đều kiểm tra và xác minh đủ 10 việc**, kể cả lượt đọc dự án, danh sách việc, đồ thị và blocker trước khi yêu cầu điểm. H4 đạt 1/3. Mỗi lượt vẫn có tối đa 22 thao tác công cụ trong phép thử.

| Ba lượt ca 5 | Việc xác minh | Lượt công cụ | Lượt model | Token vào / ra | Giây HTTP | USD |
|---|---|---|---|---:|---:|---:|
| [H4 A](work-h4-trials.csv) | 9, 9, 10 | 21, 22, 21 | 2, 3, 1 | 60.420 / 6.860 | 29,031 | 0,003823476 |
| H5 | 10, 10, 10 | 15, 12, 12 | 4, 2, 1 | 69.595 / 6.358 | 27,015 | 0,003763477 |

Tổng lượt công cụ giảm từ 64 xuống 39. Model gọi thêm một lượt và chi phí gần như giữ nguyên. Cùng ba đường đọc của H4 khi dựng lại ngoại tuyến, H5 cần lần lượt 14, 15 và 12 lượt công cụ. Khác biệt giữa hai phép đo đến từ lựa chọn nguồn của model.

## Giới hạn của phép đo

Giữ cấu hình H4 với [bộ dữ liệu Checkout](ablation/work_live.py), câu hỏi gốc ca 5 về phân công, điểm đã lưu và dự báo trễ hạn, Work 1.7, DeepSeek V4.1 Flash 1214 trên Morph FP8 qua OpenRouter, ZDR và reasoning low. Tất cả việc đều đã phân công và có trạng thái Risk giả lập `UNAVAILABLE`. Mỗi lượt có 10 ID khác nhau, 10 lần kiểm tra fingerprint tương ứng và **0 điểm có thể công bố**. Ca 1 hỏi tổng quan không gọi Risk. Cả bốn lượt có 9/9 biên nhận HTTP với chi phí 0,005284207 USD.

Cột `decisions` ghi đề xuất của model. `scores` là quyết định kiểm tra toàn bộ. Chỉ các thao tác thực thi mới tính vào `tools`. Hai cột `groups` và `grouped_tasks` ghi số lần đọc nhóm và số việc trong nhóm. Thử nghiệm chạy riêng Work với gateway thật. Chưa đo câu trả lời cuối của Orchestrator, thời gian toàn hệ thống hay độ ổn định trên dự án khác. Sau phép đo, kiểm thử ngoại tuyến bổ sung đối chiếu giá trị từng điểm với kết quả xác minh. Giữ nguyên cấu hình phát hành.

## Phạm vi và xác minh

[Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) chỉ gom các việc chưa thử khi model yêu cầu `check_all_task_risks=true` và có danh sách đầy đủ của một dự án. Runtime lấy ID từ các trang đã xác thực. Lời gọi trực tiếp của model giữ đầu vào một việc. Danh sách trống không cần đọc Risk, một việc dùng đường đọc đơn.

- [Hợp đồng risk.read@1](../../src/work_management_ai/tools/risk/contracts.py) nhận thêm nhóm 2–20 ID khác nhau. [Backend](../../../backend/app/modules/assistant/adapters/risk_tools.py) xác định lại người dùng, kiểm tra quyền cho từng việc qua `read_many` trong một giao dịch. Thiếu quyền ở bất kỳ việc nào thì từ chối cả nhóm. Chỉ trả điểm khi trạng thái là `READY` và phạm vi là `MANAGER`.
- Một lượt đọc danh sách, một lượt đọc nhóm và 10 lần xác minh riêng tốn 12 lượt. Mỗi lần xác minh giữ biên nhận riêng. Work kiểm tra ID, phiên bản, fingerprint, trạng thái, quyền xem và giá trị điểm. Nếu nhóm sai hoặc quyền bị thu hồi khi xác minh, Work không công bố các dòng đó.
- Nếu chỉ đủ ngân sách cho một phần danh sách, Work giữ chỗ xác minh trước khi đọc và báo `WORK_RISK_INCOMPLETE`. Dữ liệu chưa kiểm tra vẫn được phân biệt với việc đã kiểm tra nhưng chưa có điểm.

## Kiểm tra lại

Từ thư mục `ai`, chạy kiểm thử ngoại tuyến cho đường đọc trực tiếp, yêu cầu sau khi đọc thêm nguồn, điểm bằng 0, dữ liệu cũ, sai ID, thiếu hàng, quyền bị thu hồi và giới hạn ngân sách.

```bash
.venv/bin/python -m pytest -q tests/test_work_live.py -k 'score or risk'
```

Từ thư mục `backend`, dùng PostgreSQL thử nghiệm đã cập nhật migration và đặt `APP_DATABASE_URL` tới cơ sở dữ liệu đó. Kiểm thử tạo một đánh giá đã lưu với điểm 83 bằng model giả lập, kiểm tra quyền quản lý, nhân viên, việc ngoài phạm vi và xác minh từng fingerprint.

```bash
RUN_POSTGRES_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_assistant_risk_integration.py -k group_revalidates
```
