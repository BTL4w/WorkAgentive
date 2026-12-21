# Sao Mai Checkout · P1 · Giới hạn câu trả lời

Ngày 21/12/2026 trên `main` tại `3a29906`. Chạy lại hai câu hỏi của
[P0](work-1.5-sao-mai-p0-3d1f3fa.md) trong sáu hội thoại mới với cùng
manager demo và bản sao PostgreSQL. Chạy 5g rồi 8g, tiếp theo là cặp
5h và 8h, cuối cùng là cặp 5i và 8i. Điểm đối chứng của 10 việc đều
`READY` trong múi giờ `Asia/Ho_Chi_Minh`.

Giữ cấu hình [đợt T3](work-1.5-sao-mai-live-b6eb4cf.md) cho DeepSeek
`deepseek/deepseek-v4.1-flash-1017` qua OpenRouter, Sail Research FP4,
ZDR, không fallback, tắt streaming và đặt 8.192 token nếu request
chưa giới hạn đầu ra. Dùng chuỗi token vào và ra của từng run để ghép
với biên nhận HTTP vì thứ tự nhận job có thể khác thứ tự tạo hội thoại.

## Kết quả

P1 trả lời 6/6 lượt so với 3/6 ở P0. Không gặp `MODEL_INVALID_OUTPUT`
(P0 có 2 lượt), `TOOL_BATCH_REQUIRES_READS` (P0 có 1 lượt) hay
`HISTORY_LIMIT`. Cả sáu câu trả lời đều kết thúc với `stop`. Các khối
tin nhắn lưu trong PostgreSQL khớp hoàn toàn với bản phát hành đã xác
minh của Orchestrator. Độ dài của 5g, 5h và 5i lần lượt là 2.419, 3.632
và 2.525 ký tự. Ba báo cáo 8g, 8h và 8i dài 7.986, **9.260** và **10.321**
ký tự. Hai bản sau vượt giới hạn cũ, phần JSON lưu trữ tương ứng là
12.011 và 13.465 byte. Chưa có lượt live nào chạm giới hạn mới để
đánh giá việc model tự sửa.

| Ca | Run | Kết quả | Giây | Gọi model | Token vào | Token ra | USD | Tool root | Tool specialist | Byte lịch sử cuối | Chênh token |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5g | 371d77a0 | ANSWERED | 36,4 | 7 | 70920 | 4064 | 0,0046984110 | 2 | 8 | 30423 | 263 |
| 5h | 3aa643b2 | ANSWERED | 38,45 | 6 | 59557 | 4783 | 0,0043966314 | 2 | 7 | 30947 | 263 |
| 5i | 22b46bc0 | ANSWERED | 39,01 | 8 | 78044 | 4658 | 0,0055177710 | 2 | 8 | 30714 | 263 |
| 8g | 30ee6e7e | ANSWERED | 43,28 | 5 | 43029 | 9436 | 0,0049084233 | 2 | 3 | 25079 | 263 |
| 8h | c96cbd0f | ANSWERED | 67,13 | 11 | 103328 | 11399 | 0,0080759892 | 3 | 6 | 36254 | 263 |
| 8i | 5fc328a4 | ANSWERED | 61,78 | 6 | 56625 | 12978 | 0,0067813257 | 2 | 3 | 24232 | 263 |

43/43 request có biên nhận HTTP 200 và khớp sổ sử dụng, tổng 411.503
token vào và 47.318 token ra. Chi phí 0,0343785516 USD, thấp hơn 21,1%
so với 0,0435511815 USD của P0. Trung vị 41,15 giây so với 47,5 giây.
Không có bằng chứng bị bỏ ở lần gửi cuối. Mã băm năm bảng nghiệp vụ
khớp P0 trước khi chạy và giữ nguyên sau khi chạy.

## Đánh giá thủ công

- **5g** xác nhận đủ phân công và tránh dự đoán ngày hoàn thành. Đọc
  đúng hai điểm 72 của sandbox và callback. Câu mở đầu cho rằng chỉ
  hai việc có điểm READY mâu thuẫn với phần thừa nhận chưa xác minh
  tám việc còn lại.
- **5h** xác nhận đủ phân công, báo đúng điểm sandbox 72 và triển khai
  70. Dừng để hỏi người dùng có muốn tra tám điểm còn lại dù yêu cầu
  đã nêu rõ phạm vi.
- **8g** xác định đúng sáu việc quá hạn và sáu việc phụ thuộc trực tiếp
  hoặc gián tiếp vào sandbox. Có phương án dự phòng và đánh đổi.
  Quy toàn bộ nguyên nhân cho ngân hàng và loại trừ trách nhiệm nội bộ
  vượt quá bằng chứng từ một blocker đang mở.
- **8h** nêu đúng điểm triển khai 70, phân biệt blocker ngân hàng với
  nguyên nhân chưa rõ của callback và phân tích đúng hai nhánh hội tụ.
  Khẳng định không thể giữ mốc 22/12 và gọi một nhánh là đường găng
  trong khi thiếu thời lượng, lịch cấp mã và độ dự trữ tiến độ. Có thể
  đề xuất dời mốc dựa trên rủi ro cao nhưng chưa thể kết luận chắc chắn.
- **5i** xác nhận đủ phân công và báo đúng hai điểm 72. Nêu rõ tám
  điểm chưa kiểm tra nhưng vẫn kết thúc sớm.
- **8i** mô tả đúng hai nhánh, tác động tới sáu việc và các đánh đổi.
  Kết luận chắc chắn mất mốc 22/12 khi thiếu thời lượng. Báo cáo đếm
  ba việc chưa bắt đầu trong sáu việc trước triển khai, trong khi chính
  phần hiện trạng liệt kê bốn việc.

## Kết luận

Theo đánh giá thủ công, 0/6 lượt đáp ứng đầy đủ yêu cầu nghiệp vụ.
Cả ba lượt ca 5 chỉ xác minh 2/10 điểm. Cả ba lượt ca 8 cần điều chỉnh
độ chắc chắn của kết luận trước khi dùng trong cuộc họp. Ưu tiên tiếp
theo là kiểm tra khả năng thu thập đủ dữ liệu theo phạm vi yêu cầu và
phân biệt rủi ro cao với dự báo chắc chắn. Mẫu nhỏ, chưa thể quy thay đổi
chi phí hay tần suất gọi tool sai cho P1.
