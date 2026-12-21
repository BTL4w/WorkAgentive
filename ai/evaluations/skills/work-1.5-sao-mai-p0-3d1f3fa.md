# Sao Mai Checkout · P0 · Chạy lại theo giờ Việt Nam

Ngày 21/12/2026, `main` tại `3d1f3fa`. Mã ứng dụng giữ nguyên từ T3.
Đối chiếu với [6 lượt UTC](work-1.5-sao-mai-live-b6eb4cf.md) trên cùng
bản sao dữ liệu, manager, hai câu hỏi gốc và cấu hình DeepSeek qua
OpenRouter. Mỗi câu hỏi dùng ba hội thoại mới. Chạy 5d rồi 8d, sau đó
chạy cặp 5e và 8e rồi cặp 5f và 8f. Không thay đổi cấu hình triển khai.

Bộ chạy đặt `APP_REPORTING_TIMEZONE=Asia/Ho_Chi_Minh` trước khi nạp
ứng dụng và kiểm tra cấu hình worker. Để chẩn đoán lỗi tổng hợp, bộ chạy
ghi thêm độ dài phần văn bản trả về ở mỗi request, trạng thái rỗng và
lý do dừng. Các phép đo này không sửa nội dung gửi model.

## Điểm đối chứng trước khi chạy

Với cùng người dùng, `RiskReadService` trả 10/10 `STALE` khi dùng UTC và
10/10 `READY` khi dùng giờ Việt Nam. Bảng sau dùng để chấm kết quả.
Model chỉ nhận điểm nếu thực sự truy vấn được qua công cụ.

| Công việc | Điểm đã lưu |
|---|---:|
| Chốt quy tắc ghi nhận giao dịch | 10 |
| Dựng màn hình quét mã QR | 25 |
| Kích hoạt sandbox ngân hàng | 72 |
| Tích hợp callback thanh toán | 72 |
| Viết bộ kiểm thử với máy chủ giả lập | 16 |
| Kiểm thử giao dịch QR đầu cuối | 72 |
| Xuất bảng đối soát theo ngày | 70 |
| Hiển thị lịch sử thanh toán cho thu ngân | 75 |
| Nghiệm thu thanh toán QR | 78 |
| Triển khai thử tại 5 cửa hàng | 70 |

## Đánh giá từng lượt

- **5d** đọc đủ 10 việc, 11 cạnh và 2 blocker. Orchestrator yêu cầu
  nhóm công cụ không được phép chạy song song, hết lượt sửa và dừng
  trước khi đọc Risk.
- **8d** gặp `WORK_LIMITATION_TOO_LONG` ở lần giao đầu vì một ghi chú
  vượt 600 ký tự. Lần giao lại lấy được 10 việc, 11 cạnh và 2 blocker.
  Hai lần tổng hợp đều bị từ chối tại `final_schema`. Báo cáo dài
  10.888 rồi 9.759 ký tự, tương ứng 6.762 và 6.039 token đầu ra.
  Cả hai kết thúc với `stop` và vượt giới hạn Markdown 8.000 ký tự.
- **5e** xác nhận đúng phân công của 10 việc, nêu đúng hai điểm 72 cho
  sandbox và callback, tránh đoán ngày hoàn thành và nói rõ chưa đọc 8
  việc. Câu hỏi đã yêu cầu điểm từng việc nên câu trả lời còn thiếu.
- **8e** xác định đúng 6 việc sau sandbox, 5 việc sau callback, yêu cầu
  30 giao dịch và hai điểm 72. Tuy nhiên, khẳng định ngân hàng là nguyên
  nhân duy nhất và không còn cơ hội giữ mốc 22/12 vượt quá bằng chứng.
  Thiếu thời lượng và lịch cấp mã nên có thể đánh giá rủi ro cao và
  khuyến nghị phương án dự phòng. Báo cáo cũng bỏ sót nghiệm thu khi
  liệt kê nút chung của cả ba đường tới triển khai.
- **5f** xác nhận đúng phân công, quan hệ phụ thuộc và giới hạn dự báo.
  Chỉ báo điểm 72 của sandbox, thiếu 9 việc.
- **8f** đọc được điểm 72 của sandbox. Hai lần tổng hợp dài 10.191 và
  8.830 ký tự, tương ứng 6.183 và 5.974 token đầu ra. Cả hai kết thúc
  với `stop` và bị từ chối tại `final_schema`.

## Kết quả đo

