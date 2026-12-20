# Sao Mai Checkout · Đánh giá live bản 5f77272

Ngày 21/12/2026 theo giờ Việt Nam. Chạy lại [bộ câu hỏi trước](work-1.5-sao-mai-live-3db08c9.md)
qua API ASGI, worker và OpenRouter trên bản sao PostgreSQL riêng. Mỗi lượt dùng
một hội thoại mới của manager demo. Giữ nguyên hạn mức, Orchestrator 2.0.0
và Work Intelligence 1.5.0. Đối chiếu câu trả lời với dữ liệu dự án,
lời gọi công cụ và bản ghi của từng agent.

| Run | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| 85e90a8a | 46,68 | 5 | 40.208 | 5.419 | 0,004050 |
| 9a903a36 | 52,47 | 10 | 78.328 | 8.437 | 0,005898 |
| 83ceb39f | 30,37 | 5 | 39.954 | 5.356 | 0,003205 |
| 1c12dda5 | 32,28 | 9 | 53.256 | 2.589 | 0,002964 |
| 0ef1e34f | 48,83 | 8 | 73.738 | 7.379 | 0,005522 |

## Kết quả đối chiếu

- Cả ba lượt phân tích đọc đủ công việc, phụ thuộc và blocker. Cả ba đếm
  đúng 7 việc chưa xong, 6 quá hạn và phân biệt callback là việc kế tiếp
  trực tiếp duy nhất trong 6 việc chưa xong sau sandbox.
- Cấu hình báo cáo dùng UTC. Work trả ngày 20/12, nên nghiệm thu hạn 18/12
  trễ 2 ngày theo cấu hình và 3 ngày theo giờ Việt Nam. Tổng số việc quá hạn
  không đổi giữa hai ngày.
- Lượt 2 đọc lại blocker với bộ lọc OPEN sau khi đã đọc ALL. Nhật ký có một
  lần gọi công cụ sai định dạng. Risk kết thúc với STORED_RATIONALE_FALLBACK
  và câu trả lời nêu đúng giới hạn của điểm đã hết hiệu lực.
- Lượt 3 sai khi nói mọi đường tới triển khai đều đi qua cả 6 việc trễ.
  Sáu việc là hợp các tiền nhiệm chưa xong. Đường qua giả lập, kiểm thử đầu
  cuối và nghiệm thu tới triển khai không đi qua callback hay đối soát.
- Lượt 4 xác nhận cả 10 việc đã phân công. Hai lần đọc Risk trả về đánh giá
  STALE với điểm trống. Trợ lý không suy đoán điểm hiện hành.
- Lượt 5 không trả lời được câu hỏi về callback, đường găng và giả lập.
  Cả 8 lần đọc thành công nhưng Work dừng với `WORK_EVIDENCE_INCOMPLETE`.
  Đồ thị toàn dự án đã hết trang. Lần đọc bổ sung theo công việc còn trang 2
  chưa đọc. Đây là một nguyên nhân có thể xảy ra khi yêu cầu kết quả đầy đủ.
  Mã lỗi cũng dùng cho khai báo nguồn không hợp lệ nên chưa xác định được
  chính xác điều kiện nào đã kích hoạt.

Tổng 37 lần gọi model, 0,02163849 USD theo số liệu chưa làm tròn, không có
khoản chờ đối soát. Cả 5 lượt đều có câu trả lời từ Orchestrator, 4 lượt
Work hoàn thành. Không có lượt dừng do ngân sách hay bản ghi `usage.budget_stop`.
Đợt này chưa kiểm chứng được trường chẩn đoán khi chạm hạn mức trên live.
