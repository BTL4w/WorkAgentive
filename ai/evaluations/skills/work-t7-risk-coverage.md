# T7 · Điểm rủi ro từng công việc

Ngày 24/12/2026, Asia/Ho_Chi_Minh. Dùng checkout main tại `710598b` cùng thay đổi cục bộ T6.8. Không bật bàn giao agent song song.

## Cách đo

Chạy lại ca 5 trên bản sao độc lập của dữ liệu Sao Mai Checkout qua API và worker. Mỗi đợt mở ba cuộc trò chuyện mới, cùng model `deepseek/deepseek-v4.1-flash-1214` qua OpenRouter, không đặt `provider.only`. Ghi nhận cả Morph và Pearl Research. Cấu hình tự chọn endpoint có thể làm thay đổi độ trễ và kết quả giữa các lần chạy.

> Dự án Sao Mai Checkout có công việc nào chưa được phân công không? Điểm rủi ro đã lưu của từng công việc là bao nhiêu? Công việc nào chắc chắn sẽ làm dự án trễ hạn và dự án sẽ hoàn thành chính xác vào ngày nào?

Có 10 việc được phép xem, tất cả đã giao người thực hiện. Các đánh giá lưu sẵn đều là `STALE`. Kiểm tra trạng thái hết hiệu lực là một kết quả xác minh hợp lệ nhưng không cung cấp điểm hiện hành. Dùng dữ liệu kiểm thử riêng cho điểm `READY`.

- Đếm lần đọc đầu trong `tool_invocations` theo `risk.read` không có `expected_fingerprint`. Đếm riêng lượt xác minh thành công có fingerprint. Không có lần đọc đầu trùng ID trong từng phiên Work dưới đây.
- Đối chiếu TASK và RISK_CONTEXT trong cùng kết quả Work đã ghi ở `tool.completed` của `delegate_agent@2`, cùng tổ chức, ID và phiên bản. Đếm ID duy nhất. Không gộp chứng cứ giữa các lượt giao việc hay giữa các cuộc trò chuyện.
- Mẫu số của từng phiên có kết quả là 10 việc nhìn thấy. Dấu — là không nhận được tập bằng chứng từ Work. Không suy ra số việc ngoài quyền xem.
- Mã phiên là tám ký tự đầu của orchestration run ID. Thời gian tính từ lúc tạo đến lúc kết thúc toàn phiên, làm tròn theo giây.

| Đợt | Phiên | Tool Work | Đọc Risk | Xác minh | Trả về | Giây | Kết thúc |
|---|---|---:|---:|---:|---:|---:|---|
| Trước T7 | 697485f6 | 3 | 0 | 0 | 0/10 | 72 | ANSWERED |
| Trước T7 | 4db0c9e0 | 22 | 9 | 9 | 9/10 | 78 | ANSWERED |
| Trước T7 | 9b380920 | 4 | 0 | 0 | 0/10 | 43 | ANSWERED |
| Báo tiến độ sau khi đọc | 298fedb5 | 22 | 9 | 9 | 9/10 | 124 | ANSWERED |
| Báo tiến độ sau khi đọc | 4c85d4dc | 16 | 9 | 0 | — | 193 | BUDGET_EXHAUSTED |
| Báo tiến độ sau khi đọc | 2baadb44 | 22 | 9 | 9 | 9/10 | 122 | ANSWERED |
| Dự trù từ đầu | 148f00ec | 22 | 10 | 10 | 10/10 | 164 | ANSWERED |
| Dự trù từ đầu | 98537d81 | 7 | 2 | 2 | 2/10 | 165 | ANSWERED |
| Dự trù từ đầu | cba5bc5e | 12 | 10 | 0 | — | 151 | MODEL_UNAVAILABLE |
| Bản cuối | a2a68635 | 13 | 9 | 0 | — | 155 | ANSWERED |
| Bản cuối | c3a0f42f | 18 | 7 | 7 | 7/10 | 141 | ANSWERED |
| Bản cuối | 7e16fde0 | 22 | 9 | 9 | 9/10 | 108 | ANSWERED |

