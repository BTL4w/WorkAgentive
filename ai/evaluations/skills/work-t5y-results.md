# T5.y · Work 1.7 đánh giá tiến triển theo mục tiêu

Mốc so sánh là commit `8645463` trên `main` với [T5.x](work-t5x-results.md). Bản thử nghiệm ngày 22/12/2026 chỉ được kích hoạt qua policy cho `work-investigation-v4`.

## Ngân sách

- [Manifest](../../src/work_management_ai/agents/work_intelligence/agent.v1_7.yaml) đặt ngưỡng mềm 20 cho Work. Trần toàn run là 24 lượt, gồm handoff, đọc và xác minh. Nếu đã dùng một handoff thì Work còn tối đa 23. Các run cũ giữ trần 12. Khi tạo pool lớn hơn 12, [repository](../../../backend/app/modules/assistant/adapters/session_repository.py) đối chiếu release và phiên bản Work với pin đã lưu dưới khóa của run.
- Cho phép tối đa 7 lượt model của Work 1.7, gồm tối đa 6 lượt đề xuất và một lượt kết luận. Mỗi lượt đề xuất tối đa 4 lệnh, chạy tối đa 2 đồng thời. Giới hạn thời gian 90 giây, token và tổng số lượt model của run giữ nguyên. Lỗi, sửa đề xuất và retry có thể làm giảm số lần đọc thực tế.
- Ngưỡng mềm tính cả lượt xác minh đã dự phòng. Với 2 lượt đọc dự án và 9 lượt đọc Risk, chi phí đã cam kết là 20 vì còn 9 lượt xác minh. Đọc và xác minh task thứ 10 cần thêm 2 lượt.

## Quyết định tiếp tục

Trong [vòng lặp Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py), mỗi lệnh đọc của 1.7 kèm trường `investigation`. Model nêu câu hỏi chưa giải quyết, thông tin dự kiến thu được và đánh giá nhóm trước. `START` chỉ dùng ở nhóm đầu. `ADVANCED` cần ID của lệnh thành công trong nhóm gần nhất. `NO_GAIN` cho phép đổi hướng trong ngưỡng. Khi đã chạm 20, muốn đọc thêm phải có cả đánh giá tích cực và tiến triển do runtime quan sát qua tài nguyên, phiên bản hoặc độ phủ. Model có thể kết luận sớm ở bất kỳ lượt nào.

Runtime bỏ metadata đánh giá trước khi nhận diện lệnh trùng và gọi backend. Thay đổi lý do đọc không tạo lệnh mới. Hai nhóm không có tiến triển dữ liệu liên tiếp hoặc hai đánh giá không tiến triển liên tiếp sẽ dừng. Nguồn viện dẫn không hợp lệ bị từ chối. Runtime kiểm tra được nguồn thành công và tiến triển của cả nhóm. Model vẫn có thể đánh giá sai mức độ liên quan của một nguồn có thật. Chưa có đánh giá chất lượng bằng model live.

## Đối chứng

| Ca giả lập | Kết quả |
|---|---|
| Câu hỏi đơn giản | 2 lượt model, 1 lượt đọc |
| Chỉ cấp 20 | 9 task Risk có bước xác minh, tổng 20 |
| Cấp 23, có tiến triển | 10 task Risk có bước xác minh, tổng 22 hoặc 23 tùy số lượt đọc dự án |
| Viện dẫn sai hoặc báo không tiến triển ở ngưỡng 20 | Không đọc task thứ 10, không công bố kết quả chưa xác minh |
| Đổi mô tả, lặp cùng truy vấn | Chỉ 1 lần gọi backend |
| Hai đánh giá không giúp mục tiêu dù có dữ liệu mới | Dừng trước lần đọc thứ 3 |

Các [fixture](../../tests/test_work_live.py) đo thực thi và tính phí. Các task không có điểm Risk lưu sẵn. Số lượt xác minh không chứng minh có thêm điểm số hay câu trả lời tốt hơn.

## Triển khai và quay lui

Áp dụng [migration 0064](../../../backend/alembic/versions/0064_work_goal_recovery.py) trước khi cho phép v4. Đã thử nâng cấp, quay lui và nâng lại trên PostgreSQL cô lập. Các [ca đổi worker](../../../backend/tests/test_skill_decisions_integration.py) kiểm tra pool ban đầu, tiếp tục trước lần gọi model và dừng khi chưa thể xác định kết quả của lần gọi trước. Để quay lui, ngừng nhận v4, chờ job đã ghim hoàn tất rồi mới hạ migration hoặc gỡ gói. Chưa bật cho tổ chức thực.
