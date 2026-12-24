# Work 1.7 · ID dự án khi nhận bàn giao trực tiếp · 24/12/2026

## Tái hiện

Trong [T6.6](work-t66-live-1214.md), hai lần Work dừng sau khi bị từ chối đọc. Bộ đếm chỉ lấy `task_id`, trong khi `work.search_tasks` dùng `project_id` và `work.read_resource` dùng `reference`. Hai số 0 trong nhật ký cũ không cho biết model có dùng nhầm ID hay không. Không có đối số gốc để tái dựng hai lần cũ.

Chạy lại ca Work → Risk trên main tại `9f3e0f8` cùng các thay đổi đang có trong thư mục làm việc. So sánh trong bộ nhớ trường đích với các ID trong bàn giao, chỉ ghi loại và số khớp. Trong nhóm trước sửa, hai trong ba lượt đã dùng nhầm `reference_id` của bàn giao thay cho `resource_id` dự án ngay bước đầu. Bốn lần từ chối đều khớp ID nội bộ của dự án, gồm hai lần tìm task và hai lần đọc dự án. Một lượt tự sửa ở bước hai.

## Thay đổi

[WorkInvestigation](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) chỉ đưa `resource_type`, `resource_id` và `version` của mỗi tham chiếu vào ngữ cảnh Work 1.7, giống cách đã dùng khi có tập bằng chứng. Runtime vẫn giữ bản đầy đủ để kiểm tra tổ chức, quyền, phiên bản và độ mới. Không đổi phạm vi, không tự thay đối số, không ép chọn tool. Bộ đếm chẩn đoán lấy đúng trường đích cho các kiểu đọc hiện tại và không ghi giá trị.

[Kiểm thử có kịch bản](../../tests/test_work_live.py) gửi ID nội bộ rồi gửi lại ID tài nguyên trên từng tool. Chỉ lần thứ hai được thực thi. Kiểm tra ngữ cảnh gửi model, bản bàn giao gốc, phản hồi từ chối và nhật ký.

## Đo lại

Ba nhóm, mỗi nhóm ba cuộc trò chuyện mới chạy song song qua API ASGI và worker trên bản sao PostgreSQL, Redis riêng. Dùng DeepSeek V4.1 Flash 1214, PrimaLabs MXFP4 qua OpenRouter, ZDR và không chuyển nhà cung cấp. Cùng câu hỏi yêu cầu Work tìm task Kích hoạt sandbox ngân hàng của Sao Mai Checkout, đọc đánh giá đã lưu và giao Risk giải thích bằng tập bằng chứng Work. Chấm riêng việc chọn ID và việc hoàn thành toàn bộ bàn giao.

| Nhóm | Run | Lượt dùng nhầm ID | Work xác minh bằng chứng | Risk chạy đúng đích |
|---|---|---:|---:|---:|
| Trước sửa | f130b0bc, 4f309f09, 0d656d6a | 2/3 | 2/3 | 1/3 |
| Chỉ lọc context_references | 02bcdd88, 80e9b151, 71573816 | 1/3 | 2/3 | 0/3 |
| Lọc thêm UUID nội bộ trong brief | 7b1f990a, 83372254, e6cbcba0 | 0/3 | 3/3 | 1/3 |

Nhóm giữa cho thấy ID nội bộ còn được chép trong objective. Ở bản cuối, khi UUID trong objective, constraints hoặc expected_result khớp duy nhất với một ID bàn giao, bản hiển thị dùng đường dẫn tới resource_id trong danh sách. ID trùng nhiều tham chiếu được đánh dấu mơ hồ. UUID cũng là ID tài nguyên và UUID ngoài tập được giữ nguyên. Chỉ xét cú pháp UUID và đối chiếu với dữ liệu đã cấp, không phân tích ý định bằng chuỗi.

Kiểm tra lại chín brief đã lưu phát hiện bốn brief có ID nội bộ, cả bốn thuộc hai nhóm đầu. Phát lại qua hàm chiếu mới loại bỏ đúng UUID đó ở cả bốn. Ba brief cuối không chứa ID nội bộ trong mục tiêu ban đầu. Vì vậy chưa thể suy ra hiệu quả riêng của việc lọc brief trên model từ ba lượt cuối.

Hai run 7b1f990a và 83372254 gặp tool_markup rồi đề xuất hai lệnh giao Risk cùng lúc. Cả hai dừng với TOOL_BATCH_REQUIRES_READS, không có lần chạy Risk. Run e6cbcba0 có đúng một child Risk, khớp ID task, phiên bản và fingerprint RISK_CONTEXT, phản hồi sau 54 giây. Câu trả lời nhận diện STALE nhưng kết luận không có điểm được lưu vượt quá dữ liệu quan sát. Kết quả này chỉ xác nhận việc chọn nguồn và thực thi.

72 phản hồi HTTP 200, tổng chi phí ghi nhận 0,01489744 USD. Dấu vân tay của dự án, task, quan hệ, blocker và đánh giá Risk khớp trước và sau cả ba nhóm. Không còn job chờ. Đã tắt tiếp nhận v4 trên bản sao và dừng hai container thử nghiệm.

329 kiểm thử qua trong thư mục làm việc. Ruff và Pyright qua trên hai file Python sửa. Chạy từ thư mục ai.

```bash
uv run --locked python -m pytest -q -m "not live_provider" tests/test_work_live.py src/work_management_ai/agents/work_intelligence/tests tests/runtime/test_evidence_sets.py tests/runtime/test_delegate_agent_v2.py tests/test_orchid.py
```
