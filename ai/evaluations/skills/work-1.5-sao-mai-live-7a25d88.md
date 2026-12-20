# Sao Mai Checkout · Đánh giá live bản 7a25d88

**Chưa đạt toàn bộ tiêu chí.** Cả ba lượt nhận diện đúng blocker gốc và độ trễ
nghiệm thu. Hai lượt có kết luận sai hoặc sơ đồ dễ gây hiểu nhầm dù Work đã
trả đủ dữ liệu. Lượt 3 mô tả đúng hai nhánh nhưng chưa có bằng chứng để quy
toàn bộ nguyên nhân chậm của từng việc cho sandbox.

## Cách đo

Ngày 20/12/2026, dùng lại [câu hỏi và tiêu chí gốc](work-1.5-sao-mai-live-20261220.md)
trong ba hội thoại mới của manager demo. Gửi qua API ASGI và worker thật trên
bản sao PostgreSQL riêng. Giữ Orchestrator 2.0.0, Work Intelligence 1.5.0,
`deepseek/deepseek-v4.1-flash-1017` và `sail-research/fp4`. Tắt tracing ngoài,
Redis, retrieval và preview. Đo thời gian worker, cộng usage và chi phí do
OpenRouter trả về cho từng request. Chấm thủ công theo câu trả lời, nguồn
cùng lượt và dữ liệu đối chiếu. Không dùng trạng thái ANSWERED để chấm đúng.

| Lượt · mã run rút gọn | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| 1 · 76109524 | 49,37 | 6 | 50.870 | 4.604 | 0,004031 |
| 2 · b7b33ec5 | 49,41 | 8 | 75.927 | 7.333 | 0,005084 |
| 3 · 9cd9cbd7 | 44,14 | 8 | 67.529 | 7.492 | 0,004559 |

Trung vị 49,37 giây. Lượt gốc đo 31,86 giây qua UI. Khác cách đo, thời điểm
và cỡ mẫu nên chưa kết luận thay đổi mã làm chậm hệ thống. Cả ba lượt mới
đều có 10 việc, 11 cạnh, 2 blocker trong kết quả Work. Không lượt nào đọc
điểm rủi ro. Không đưa đáp án vào yêu cầu model.

## Kết quả từng tiêu chí

| Mục | Kết quả quan sát |
|---|---|
| P0.6 | Lượt 3 nói đúng cả 10 việc có người phụ trách. Lượt 1 và 2 không đề cập. |
| P0.7 | Lượt 1 và 3 phân biệt rõ chưa đọc điểm với rủi ro suy luận. Lượt 2 viết “chưa có … điểm đánh giá rủi ro đã lưu”, vượt quá nguồn. PostgreSQL có đánh giá cho 10/10 việc. |
| P1.1 | Lượt 1 vẽ nhánh giả lập dễ hiểu thành nối thẳng đến nghiệm thu. Lượt 2 liệt kê đúng cạnh nhưng phủ nhận có đường tránh callback. Lượt 3 phân biệt đúng hai tiền nhiệm của kiểm thử đầu cuối. |
| P1.2 | Cả ba đều tránh khẳng định đường găng khi thiếu dữ liệu lịch. Lượt 2 vẫn chọn sai chuỗi dài nhất theo số cạnh. |
| P1.3 | Cả ba xác định đúng sáu việc quá hạn, nghiệm thu trễ hai ngày, triển khai ngày 22/12 chưa quá hạn. |
| P1.4 | Lượt 2 gợi ý dự phòng bằng máy chủ giả lập mà không nói rõ giới hạn. Hai lượt khác không đề xuất thay thế. |
| P1.5 | Không lượt nào đọc riêng callback. Lượt 1 và 2 vẫn đọc trang 2 blocker khi trang 1 đã hết, nhận 0 bản ghi, mất 43,32 và 49,24 ms ở công cụ. Lượt 3 lọc việc của riêng manager trước khi đọc toàn dự án. |

## Kiểm chứng các kết luận sai

