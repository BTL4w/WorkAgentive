# Xác minh dự án và task theo lô

[Phân tích T4](parallel-agent-profile.md) cho thấy worker đọc lại từng tài nguyên nhiều lần trong một lượt. Với hai dự án và bốn task trong ca Work + Risk, gom các lần đọc cùng loại giảm 36,1% số lệnh SQL xác minh khi chạy tuần tự và 33,2% khi chạy song song. Số lần kiểm tra quyền giữ nguyên. Chưa có đủ mẫu để kết luận về độ trễ p95 hoặc thay đổi cấu hình song song mặc định.

## Agent chọn tool, backend chọn cách đọc

Agent vẫn chọn tool và đối tượng cần điều tra từ mục tiêu, bằng chứng và quyền hiện tại. Không có tool hay lượt gọi model mới. Ví dụ nếu hai nhánh Work và Risk dùng hai dự án và bốn task, [CandidateAccess](../../../backend/app/modules/assistant/adapters/candidate_access.py) lấy các tham chiếu cần kiểm tra ở thời điểm đó, gồm cả nguồn đã dùng mà chính sách skill yêu cầu kiểm tra lại.

- Mỗi lần xác minh vẫn kiểm tra thành viên, quyền xử lý job, chính sách skill và tổ chức của tham chiếu. Kết quả đọc theo lô chỉ tồn tại trong lần xác minh đó.
- Với nhiều bản tổng quan `project` hoặc nhiều task, dịch vụ ứng dụng loại ID trùng và đọc tối đa 128 ID mỗi nhóm cùng loại. Truy vấn lọc theo tổ chức, quyền thành viên và phạm vi phân công. Một tham chiếu đơn vẫn dùng đường đọc cũ.
- Worker đối chiếu từng tham chiếu theo thứ tự ban đầu. Hai tham chiếu cùng ID có thể mang phiên bản hoặc fingerprint khác nhau. Thiếu dữ liệu, sai phiên bản hay sai fingerprint vẫn chặn bước đang xác minh. Task cũ vẫn được kiểm tra theo đúng bốn trường đã lưu.
- `PROJECT` của Work có thể chứa cả trạng thái kế hoạch và dự báo. Worker vẫn xác minh riêng loại này cùng các loại bằng chứng khác như Risk.

[Kiểm thử PostgreSQL](../../../backend/tests/test_batch_verification_integration.py) bao gồm dữ liệu thay đổi dù phiên bản giữ nguyên, đổi quyền, tài nguyên khác tổ chức, phạm vi nhân viên, nhiều tham chiếu cùng ID và danh sách vượt một lô.

## Kết quả Work + Risk

So sánh mã tại `13046e1` với mã thêm xác minh theo lô. [12 lượt đo](batch-verification.jsonl) dùng PostgreSQL thật với dữ liệu tổng hợp và model mô phỏng. Mỗi ô là trung vị của ba lượt cùng chế độ, trừ hàng p95 dùng thứ hạng gần nhất. Các giá trị theo thứ tự trước → sau.

| Chỉ số mỗi lượt | Tuần tự | Song song |
|---|---:|---:|
| Số lần gọi `assert_refs` | 102 → 102 | 100 → 100 |
| Lệnh SQL để xác minh | 3.420 → 2.185 | 3.212 → 2.145 |
| Lệnh SQL toàn lượt | 5.760 → 4.525 | 5.443 → 4.376 |
| Thời gian xác minh (ms) | 3.470 → 2.448 | 3.649 → 2.840 |
| Thời gian toàn lượt (ms) | 8.761 → 8.202 | 8.595 → 7.931 |
| p95 toàn lượt (ms), bằng mức cao nhất trong 3 lượt | 9.998 → 8.250 | 8.722 → 9.279 |

Riêng phần dự án và task giảm từ 2.172 xuống 937 lệnh SQL khi chạy tuần tự và từ 1.952 xuống 915 khi chạy song song. Ở chế độ song song, 30 lệnh giảm thêm đến từ số lần đọc Risk thay đổi từ 24 xuống 22. Không quy phần chênh lệch này cho việc gom dự án và task. Số lệnh ngoài xác minh giữ nguyên. Bộ đếm gồm cả các lệnh đặt quyền và phạm vi tổ chức.

Cả 12 lượt đều trả lời thành công, kiểm tra đủ ba nguồn và không cần thử lại hay sửa quyết định. Mỗi lượt gọi 9 tool. Số lượt gọi model giữ ở 8 khi chạy tuần tự và 7 khi chạy song song. Trung vị thời gian toàn lượt giảm lần lượt 6,4% và 7,7%. Mã cũ chạy trước toàn bộ mã mới. Với mẫu nhỏ, tải máy và thứ tự chạy có thể ảnh hưởng thời gian. Cần đo lặp thêm trước khi đánh giá độ trễ ở các lượt chậm hoặc suy rộng sang model thật.

## Đo lại

Từ `backend`, trên PostgreSQL thử nghiệm riêng ở migration `0065_risk_pair_recovery`, đặt `APP_ENVIRONMENT=test`, `RUN_POSTGRES_INTEGRATION=1` và `APP_DATABASE_URL`. Chạy cùng lệnh đo ở mỗi phiên bản. Mỗi lượt dùng tổ chức và hội thoại mới. Thứ tự cờ song song trong từng cặp lần lượt là tắt trước, bật trước, tắt trước.

```bash
.venv/bin/python -m tests.parallel_t4 work-risk --access-detail --trials 3
```

Trong tệp kết quả gộp, `batch` đánh dấu phiên bản mã và `enabled` đánh dấu chế độ song song. Dùng `.venv/bin/python -m pytest -q tests/test_parallel_profile.py` để đối chiếu kết quả đã lưu mà không cần kết nối cơ sở dữ liệu.

Xem [T5 · Đánh giá chạy song song sau xác minh theo lô](parallel-agent-t5.md) để đối chiếu 160 lượt bật và tắt trên cùng phiên bản.
