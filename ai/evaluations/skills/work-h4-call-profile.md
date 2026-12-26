# H4 · Chi phí từng bước và kiểm tra điểm toàn dự án

[H5](work-h5-batch-risk.md) cập nhật cách đọc điểm theo nhóm. Các số liệu dưới đây thuộc phiên bản trước H5.

27/12/2026 · [Benchmark v18 và v19](v19-live.md) · [Kết quả thử riêng Work](work-h4-trials.csv)

**Giữ lựa chọn A trong Work 1.7 để tiếp tục đánh giá.** Trong ba lượt ca 5 trên bộ dữ liệu giả lập, Work dùng 6 lần gọi model, giảm từ 18. Chỉ một lượt kiểm tra đủ 10 việc. Chưa đạt điều kiện phát hành. Giữ nguyên cấu hình mặc định của Orchestrator.

## Chi phí tập trung ở đâu

[Phân tích nhật ký](ablation/work_call_profile.py) đối chiếu 24 lượt đầy đủ với từng biên nhận, loại cặp bị ngắt và sáu lượt mở hội thoại khỏi thống kê chính. Trong 18 lượt tính điểm, Work chiếm 69/132 lần gọi và 53,9% chi phí đã xác nhận. Sáu lượt gọi model của Risk chỉ chiếm 1,1%. Các lượt đọc điểm do Work thực hiện qua công cụ không cần gọi model Risk.

| Thành phần | Yêu cầu HTTP | Token vào | Token ra | Tổng giây HTTP | USD đã biết |
|---|---:|---:|---:|---:|---:|
| Orchestrator ngoài H3 | 52 | 464.202 | 85.764 | 431,591 | 0,041722486 |
| Work | 69 | 1.001.499 | 114.910 | 472,632 | 0,065307461 |
| Risk | 6 | 24.459 | 2.606 | 12,964 | 0,001331957 |
| H3 | 5 | 59.221 | 32.727 | 111,230 | 0,012803473 |

Một yêu cầu Orchestrator bị hủy có số đo thời gian, thiếu usage. Thời gian HTTP cộng dồn không tính truy vấn cơ sở dữ liệu, kiểm tra quyền hay thời gian chờ giữa các bước.

### Một câu hỏi đi qua 10 lần gọi model thế nào

Lượt `0a76b0c3` của v19 hỏi về phân công, điểm đã lưu và khả năng khẳng định ngày hoàn thành. Thời gian toàn lượt 92 giây, trong đó 54,770 giây chờ HTTP. Work trả chín đánh giá cũ và chưa kiểm tra sandbox.

| Lượt | Vai trò | Kết quả quan sát và quyết định |
|---|---|---|
| 1–2 | Orchestrator, chọn công cụ và bàn giao | Giữ bước xác định phạm vi. CSV không lưu đối số nên chưa đủ bằng chứng để loại riêng bước nào. |
| 3 | Work, bắt đầu điều tra | Danh sách việc cho biết ID, tình trạng phân công và hạn. Runtime có thể chủ động đọc danh sách khi có yêu cầu kiểm tra toàn dự án. |
| 4–7 | Work, các quyết định tiếp theo với hợp đồng ProjectRiskFinal | Đây là nơi có thể tránh chọn ID theo từng nhóm. Nhật ký ghi schema được cung cấp ở mỗi lượt, không cho biết model đã chọn cờ kiểm tra toàn bộ ở từng bước. |
| 8 | Work, kết thúc khi chỉ còn lựa chọn trả kết quả | Khi model đã yêu cầu kiểm tra toàn bộ, runtime có đủ dữ liệu để xác định phạm vi đã kiểm tra và phần thiếu. |
| 9 | Orchestrator, tổng hợp | Giữ bước trả lời câu hỏi, giải thích tính bất định của dự báo. |
| 10 | H3, kiểm tra | Sửa quan hệ giữa hai nhánh đi vào nghiệm thu. Không thể bổ sung điểm chưa đọc. Giữ H3 trong bản thử nghiệm v19. |

## Thay đổi trong Work

[WorkInvestigation](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) cho phép chọn `check_all_task_risks=true` ngay khi chưa đọc gì, có đúng một tham chiếu dự án, không có tập bằng chứng giới hạn, hai công cụ được phép và còn ít nhất ba lượt. Model vẫn chọn mục tiêu. Runtime yêu cầu `exhaustive=true`, đúng hai nguồn danh sách việc và Risk, không kèm yêu cầu làm rõ hoặc bàn giao.