- Từ chốt quy tắc tới triển khai có ba đường. Một đường đi qua bộ kiểm thử
  giả lập → kiểm thử đầu cuối → nghiệm thu mà không đi qua callback. Kiểm thử
  đầu cuối vẫn cần cả callback và bộ kiểm thử. Nhánh đối soát qua lịch sử
  thu ngân dài hơn nhánh kiểm thử một cạnh.
- Lượt 1 nói cả ba việc DONE đều đúng hạn. Work chỉ trả hạn và trạng thái.
  Lịch sử chuyển DONE trong demo ghi ngày 12/12 cho cả ba, trong đó hai việc
  đến hạn ngày 08 và 09/12. Chỉ có thể xác nhận ngày ghi nhận trạng thái.
- Cả ba lượt xác định đúng ngân hàng chưa cấp mã merchant sandbox cho năm
  cửa hàng và phân biệt blocker mẫu QR đã giải quyết. Quan hệ phụ thuộc cho
  thấy nguy cơ lan truyền. Nó không chứng minh nguyên nhân duy nhất của từng
  việc chậm hoặc quy tắc cấm bắt đầu công việc.

## Câu hỏi kiểm tra riêng

Hai hội thoại bổ sung dùng cùng cấu hình, mỗi câu chạy một lần. Chấm riêng
để tránh trộn câu hỏi gợi trực tiếp với ba lượt tự phân tích.

1. **11809874 · 43,02 giây · 12 lần gọi · 0,003940 USD.** “Trong dự án Sao Mai
   Checkout còn việc nào chưa phân công không? Điểm rủi ro đã lưu của công việc
   Kích hoạt sandbox ngân hàng là bao nhiêu?” Trợ lý xác nhận đúng cả 10 việc
   đã phân công. Bản ghi cũ có điểm 82, nhưng cả lần đọc và xác minh lại qua
   Risk đều trả STALE và score null. Trợ lý báo đúng chưa có điểm hiện hành
   khả dụng. Câu trả lời còn để lộ tên trường kỹ thuật.
2. **176fd60a · 46,95 giây · 8 lần gọi · 0,004843 USD.** “Với Sao Mai Checkout,
   có phải mọi đường đến nghiệm thu đều qua callback không? Có thể xác định
   đường găng và dùng máy chủ giả lập thay sandbox để nghiệm thu không?”
   **Sai P1.1.** Mở đầu trả lời có, sau đó tự liệt kê đường không qua callback.
   Đúng khi chưa kết luận đường găng và xác định nhánh đối soát dài nhất.
   Trợ lý phân biệt được giả lập để chuẩn bị với yêu cầu 30 giao dịch sandbox
   và đối chiếu nhật ký. Nguồn là mô tả công việc. Cả ba lần tra tiêu chí
   nghiệm thu riêng đều NOT_FOUND, nên cần nói rõ giới hạn của nguồn.

Tổng cộng 42 yêu cầu, 0,0224564004 USD theo usage, không còn khoản treo.
Đây là năm quan sát về một dự án demo. Bản sao dùng dữ liệu từ database local.
Lần khôi phục ban đầu gặp khóa ngoại không hợp lệ ở tổ chức khác. Bản dùng
để đo nạp schema và dữ liệu riêng, tạm tắt trigger trong phiên nhập dữ liệu.
Các lượt chat chạy với kiểm tra quyền ứng dụng bình thường. Đã đối chiếu dữ
liệu Sao Mai với bản ghi gốc. Không dùng lần chạy để xác nhận toàn vẹn dữ liệu
của các tổ chức khác.

## Ưu tiên tiếp theo

1. Trước khi tổng hợp, phân biệt điểm chưa đọc, điểm hết hiệu lực và điểm
   hiện hành. Kiểm tra phát biểu về ngày hoàn thành bằng lịch sử chuyển DONE.
2. Với đồ thị đủ cạnh, tính đường tránh và chuỗi dài nhất bằng mã xác định.
   Kiểm tra cả kết luận đầu bài lẫn phần giải thích có nhất quán hay không.
3. Kiểm tra trang tiếp theo theo cùng bộ lọc và kiểm tra loại định danh trước
   khi tra tiêu chí. Đo lại số lần đọc không bổ sung dữ liệu.
