# So sánh hai dự án với Codex App Server

Ngày 01/01/2027 theo giờ Việt Nam. [Chương trình](ablation/codex_progress.py) dùng Codex CLI 0.180.0, tài khoản ChatGPT, tốc độ Standard và mức suy luận `low`. Mỗi phép đo dùng một thread tạm thời với `isolatedDynamicTools` của bản CLI này. Tính năng [dynamic tools của App Server](https://learn.chatgpt.com/docs/app-server) còn thử nghiệm. Chương trình chỉ đọc bốn dự án giả lập trong bộ nhớ. Cấu hình ứng dụng và điểm T42 giữ nguyên.

## Đo hai lượt đọc chạy đồng thời

**Chọn `batch` khi cần model tổng hợp sau khi nhận dữ liệu.** Nếu chỉ cần so sánh các số liệu đã xác định, `plan` tiết kiệm thêm một lần gọi model. Hai chế độ này chạy đồng thời hai lượt đọc trong chương trình thử nghiệm. Số lệnh do model phát ra được đo riêng.

[Chín lượt thử mới](codex-progress-parallel.jsonl) dùng GPT-6 Luna thật, ba cặp A/B, C/D và B/A, một lượt mỗi cặp cho từng cách. Nguồn dữ liệu giả lập chờ 500 ms mỗi lần đọc để mô phỏng I/O. Đổi thứ tự ba cách chạy giữa các cặp. Chín lượt đều đúng. Thời gian tính cả độ trễ mô phỏng. Không so sánh trực tiếp với bảng ban đầu bên dưới.

| Cách | Lệnh native mỗi ca | Bước model mỗi ca | Hai lượt đọc chồng thời gian | Trung vị toàn ca | Tổng token ba ca | Credit ước tính |
|---|---:|---:|---:|---:|---:|---:|
| `native` · đọc từng dự án | 2 | 3 | 0/3 | 5,228 s | 2.996 | 0,00955 |
| `batch` · một lệnh nhận danh sách dự án | 1 | 2 | 3/3 | 3,765 s | 2.100 | 0,00669 |
| `plan` · Python xử lý danh sách và tính kết quả | 0 | 1 | 3/3 | 2,342 s | 540 | 0,00204 |

**Cách xác định.** Máy khách tiếp tục nhận sự kiện trong khi xử lý lệnh. Khi có hai lệnh `item/tool/call` riêng, kiểm tra xem lệnh thứ hai đến trước hay sau phản hồi đầu tiên. Đo khoảng chồng lấn của hai lượt đọc bằng thời điểm kết thúc sớm nhất trừ thời điểm bắt đầu muộn nhất. Số bước từ thống kê token chỉ dùng để đối chiếu. Với A/B ở chế độ `native`, máy khách trả kết quả A ở 2.804 ms và nhận lệnh B ở 3.836 ms. Ở chế độ `batch`, hai lượt đọc cùng bắt đầu ở 2.041 ms và kết thúc ở 2.543 ms. Mỗi lệnh được kiểm tra trước khi đọc. Chỉ chấp nhận tối đa hai mã riêng biệt trong bốn mã giả lập. Nhóm tác vụ bị hủy nếu một nhánh lỗi.

**Vì sao khác phép thử giả lập cũ.** Khi dùng nhà cung cấp Responses giả lập trên localhost với Codex 0.180.0, cấu hình gpt-5.4 gửi `parallel_tool_calls=true` với danh sách `tools`. Cùng thí nghiệm với tên model gpt-6-luna, gpt-6.1-terra và gpt-6.2-sol gửi `parallel_tool_calls=false` và khai báo qua `additional_tools`. Máy chủ giả trước đó chủ động phát hai lệnh và chỉ kiểm tra khả năng chuyển tiếp của Codex. Thí nghiệm cục bộ không quan sát được nội dung yêu cầu tới dịch vụ ChatGPT thật. [App Server](https://learn.chatgpt.com/docs/app-server) và schema `turn/start` của bản CLI này không công bố tùy chọn đặt cờ đó. [Tùy chọn cùng mục đích cho MCP](https://learn.chatgpt.com/docs/config-file/config-reference) có phạm vi từng máy chủ MCP.

Sáu lần chẩn đoán riêng với Luna thật có thời gian chờ phản hồi đầu tiên tối đa một giây. Bao gồm đối chứng, hai cách yêu cầu phát lệnh cùng lúc, bỏ schema đầu ra, tăng suy luận lên medium và thử chỉ dẫn Code Mode kèm kết quả có schema. Cả sáu đều nhận lệnh thứ hai sau khi trả kết quả đầu tiên. Ước tính 0,019565 credit cho sáu lần này, ngoài 0,01828 credit cho bảng trên. Không suy rộng sang mọi model hay phiên bản Codex. Chưa đo tốc độ trên cơ sở dữ liệu thật.

Để lặp lại một ca với cùng độ trễ, chạy từ `ai`. Lệnh này dùng hạn mức Codex.

```bash
.venv/bin/python -m evaluations.skills.ablation.codex_progress --live gpt-6-luna ab batch --delay-ms 500
```

## Kết quả ban đầu không thêm độ trễ

Chọn **GPT-6 Luna với danh sách đọc** cho bài kiểm tra này. Cả Luna và Terra đều lấy đúng hai dự án trong mỗi ca. Với cách gọi trực tiếp, Codex cần ba bước cho từng ca. Khi ứng dụng nhận danh sách đọc, một bước là đủ. Mỗi ca chỉ đo một lần trên mỗi cấu hình ở bảng dưới.

| Model | Cách chạy | Ca so sánh hoàn tất | Token vào + ra | Trung vị thời gian mỗi ca | Credit ước tính cả nhóm |
|---|---|---:|---:|---:|---:|
| GPT-6 Luna | Gọi trực tiếp | 3 | 2.790 + 186 | 4,095 s | 0,00930 |
| GPT-6 Luna | Danh sách đọc | 3 | 471 + 97 | 1,888 s | 0,00239 |
| GPT-6.1 Terra | Gọi trực tiếp | 3 | 2.790 + 186 | 5,662 s | 0,09300 |
| GPT-6.1 Terra | Danh sách đọc | 3 | 471 + 69 | 2,128 s | 0,02040 |
| GPT-6.2 Sol | Gọi trực tiếp | 1 | 981 + 62 | 21,296 s | 0,06455 |
| GPT-6.2 Sol | Danh sách đọc | 1 | 182 + 23 | 5,145 s | 0,01485 |

Trên Luna, tổng token giảm 80,9% và credit ước tính giảm 74,3%. [Bảng giá Standard](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business) tính lần lượt 2,5 / 12,5, 25 / 125 và 50 / 250 credit cho mỗi triệu token vào / ra của Luna, Terra và Sol. Không có token đầu vào đọc từ cache trong các biên nhận. Các con số là ước tính theo token, không xác nhận khoản trừ trên tài khoản. Thời gian từ lúc gửi `turn/start` tới khi xử lý xong kết quả, loại khởi động CLI. Số bước đếm các lần tổng token thay đổi trong sự kiện `thread/tokenUsage/updated`.

- Ba ca lần lượt hỏi A và B (75%, 60%), C và D (40%, 70%), B và A (60%, 75%). Trong ca chỉ hỏi về công thức, Luna và Terra đều trả danh sách rỗng. Ca này chỉ chấm quyết định không đọc dữ liệu.
- Sol hoàn tất 2/4 lần gửi. Lần đầu gọi trực tiếp A/B bị lỗi chưa rõ mã, lần thử lại thành công. Lượt yêu cầu danh sách C/D gặp `serverOverloaded`. Dừng thử Sol sau đó. Không suy rộng từ một cặp thành công.
- [Biên nhận](codex-progress.jsonl) gồm 14 lượt so sánh thành công, hai lượt không cần đọc, một lần kiểm tra lại và hai lỗi không có tổng token. 17 lượt có số liệu tương ứng khoảng 0,21201 credit. Trước đó đã thử riêng hai lượt Luna để kiểm tra giao thức, khoảng 0,00450 credit. Loại hai lượt này khỏi bảng vì câu hỏi và schema khác.

## Hai cách chạy

- `native` cung cấp hàm `get_progress` qua `dynamicTools`. Codex yêu cầu đọc từng dự án. Python kiểm tra tên hàm, mã lệnh gọi, đối số và giới hạn hai lượt đọc, rồi trả kết quả theo yêu cầu. Codex tự gọi tiếp và tính các tỷ lệ theo thứ tự câu hỏi. Chưa quan sát thấy hai lệnh trong cùng một bước ở các lượt hoàn tất.
- `plan` dùng `outputSchema` để yêu cầu danh sách mã dự án. Python kiểm tra danh sách, tạo `ToolCall`, ghép `ToolItem` theo mã lệnh gọi, kiểm tra lịch sử và tính chênh lệch tại chỗ. Bài thử chỉ có một loại thao tác, các tỷ lệ đều nguyên và mẫu số đều dương. Phần tiết kiệm có được nhờ chuyển cả việc tính toán sang Python. Trả danh sách trong một lượt chưa chứng minh các thao tác được thực thi đồng thời.

Trong ca B/A, Luna đề xuất đọc A trước B. Phiên bản đầu gắn nhãn theo vị trí nên có thể đảo hai tỷ lệ. Đã gắn tỷ lệ với mã dự án và chuyển các kết quả cục bộ cũ sang cùng dạng theo thứ tự đọc đã ghi. Kiểm thử ngoại tuyến tính lại từ dữ liệu gốc. Lần chạy thật bổ sung có `phase=recheck` vẫn đọc A trước B và trả đúng A 75%, B 60%. Bảng trên loại lần kiểm tra lại.

Không chuyển dữ liệu dự án thật cho Codex. Chưa đánh giá dữ liệu dài, quyền truy cập ứng dụng, chấm bản nháp Work hay toàn bộ luồng T42. Codex vẫn quản lý vòng lặp ở chế độ gọi trực tiếp. Chưa có cơ sở dùng nó thay thế API inference tổng quát.

## Chạy lại

Từ thư mục `ai`, phát lại các biên nhận trên máy mà không gọi model.

```bash
.venv/bin/python -m pytest -q tests/test_codex_progress.py
```

Hai lệnh dưới đây **dùng hạn mức Codex**. Mỗi lệnh chạy một ca, yêu cầu tài khoản ChatGPT, giới hạn 40 giây xử lý sau khi mở tiến trình và dừng nếu model, tốc độ hay chế độ cô lập không đúng. Không tự chuyển sang OpenRouter.

```bash
.venv/bin/python -m evaluations.skills.ablation.codex_progress --live gpt-6-luna ab native
.venv/bin/python -m evaluations.skills.ablation.codex_progress --live gpt-6-luna ab plan
```