| Ca | Run | Kết quả | Giây | Gọi model | Token vào | Token ra | USD | Tool root | Tool specialist | Byte lịch sử cuối | Chênh token |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5d | 213defa5 | TOOL_BATCH_REQUIRES_READS | 37,55 | 7 | 62807 | 4916 | 0,0056807484 | 2 | 4 | 23367 | 263 |
| 5e | 4e7bedb9 | ANSWERED | 37,86 | 7 | 66108 | 4522 | 0,0045864366 | 2 | 7 | 30236 | 263 |
| 5f | 0b4e5e54 | ANSWERED | 51,68 | 11 | 111026 | 5863 | 0,0067959429 | 3 | 6 | 34845 | 263 |
| 8d | 4b0f9f06 | MODEL_INVALID_OUTPUT | 106,77 | 12 | 108727 | 21997 | 0,0111055056 | 3 | 7 | 25376 | 263 |
| 8e | 4a1715b3 | ANSWERED | 43,27 | 6 | 59305 | 7472 | 0,0055314681 | 2 | 7 | 30597 | 263 |
| 8f | 6990338b | MODEL_INVALID_OUTPUT | 77,58 | 10 | 96455 | 15063 | 0,0098510799 | 3 | 6 | 36358 | 263 |

Đối chiếu theo chuỗi token của từng lượt như đợt UTC. 53/53 request
thành công ở tầng HTTP, 504.428 token vào, 59.833 token ra, tổng
0,0435511815 USD. Trung vị 47,5 giây. Cả hai đợt tốn 0,0867259302 USD.
Mã băm 5 bảng nghiệp vụ trước và sau trùng nhau. Cả 6 lượt dùng
`token_counter`, không rút gọn hoặc bỏ bằng chứng ở lần gửi cuối.
Ước lượng đầu vào lần cuối cao hơn số liệu nhà cung cấp 263 token.

## Kết luận và đề xuất

Hai đợt đều có 3/6 lượt trả lời, 0/6 đạt đầy đủ theo đánh giá thủ công,
2 lỗi đầu ra, 1 lỗi nhóm công cụ và 0 lỗi lịch sử. Các điểm thực sự
đọc ở P0 đều đúng và có trạng thái READY. Mẫu nhỏ, chưa đủ để kết luận
về tần suất lỗi dài hạn hay hiệu quả riêng của nhánh rút gọn T3.

Ưu tiên P1 là cải thiện phản hồi khi vượt
[giới hạn Markdown](../../src/work_management_ai/agents/orchestrator/tool_loop_contracts.py).
Cả 4 bản bị từ chối ở 8d và 8f đều vượt 8.000 ký tự. Bản 8e dài 6.888
ký tự được chấp nhận. [Hướng dẫn sửa hiện tại](../../src/work_management_ai/agents/orchestrator/runner.py)
chỉ yêu cầu gọi tool hợp lệ hoặc trả lời Markdown. Nên truyền lý do,
độ dài thực tế và giới hạn để model tự rút gọn, giữ nguyên dữ kiện và
cảnh báo quan trọng. Kiểm thử riêng khả năng đọc đủ điểm từng việc và
khả năng phục hồi khi nhóm công cụ bị từ chối.

## Cập nhật P1 về giới hạn đầu ra

Orchestrator và backend dùng chung [giới hạn tin nhắn](../../src/work_management_ai/schemas/chat_limits.py).
Tổng nội dung các khối `text` trong một câu trả lời được phép dài tối đa
20.000 ký tự Unicode. Toàn bộ danh sách khối sau khi chuyển sang JSON UTF-8,
kể cả thẻ đính kèm, vẫn phải nằm trong 64 KiB. Ký tự nhiều byte hoặc ký tự
cần escape có thể khiến tin nhắn chạm trần byte trước trần ký tự.

Khi vượt một trong hai giới hạn, model nhận số đo thực tế, đơn vị và mức
tối đa trong lượt sửa hiện có. Nếu lần sửa vẫn vượt giới hạn, runtime trả
`MODEL_INVALID_OUTPUT`. Ngân sách token và số lần sửa giữ nguyên. Bản xem
trước khi streaming vẫn giới hạn ở 8.000 ký tự và có thể bị hủy trong lúc
chờ câu trả lời cuối cùng. Tin nhắn hợp lệ được lưu đầy đủ.

Đầu vào người dùng vẫn giới hạn ở 8.000 ký tự. Khi tạo
`ConversationExcerpt` từ câu trả lời dài, hệ thống giữ phần đầu và cuối,
đánh dấu phần giữa đã lược bỏ và tính cả dấu này vào 8.000 ký tự.
Bản tóm tắt nội bộ của tool loop vẫn giới hạn ở 4.000 ký tự.

Các ca kiểm thử tại [tool loop](../../src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py)
dùng phản hồi mô phỏng để kiểm tra biên ký tự, byte và tổng nhiều khối.
Kết quả live ở trên là mốc trước P1.