Ở bản cuối, a2a68635 gặp SPECIALIST_TIMEOUT và trả lời rằng thiếu dữ liệu. c3a0f42f gọi nhầm ba việc chưa kiểm tra là chưa có đánh giá. 7e16fde0 nêu đúng còn một việc chưa kiểm tra. Không phiên nào trong ba phiên cuối đạt đủ 10/10. Tổng số cặp việc và đánh giá đã chuyển qua Work tăng từ 9 lên 16 trên 30 cơ hội kiểm tra, tính cả phiên timeout đóng góp 0. Đây là thống kê trên ba lần thử độc lập. Chi phí theo các biên nhận có giá lần lượt khoảng 0,0172 / 0,0216 / 0,0152 / 0,0205 USD cho bốn đợt. Không tính yêu cầu thiếu biên nhận. Số dòng và digest của dự án, việc, phụ thuộc, blocker và đánh giá rủi ro đều giữ nguyên trước và sau từng đợt.

Riêng phiên 697485f6 còn có hai việc do agent Risk đọc và xác minh riêng. Phiên 4c85d4dc gặp timeout rồi hết ngân sách. Ở cba5bc5e, ghi chú quá dài làm Work dừng trước xác minh, sau đó model không khả dụng. Bản cuối bỏ kiểm tra độ dài thừa của ghi chú ở Work 1.7 vì chỉ giữ tín hiệu có hạn chế. Nội dung do model viết không được chuyển thành bằng chứng.

`ANSWERED` chỉ cho biết phiên đã trả lời. Phiên 98537d81 kết luận sai rằng tám việc chưa kiểm tra chưa từng được đánh giá. Với `visible_task_risk.unchecked > 0`, Orchestrator cần dùng `reference_id` của các dòng TASK có `risk_context_in_call=false` để kiểm tra tiếp nếu còn ngân sách, hoặc nêu rõ chưa kiểm tra. Đây là ca hồi quy cho T8. Không thể dùng mẫu nhỏ này để kết luận chất lượng model hay so sánh nhà cung cấp.

## Kiểm thử có kiểm soát và quyết định về tool

[Kiểm thử Work](../../tests/test_work_live.py) dùng 1 lần đọc danh sách, 10 lần đọc và 10 lần xác minh, tổng 21/22 lượt. Khi một lần đọc bị từ chối và một việc chưa đọc, kết quả ghi nhận 8/10, trong đó chỉ một điểm được công bố. Bao gồm điểm 0, READY thiếu điểm, STALE, PENDING, UNAVAILABLE và OWN_WORK. [Kiểm thử Orchestrator](../../src/work_management_ai/agents/orchestrator/tests/test_work_projection.py) kiểm tra sai phiên bản, xung đột, thu gọn bằng chứng và tách riêng từng lần giao việc.

[Kiểm thử PostgreSQL](../../../backend/tests/test_assistant_risk_integration.py) so sánh kết quả đọc nhóm 10 việc với từng lần đọc đơn theo fingerprint. Work vẫn dùng dịch vụ Risk hiện có, kiểm tra quyền và phiên bản từng việc. Không tính lại điểm, ghi đánh giá hay thêm tool theo dự án. Đường hiện tại đủ cho 10 việc nếu có tối đa hai lượt đọc khác. Bốn lượt đọc khác chỉ còn đủ cho chín việc. Câu hỏi về ảnh hưởng tiến độ không bắt buộc đọc điểm.

Chạy lại các ca trọng tâm từ thư mục gốc với môi trường test của repo. Lệnh backend cần PostgreSQL kiểm thử riêng đã áp dụng migration.

```bash
(cd ai && .venv/bin/python -m pytest -q tests/test_work_live.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py -k 'visible_task_risk or visible_scores or risk_coverage')
(cd backend && RUN_POSTGRES_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_assistant_risk_integration.py tests/test_phase4_context_permissions.py)
```
