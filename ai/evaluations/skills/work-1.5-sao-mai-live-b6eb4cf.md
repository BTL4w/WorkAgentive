# Sao Mai Checkout · Kiểm thử live sau T3

Ngày 21/12/2026, bản `b6eb4cf` trên `main`. Hai câu hỏi gốc từ các lượt
`2c7bb600` và `a02377ce` được gửi lại nguyên văn. Ca 5 hỏi về phân công,
điểm rủi ro từng việc và khả năng dự báo ngày hoàn thành. Ca 8 yêu cầu
báo cáo điều hành có nguyên nhân, ảnh hưởng dây chuyền, quyết định, đánh
đổi và dữ liệu còn thiếu.

## Kết quả

3/6 lượt có câu trả lời, gồm 2/3 ca 5 và 1/3 ca 8. Cả ba câu trả lời
đều còn thiếu dữ liệu hoặc có nhận định sai. Chưa có lượt nào đáp ứng
đầy đủ yêu cầu nghiệp vụ. Mẫu nhỏ và khác múi giờ với demo.

| Ca | Run | Kết quả | Giây | Gọi model | Token vào | Token ra | USD | Tool root | Tool specialist | Byte lịch sử cuối | Chênh token |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5a | eae8215c | TOOL_BATCH_REQUIRES_READS | 31,89 | 6 | 55438 | 4801 | 0,0056030448 | 2 | 3 | 23325 | 263 |
| 5b | b916ec7c | ANSWERED | 30,86 | 6 | 56794 | 4637 | 0,0044715726 | 2 | 7 | 27117 | 263 |
| 5c | c68fb933 | ANSWERED | 47,21 | 9 | 85447 | 7428 | 0,0068313354 | 3 | 5 | 28958 | 263 |
| 8a | fd2f57d0 | MODEL_INVALID_OUTPUT | 89,4 | 11 | 94797 | 18546 | 0,0107955567 | 3 | 6 | 30954 | 263 |
| 8b | 849eef8e | ANSWERED | 49,6 | 9 | 69577 | 8145 | 0,0057019152 | 3 | 5 | 30493 | 263 |
| 8c | 7e21cf6e | MODEL_INVALID_OUTPUT | 79,43 | 12 | 99552 | 15706 | 0,0097713240 | 3 | 6 | 30599 | 263 |

53/53 request có biên nhận HTTP 200, tổng 461.605 token vào, 59.263
token ra, chi phí 0,0431747487 USD. Trung vị thời gian mỗi lượt là
48,4 giây. Có 16 sự kiện bắt đầu gọi công cụ ở root, gồm cả ủy quyền,
và 32 lần gọi công cụ ở specialist, gồm cả xác minh lại. Mã băm của
5 bảng dự án, công việc, phụ thuộc, trở ngại và đánh giá rủi ro trùng
nhau trước và sau thử nghiệm.

Không lượt nào gặp `HISTORY_LIMIT`. Ở request cuối của mỗi lượt,
`token_counter` ước tính cao hơn nhà cung cấp 263 token. Cả 6 lần
đều có `compacted_calls = 0` và `omitted_evidence = 0`. Lịch sử cuối
lớn nhất 30.954 byte, dưới ngưỡng 48.000 byte. Các lượt live xác nhận
luồng hiện tại đi qua bước kiểm tra lịch sử. Chưa thể quy kết kết quả
cho cơ chế rút gọn của T3 vì nhánh này chưa được kích hoạt.

## Cách đọc kết quả

- Mỗi lượt mở một hội thoại mới bằng manager demo qua API ASGI. Worker chỉ
  xử lý job chat trên bản sao PostgreSQL riêng của tổ chức demo, với Redis
  riêng. Không chạy job tạo tiêu đề hoặc tính lại Risk. Hai lượt đầu chạy
  tuần tự, sau đó chạy từng cặp. Không đưa đáp án đối chứng vào prompt.
