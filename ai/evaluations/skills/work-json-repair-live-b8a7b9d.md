# Kiểm thử live JSON và Sao Mai Checkout ngày 22/12/2026

Commit `b8a7b9d` trên `main`. DeepSeek `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter, chỉ dùng `sail-research/fp4`, ZDR, tắt chuyển nhà cung cấp. Đếm lần gọi bộ phục hồi bằng hàm bọc trong tiến trình kiểm thử, không sửa nội dung phản hồi.

## Thử trực tiếp Gateway

Yêu cầu model chép nguyên văn từng chuỗi dưới đây. Đối chiếu nội dung từ HTTP trước khi Gateway xử lý. Model đã chép đúng cả 5 chuỗi, mỗi ca một yêu cầu HTTP 200.

| Phản hồi thực | Kết quả |
|---|---|
| `{"answer":"LIVE_OK"}` | Trả `LIVE_OK`, không gọi bộ phục hồi |
| `{answer: 'LIVE_OK'}` | Khôi phục, trả `LIVE_OK` |
| `{"result":"LIVE_OK" "confidence":0.9}` | Khôi phục, trả `LIVE_OK` |
| `{"answer":"LIVE_OK}` | Từ chối chuỗi bị cắt với `content_shape` |
| `{"answer":"first","answer":"LIVE_OK",}` | Từ chối khóa trùng với `content_shape` |

Thử thêm 3 lượt qua StructuredOutputGateway ở chế độ JSON, schema chỉ có trường `answer` kiểu chuỗi. Lượt đối chứng hợp lệ trả đúng giá trị. Ở hai lượt yêu cầu chép `{answer:'LIVE_OK'}` và `{wrong:'LIVE_OK'}`, model đã thay đổi văn bản. Cả hai qua schema, chỉ lượt đầu trả đúng `LIVE_OK`. Không lượt nào gọi bộ phục hồi. Vì vậy chưa kiểm chứng được nhánh sửa JSON của adapter này bằng model thật. Tổng 8 lượt thử Gateway tốn 0,00007788 USD.

## Chạy qua ứng dụng

Dùng API ASGI và worker thật trên bản sao riêng của dữ liệu demo, Work 1.7 và release `work-investigation-v4`. Chạy một lượt mỗi ca theo [cách phát lại Sao Mai](work-1.7-sao-mai-live-563f65c.md), giữ mốc lịch sử cho ca 7. Đối chiếu bằng ID run trong PostgreSQL. Cột model ghi số yêu cầu Orchestrator trên tổng số yêu cầu của run.

| Ca | Run | Trạng thái | Giây | Model | Tool | Handoff | Tool của Work |
|---|---|---|---:|---:|---:|---:|---:|
| 3 | `5ae32d21` | ANSWERED | 47 | 3/6 | 5 | 1 | 3 |
| 5 | `effe5b68` | ANSWERED | 72 | 3/8 | 13 | 1 | 11 |
| 7 | `582a08a5` | ANSWERED | 111 | 2/9 | 16 | 1 | 15 |
| 8 | `51c67999` | ANSWERED | 61 | 3/5 | 6 | 1 | 4 |

- Ca 3 bác bỏ đúng hai nhận định và tìm thấy nhánh qua máy chủ giả lập. Có 2 trong 3 đường đến nghiệm thu đi qua callback.
- Ca 5 trả lời thiếu thông tin phân công và điểm Risk. Work đã đọc Risk 7 lần. Ngân sách của child là 22 lượt, đã dùng hoặc dành cho xác minh 18 lượt. Nhóm tiếp theo cần 6 lượt trong khi còn 4. Work dừng với `BUDGET_EXHAUSTED` và `budget_stop.code=TOOL_BATCH`. Orchestrator trả lời giới hạn dữ liệu, dù trạng thái ngoài cùng là `ANSWERED`.
- Ca 7 xác định blocker sandbox ngân hàng, dùng đúng ngày 22/12 và đề xuất lịch 22–24/12.
- Ca 8 nêu đúng 6 việc quá hạn trong 10 việc, xác định ngân hàng chưa cấp mã merchant sandbox cho 5 cửa hàng.

Work xác minh thành công 3/4 lượt. Không ghi nhận bản sửa JSON thành công trong 4 ca nghiệp vụ. Có hai lần hàm phục hồi từ chối đầu vào, bộ đếm cũng bao gồm bước kiểm tra văn bản đi kèm lệnh tool. Không suy ra đó là hai câu trả lời cuối bị từ chối.

28 phản hồi HTTP 200, 342.411 token vào, 33.529 token ra, 0,0245029284 USD. Tổng với 8 lượt Gateway là 0,0245808084 USD. Dấu vân tay dữ liệu dự án, công việc, phụ thuộc, blocker và Risk không đổi trước và sau khi chạy. Đã tắt tiếp nhận v4 trên bản sao sau thử nghiệm. Mỗi ca chỉ chạy một lần, chưa đủ để kết luận mức cải thiện so với 12 lượt trước.
