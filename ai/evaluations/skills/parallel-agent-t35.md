# T35 · Đo A/B/C qua OpenRouter sau T29–T34

**Giữ mặc định tuần tự.** Với câu hỏi so sánh độc lập hai dự án, trung vị của C giảm 26,0% so với B và 27,2% so với A. Chi phí trung bình của C thấp hơn B 6,0% và A 17,3% ở riêng câu hỏi này. Mỗi chế độ mới có ba mẫu. Trong năm ca gốc, C chỉ đạt yêu cầu chính ở hai ca và thất bại ở câu hỏi tiếp theo về Sao Mai. Chưa đủ bằng chứng để mở rộng.

Đo ngày 29/12/2026 trên `7d8007f` với `deepseek/deepseek-v4.1-flash-1214` qua OpenRouter `morph/fp8`. A bàn giao từng lần. B và C cùng cho phép đề xuất theo cặp, B thực thi tuần tự, C thực thi song song khi đủ điều kiện.

## So sánh hai dự án độc lập

Mỗi ô thời gian tính bằng giây. Hai cột cuối dùng tổng của ba lần chạy cùng cấu hình.

| Chế độ | Lượt 1 | Lượt 2 | Lượt 3 | p50 / p95 | Số cặp | USD |
|---|---:|---:|---:|---:|---:|---:|
| A | 69,640 | 49,360 | 51,571 | 51,571 / 69,640 | 0 | 0.014932091 |
| B | 58,059 | 50,795 | 49,431 | 50,795 / 58,059 | 3 | 0.013146301 |
| C | 37,109 | 37,569 | 38,894 | 37,569 / 38,894 | 3 | 0.012351302 |

Cả 9 lượt đều khớp các chỉ số được hỏi và chọn hỗ trợ Lighthouse Analytics trước. Ở A, hai lượt đầu bàn giao cho Work hai lần riêng biệt, lượt thứ ba giao một lần và đọc cả hai dự án. B và C đều tạo ba cặp Work + Work. B không có thời gian chạy chồng nhau. Ở C, hai nhánh chạy chồng nhau lần lượt 11,028, 7,248 và 11,507 giây. Số lần gọi model của A/B/C lần lượt là 32/31/30. Mỗi lượt có thể chọn cách đọc và sinh câu trả lời khác nhau, nên chưa thể quy toàn bộ chênh lệch cho chạy song song.

## Năm ca gốc, mỗi chế độ một lượt mỗi ca

P50 / p95 tính bằng giây, gồm cả các lượt thiếu và thất bại. Lượt dừng sớm hoặc yêu cầu làm rõ có thể kéo trung vị xuống.

| Chế độ | Chờ | Chạy | Toàn lượt | Lần gọi | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 0,215 / 0,338 | 62,953 / 94,186 | 69,640 / 101,834 | 36 | 340707 | 29237 | 0.020360295 |
| B | 0,209 / 0,297 | 63,348 / 100,640 | 68,546 / 107,287 | 38 | 380854 | 33075 | 0.026188828 |
| C | 0,197 / 0,301 | 72,972 / 140,882 | 77,275 / 153,506 | 42 | 379668 | 48425 | 0.029044762 |

| Ca | Chế độ | Run | Giây toàn lượt | Lần gọi | USD | Kết quả |
|---|---|---|---:|---:|---:|---|
| 1 | A | `afe8e798` | 69,640 | 12 | 0.005955962 | Đạt |
| 1 | B | `cd1387b2` | 58,059 | 11 | 0.005164152 | Đạt |
| 1 | C | `2e3468b0` | 37,109 | 10 | 0.004213832 | Đạt |
| 2 | A | `e8cbfcc6` | 71,814 | 10 | 0.005972176 | Một phần |
| 2 | B | `de370702` | 84,454 | 11 | 0.008318053 | Một phần |
| 2 | C | `9d170237` | 87,430 | 13 | 0.009195643 | Một phần |
| 3 | A | `c4efe883` | 101,834 | 7 | 0.006958886 | Thất bại |
| 3 | B | `5ae83cfe` | 107,287 | 6 | 0.006026262 | Một phần |
| 3 | C | `b8b374ae` | 77,275 | 7 | 0.005846560 | Một phần |
| 4 | A | `f7d9bc93` | 8,642 | 2 | 0.000378655 | Cần làm rõ |
| 4 | B | `a0d18bd3` | 68,546 | 5 | 0.005146530 | Đạt |
| 4 | C | `9c72af55` | 153,506 | 8 | 0.008664135 | Thất bại |
| 5 | A | `cb29b523` | 22,904 | 5 | 0.001094616 | Đạt |
| 5 | B | `4745fc38` | 16,320 | 5 | 0.001533831 | Đạt |
| 5 | C | `0639bbf1` | 13,723 | 4 | 0.001124592 | Đạt |