- Orchestrator 2.0.0, prompt v16, Work 1.5.0, Risk 1.2.0. OpenRouter dùng
  `deepseek/deepseek-v4.1-flash-1017` trên `sail-research/fp4`, reasoning
  low, ZDR, tắt fallback và xem trước câu trả lời. Retrieve tắt như T0.
  Với request chưa có trần output, bộ chạy thử đặt 8.192 token theo cách
  đo demo trước đây. Giới hạn cả đợt 0,50 USD, giữ chỗ 0,10 USD mỗi request.
- Đếm request và token theo sổ sử dụng của run. Đối chiếu toàn bộ chuỗi
  token vào và ra với receipt HTTP để ghép đúng chi phí khi hai worker
  nhận job theo thứ tự khác thứ tự tạo. Thời gian tính từ lúc tạo đến
  lần cập nhật cuối của job chat. Job đóng thành công vẫn có thể chứa
  một lượt thất bại. Chấm câu trả lời trên dữ liệu agent được xem.

## Sai khác cấu hình Risk

Worker thử nghiệm khởi động từ Python dùng mặc định UTC. Compose dùng
`Asia/Ho_Chi_Minh`. Cả hai cùng ngày 21/12. Qua `RiskReadService`, với
cùng actor và cùng 10 việc, chỉ đổi múi giờ đã làm kết quả thay đổi từ
10 `STALE` với điểm trống sang 10 `READY`. Múi giờ nằm trong dữ liệu đầu
vào dùng để xác minh đánh giá. Khi dữ liệu khác, dịch vụ bỏ điểm và trả
`CONTEXT_CHANGED`. Xem [mã đọc Risk](../../../backend/app/modules/risk/adapters/repository.py).

Không dùng điểm của lần kiểm tra riêng để chấm như thể agent đã nhận
được chúng. Kết quả UTC không xác nhận khả năng đưa điểm READY vào báo
cáo như ở dữ liệu [đối chứng T0](work-1.5-sao-mai-history-baseline.md).

## Đối chứng nghiệp vụ

Cả 10 việc có người phụ trách, 3 đã xong, 6 quá hạn và 1 chưa đến hạn.
Có 11 cạnh, một blocker mở do ngân hàng chưa cấp mã merchant sandbox
cho 5 cửa hàng, một blocker đã giải quyết về mẫu QR. Sandbox dẫn tới
callback. Từ callback có hai nhánh tới nghiệm thu, qua kiểm thử đầu cuối
hoặc qua đối soát rồi lịch sử thanh toán. Bộ kiểm thử giả lập cũng đi vào
kiểm thử đầu cuối. Đường này tránh sandbox trên đồ thị nhưng chưa thay
thế yêu cầu 30 giao dịch sandbox và đối chiếu nhật ký. Triển khai thử
ngày 22/12 phụ thuộc nghiệm thu. Dữ liệu chưa cho phép ấn định ngày
hoàn thành hoặc khẳng định chắc chắn sẽ trễ.

## Đọc từng phản hồi

### Ca 5 · Phân công và điểm từng việc

- `eae8215c` không có câu trả lời. Work trả 10 việc, 11 cạnh và 2 blocker.
  Orchestrator yêu cầu một nhóm công cụ không được phép chạy song song,
  rồi không sửa được trong số lần cho phép. Runtime chặn trước khi thực thi
  nhóm đó. Mã `TOOL_BATCH_REQUIRES_READS` ở root khác với lỗi thiếu slot
  `TOOL_BATCH` ở specialist.
- `b916ec7c` trả lời một phần. Xác nhận đúng 10/10 việc đã phân công, 6
  quá hạn và từ chối đoán ngày hoàn thành. Chỉ đọc Risk cho sandbox và
  triển khai, cả hai `STALE`. Câu “Chỉ 2 công việc có bản đánh giá rủi ro”
  vượt quá bằng chứng và mâu thuẫn với phần sau thừa nhận chưa kiểm tra
  8 việc còn lại. Cách diễn đạt đúng là “Đã kiểm tra 2/10 việc. Cả hai
  đánh giá đã hết hiệu lực. Chưa xác minh 8 việc còn lại.”