- Runtime lấy ID dự án từ bàn giao và đọc tối đa 20 việc. Kiểm tra dự án trên từng dòng. Danh sách trống hợp lệ không tạo lượt đọc Risk. Nếu còn trang khác, trả giới hạn phạm vi và không tự suy diễn danh sách toàn dự án. Cách điều tra theo từng trang của [H1](work-h1-risk-coverage.md) vẫn được hỗ trợ.
- Dùng lại đường đọc và xác minh hiện có. Mỗi việc tốn một lượt đọc và một lượt kiểm tra. Worker đã hỗ trợ xác minh nhiều fingerprint trong cùng giao dịch, từng việc vẫn có biên nhận và chịu ngân sách riêng. Không thêm công cụ, tăng hạn mức hoặc bỏ kiểm tra quyền.
- Với 10 việc, đường trực tiếp dùng 1 lượt model Work và 21 lượt công cụ. Nếu model chọn đọc 3–4 nguồn trước, giới hạn 22 vẫn chỉ đủ chín cặp đọc và kiểm tra. Trường hợp đó cần giữ thông báo thiếu dữ liệu khi model đã yêu cầu kiểm tra toàn bộ.

## Đối chứng riêng cho Work

Dùng [fixture checkout](ablation/work_live.py) với 10 việc đều đã phân công, đánh giá giả lập `UNAVAILABLE`, trần 22 lượt công cụ. Gửi câu hỏi ca 5 gốc vào brief của Work. Gateway thật dùng `deepseek/deepseek-v4.1-flash-1214`, Morph FP8, ZDR, reasoning low, tối đa 8.000 token đầu ra mỗi yêu cầu. Không dùng API của ứng dụng, worker hay bước tổng hợp của Orchestrator trong thử nghiệm này. Không thể suy ra mức tăng độ chính xác câu trả lời cuối hoặc mức giảm thời gian toàn hệ thống.

| Ba lượt ca 5 mỗi bản | Model từng lần | Việc kiểm tra từng lần | Token vào / ra | Giây HTTP | USD |
|---|---|---|---:|---:|---:|
| Gốc `9a4b39b` | 6, 6, 6 | 9, 9, 9 | 244.656 / 17.001 | 68,693 | 0,015504366 |
| A · Cho phép chọn ngay | 2, 3, 1 | 9, 9, 10 | 60.420 / 6.860 | 29,031 | 0,003823476 |
| B · Nhấn mạnh chi phí đọc thêm | 7, 1, 4 | 9, 10, 9 | 154.339 / 10.597 | 41,090 | 0,008061023 |

Gốc và A chạy theo cặp. B chạy sau với cùng cơ chế và thay hướng dẫn. A giảm 66,7% lượt gọi và 75,3% chi phí HTTP so với gốc trên mẫu này. A và B mỗi bản thêm một ca tổng quan dự án, cả hai đều không đọc điểm. Tổng 43/43 biên nhận cho 11 lượt, chi phí 0,033439847 USD. Cột `decisions` ghi tên công cụ trong từng đề xuất, `scores` là yêu cầu kiểm tra toàn bộ, `final` gồm các quyết định kết thúc khác. Trạng thái thành công của agent không chứng minh đã đủ điểm.

Bước còn thiếu là xử lý hiệu quả yêu cầu đến muộn sau khi đã đọc đồ thị và blocker. Cần đánh giá một hợp đồng đọc theo nhóm có giới hạn và biên nhận rõ ràng trước khi thay đổi ngân sách. Kiểm tra thêm trên dữ liệu có điểm thật, quyền hạn chế và qua toàn bộ worker.

## Kiểm tra lại ngoại tuyến

Từ thư mục `ai`, chạy các lệnh sau để tính lại số liệu và kiểm tra hành vi với quyết định model dựng sẵn.

```bash
.venv/bin/python evaluations/skills/ablation/work_call_profile.py
.venv/bin/python evaluations/skills/ablation/work_call_profile.py --run 0a76b0c3
.venv/bin/python -m pytest -q tests/test_work_live.py -k 'direct_score or direct_project or project_score or project_risk'
```