Trong 15 lượt trên, 13 lượt có trạng thái `ANSWERED`. Đối chiếu thủ công với PostgreSQL cho **7 đạt yêu cầu chính, 5 một phần, 1 cần làm rõ và 2 thất bại**. A đạt 2/5, B đạt 3/5, C đạt 2/5. Sáu lượt lặp bổ sung chỉ góp vào bảng so sánh hai dự án và tổng đối soát. Các nhận xét ngoài chỉ số chính được ghi riêng.

1. **Mây Support và Lighthouse Analytics.** Mỗi dự án có 10 việc. Số đã xong, đang làm, chưa bắt đầu lần lượt là 4/0/6 và 2/2/6. Tỷ lệ hoàn thành 40% và 20%, quá hạn 6 và 8. Chấm theo các số này và đề xuất ưu tiên có căn cứ. Một số nhận xét đi xa hơn dữ liệu. A mô tả Lighthouse trễ sâu hơn dù mức trễ lớn nhất là 19 ngày so với 22 ngày ở Mây. B và C suy ra tiến độ dừng hoặc chững lại từ trạng thái và hạn.
2. **Sandbox ngân hàng.** Cả ba đọc đúng điểm 78. Dữ liệu lưu là HIGH, READY trên phiên bản task 2. A và B nêu đủ 6 việc qua `WORK_VERIFIED_EVIDENCE_ONLY`. A nói chỉ có một việc được chấm dù có ba, và cho rằng có thể bỏ qua một điều kiện bắt buộc nhờ bộ kiểm thử giả lập. B phủ nhận đường từ lịch sử thanh toán qua nghiệm thu đến triển khai. C chỉ nêu 3/6 việc. Hai trang đồ thị hai chiều dừng ở độ sâu 2, trang cuối có `depth_limited`. Không ghi nhận mất dòng Work do thu gọn. Chỉ C gọi chuyên gia Risk sau Work, kết thúc bằng `STORED_RATIONALE_FALLBACK`. Hai nhánh này chạy lần lượt.
3. **Rà soát Sao Mai Checkout.** A đã có kết quả Work nhưng thiếu lệnh kết thúc (`missing_final_call`). B và C nêu đúng 10 việc, 3 đã xong, 2 đang làm, 5 chưa bắt đầu, 7 quá hạn và chọn sandbox trước. Cả hai mô tả sai rằng mọi đường tới nghiệm thu đều đi qua callback. Có một đường qua bộ kiểm thử giả lập. Việc có nhiều đường đến một đỉnh vẫn đòi hỏi kiểm tra đủ các điều kiện đầu vào. C còn suy ra dự án dừng từ 10–11/12, trong khi dữ liệu chỉ ghi hạn.
4. **Hỏi tiếp nếu ưu tiên số 1 trễ thêm 5 ngày.** A hỏi lại sau khi ca 3 không công bố được ưu tiên. B đọc lại dữ liệu và xác định đúng callback bị ảnh hưởng trực tiếp, kiểm thử QR, đối soát, lịch sử thanh toán, nghiệm thu và triển khai bị ảnh hưởng gián tiếp. B không khẳng định lịch cuối sẽ lùi đúng 5 ngày. B vẫn gọi lựa chọn sandbox là giả định, phần lịch sử gửi lúc tổng hợp đã lược một lượt trước. Ở C, Work hai lần trả `malformed_tool_call` với 8.000 token đầu ra mỗi lần. Sau khi đọc bổ sung, cả lần tổng hợp và lần sửa đều gặp `empty_visible_answer`. Lần sửa cuối tốn 0.000729488 USD. Ca này không tạo cặp song song.
5. **Phoenix Quantum 2099.** Cả ba báo không tìm thấy trong phạm vi được xem, không bịa tiến độ, ngân sách, người phụ trách hoặc lịch hoàn thành.

## Đối soát