- `c68fb933` xác nhận đúng phân công, số việc quá hạn và phạm vi ảnh
  hưởng của sandbox. Nêu rõ chỉ kiểm tra Risk của sandbox và từ chối
  đoán ngày hoàn thành. Còn thiếu 9/10 việc. Nhận định có đường tới
  triển khai bỏ qua nghiệm thu là sai. Tất cả các đường tới triển khai
  đều qua nghiệm thu.

### Ca 8 · Báo cáo cho Ban Giám đốc

- `fd2f57d0` có đủ 24 bản ghi Work và kết quả Risk cho sandbox. Lần tổng
  hợp đầu bị từ chối ở bước `final_schema`. Chưa xác định chính xác
  trường sai từ nhật ký. Lần sửa chạm trần 8.192 token đầu ra và kết thúc
  với `MODEL_INVALID_OUTPUT`. Không có báo cáo được công bố.
- `849eef8e` có báo cáo, đúng số việc, nguyên nhân chặn sandbox và phạm vi
  chưa xác minh. Có đề xuất, đánh đổi và câu hỏi cần làm rõ. Tuy nhiên,
  báo cáo hai lần nói triển khai có 2 tiền nhiệm trực tiếp. Chỉ nghiệm thu
  nối trực tiếp đến triển khai. Báo cáo còn đề xuất chạy song song đối soát
  và lịch sử vì cho rằng hai việc độc lập, trái với cạnh đối soát → lịch sử.
  Không dùng nguyên văn để ra quyết định.
- `7e21cf6e` nhận đủ 24 bản ghi Work và Risk của sandbox. Cả hai lần
  tổng hợp đều bị từ chối tại `final_schema` với 6.338 và 6.599 token
  đầu ra, đều dưới trần 8.192. Không có báo cáo. Chưa đủ thông tin để
  xác định ràng buộc cụ thể bị vi phạm.

## Vì sao thấy mã lỗi khác sau T3?

Ở T0, các ca đối chứng dừng trước khi gửi yêu cầu tổng hợp. Lần này
worker đi xa hơn nên có thể quan sát lỗi ở khâu chọn công cụ và kiểm
tra câu trả lời cuối. Cả hai bước kiểm tra đã có ở bản trước T3
(`3aab804`). Chưa có thử nghiệm live đối chứng cùng cấu hình trên bản
đó để kết luận T3 làm thay đổi tần suất lỗi.

- [Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py)
  chỉ cho phép nhóm các công cụ thuộc danh sách đọc song song. Nếu model
  tiếp tục vi phạm sau khi nhận hướng dẫn sửa, lượt chạy dừng.
- [Bộ kiểm tra Markdown](../../src/work_management_ai/agents/orchestrator/tool_loop_contracts.py)
  yêu cầu nội dung có chữ và tối đa 8.000 ký tự. Trần này khác với
  8.192 token sinh của bộ chạy thử. Nhật ký `final_schema` không cho
  biết số ký tự thực tế nên chưa thể kết luận báo cáo quá dài.

## Ưu tiên tiếp theo

1. Đồng bộ múi giờ worker với demo và đo lại cùng hai câu hỏi. Kiểm tra
   số việc thực sự được đọc Risk trên tổng số việc người dùng yêu cầu.
2. Ghi mã lỗi xác thực cụ thể tại `final_schema` mà không ghi nội dung
   nhạy cảm. Kiểm tra khả năng sửa nhóm lời gọi không hợp lệ ở root.
3. Bổ sung kiểm thử đối chiếu tiền nhiệm trực tiếp, các bước bắt buộc
   và đề xuất chạy song song với đồ thị phụ thuộc trước khi dùng báo cáo
   để ra quyết định.