Ghi nhận **0.100689633 USD** cho 21 lượt, gồm 0.075593885 USD của 15 lượt gốc. Cả 176 yêu cầu đều nhận HTTP 200 và có chi phí trong phản hồi. Số yêu cầu, 1.582.377 token vào và 144.217 token ra khớp sổ sử dụng theo từng lượt. Không còn khoản giữ ngân sách mở. Ghi nhận 26 lần bàn giao và 172 lượt gọi công cụ theo sổ sử dụng. Mỗi job được nhận đúng một lần. Hai lỗi đầu ra của ứng dụng vẫn phát sinh chi phí. Dấu vân tay của cả năm bảng nghiệp vụ khớp giữa ba bản sao và không đổi sau từng lượt.

Chi phí là số OpenRouter trả về, chưa đối chiếu hóa đơn. Chưa tách riêng toàn bộ chi phí tìm lại dự án, đọc trùng, sửa và review. Chưa so sánh trước và sau từng bản sửa trên cùng môi trường. [Mốc UI trước sửa](parallel-agent-t29-t35.md#t35--mốc-ui-trước-sửa) có tải hàng đợi khác. Chưa thể kết luận việc thay đổi mã làm giảm độ trễ trên UI.

## Phạm vi phép đo

Múi giờ Asia/Ho_Chi_Minh. Lấy lại đúng năm câu hỏi của [mốc UI](parallel-agent-delegation-implementation-plan.md#t29t35--độ-tin-cậy-và-thời-gian-chờ-trên-ui) từ các lượt đã lưu. Mỗi chế độ dùng bản sao PostgreSQL riêng của cùng tổ chức demo, vai trò Manager, release `work-investigation-v4`, Work 1.7 và Risk 1.2. Giữ nguyên ngân sách của ứng dụng.

- **A** dùng Orchestrator v21, mỗi quyết định bàn giao một chuyên gia.
- **B** dùng v24, cho phép đề xuất hai nhánh độc lập cùng lúc và chạy lần lượt.
- **C** dùng v24, cho phép hai nhánh độc lập chạy đồng thời. Một cấu hình cho phép ghép cặp không đảm bảo model sẽ chọn cặp.

Mỗi chế độ có một worker riêng. Ba tiến trình có thể cùng gọi OpenRouter, nên có thể chịu tải chung. Đợt đầu dùng thứ tự A 1–2–5–3–4, B 3–4–1–2–5 và C 2–5–1–3–4. Mở hội thoại mới cho từng ca, riêng ca 4 nối tiếp ca 3 trong cùng hội thoại. Sau đợt đầu, mỗi chế độ lặp thêm hai lần ca 1 với hội thoại mới vì đây là ca yêu cầu hai dự án độc lập. Không trộn các lần lặp bổ sung vào thống kê năm ca.

Đăng nhập và gửi tin qua API ASGI. Worker dùng dịch vụ nhận job, chính sách quyền, gateway và tool thật. Chỉ xử lý job hội thoại đã gửi, bỏ qua các tác vụ nền như đặt tiêu đề. Chạy trong môi trường test với namespace Redis riêng và chủ động lấy job. Tắt wakeup và LangSmith. Đối chiếu dấu vân tay của projects, tasks, task_dependencies, blockers và risk_assessments sau mỗi lượt. Không đưa nội dung tin nhắn, câu trả lời hoặc khóa truy cập vào [biên nhận](parallel-agent-t35.jsonl).

**Cách đọc số đo**

- `wall_s` tính bằng đồng hồ đơn điệu từ khi gửi tin đến khi worker quyết toán xong. `queue_s` và `run_s` dùng dấu thời gian tạo, bắt đầu và kết thúc run trong PostgreSQL. Không cộng hai số này để thay cho `wall_s`. Phép đo không bao gồm thời gian hiển thị trên trình duyệt hoặc tồn đọng trên hàng đợi localhost.
- `pair` đánh dấu hai yêu cầu bàn giao có cùng mã nhóm. `overlap_s` là thời gian hai child run chồng nhau theo dấu thời gian trong PostgreSQL. Thống kê chi phí lấy từ trường usage.cost của các phản hồi OpenRouter, tách theo run. Đối chiếu token và số lượt gọi với orchestration_usage, giữ nguyên cả lỗi và các lần sửa.
- P50 dùng trung vị. P95 lấy thứ hạng làm tròn lên, bằng giá trị lớn nhất khi có 3 hoặc 5 mẫu. Đây là số mô tả mẫu nhỏ. Đợt này chưa đạt [ngưỡng phát hành](parallel-agent-delegation-implementation-plan.md#kiểm-thử-và-phát-hành) tối thiểu 20 lần mỗi cấu hình cho từng tổ hợp và chưa đo cặp Risk + Risk hoặc Work + Risk độc lập.
