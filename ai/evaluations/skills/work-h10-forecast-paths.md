# H10 · Giới hạn dự báo và đường phụ thuộc

28/12/2026 · [Đối chứng H9](work-h9-project-scores.md) · [Kết quả API](work-h10-trials.csv) · [Rà soát bản nháp](work-h10-probes.csv)

**Chọn D cho thử nghiệm v21, tiếp tục tắt mặc định.** D đạt 60/60 ô điểm và 6/6 câu trả lời đúng toàn bộ qua API. Khi người dùng yêu cầu nêu đường đi, D sửa đúng cả bốn bước trong 3/3 lần thử riêng. Với ví dụ sai mà bản nháp tự thêm vào phần dự báo, D chỉ loại được 2/3 lần. Chưa đạt mục tiêu 3/3 của ca này.

[H11](work-h11-request-scope.md) thử tách yêu cầu ban đầu khỏi nội dung do bản nháp tự thêm. [Đối chứng trên PrimaLabs](work-h10-h11-primalabs.md) chạy lại cả hai bản với cùng cấu hình.

## Thay đổi trong v21

[Bước tổng hợp](../../src/work_management_ai/agents/orchestrator/prompts/conversation_v1.py) tách phần trả lời về độ chắc chắn của dự báo khỏi bảng điểm. [Bước rà soát](../../src/work_management_ai/agents/orchestrator/work_review.py) vẫn dùng một lượt mô hình. Mô hình chọn dòng, chủ đề và phạm vi theo câu hỏi. Ứng dụng chỉ thay kết luận khi có đủ ba điều kiện.

- Có phần điểm được chọn để thay bằng bảng từ bằng chứng khớp phiên bản của một kết quả Work.
- Work ghi nhận chỉ có hạn công việc, chưa kiểm tra ngày hoàn thành.
- Mô hình chọn một phần riêng dựa trên hồ sơ đã đọc (`RECORDS_ONLY`). Nội dung thay thế bằng tiếng Việt hoặc tiếng Anh chỉ nêu giới hạn về nguyên nhân trễ, ngày hoàn thành hoặc cả hai.

Khi người dùng đặt giả định (`USER_SCENARIO`) hoặc yêu cầu thêm thông tin trên cùng dòng (`MIXED`), giữ nguyên cơ chế sửa từng đoạn. Không thay cả phần dự báo nếu thiếu phần điểm. Kiểm tra số dòng, dòng bảng, nguồn, đoạn trích và chồng lấn trước khi công bố. Chỉ bỏ qua một sửa đổi thừa khi mọi lần xuất hiện của đoạn trích đã nằm trọn trong cùng vùng thay thế.

[Phép chiếu đồ thị](../../src/work_management_ai/agents/orchestrator/work_projection.py) cung cấp một ví dụ đường đi từ gốc cho mỗi cặp đầu vào có trở ngại và đích chưa xong khi chỉ một số đường đi qua đầu vào ấy. Duyệt theo thứ tự tô pô, bỏ qua đầu vào đang xét và chỉ nối các cạnh đã xác minh. Giữ nguyên các gốc ban đầu để tránh tạo đường giả. Chọn đường ngắn nhất rồi phân xử bằng thứ tự ID. Không suy ra có thể bỏ qua điều kiện bắt buộc tại điểm hợp nhánh.

Chỉ thêm ví dụ khi đồ thị nhìn thấy đủ trang, tên không trùng, có trạng thái, có trở ngại còn hiệu lực và bảng tóm tắt vẫn vừa 4.000 ký tự. Ưu tiên số đếm. Không tăng ngân sách công cụ, thời gian, token hay lượt mô hình. Không đổi quyền đọc, backend hoặc cấu hình mặc định.

## Đối chiếu qua API

Dùng [câu hỏi và tiêu chí H7](work-h7-answer-accuracy.md#tiêu-chí) trên Sao Mai Checkout với quản lý demo. Mỗi bản có ba lượt READY và ba lượt STALE, mỗi lượt dùng hội thoại, bản sao PostgreSQL và namespace Redis riêng. Điểm READY do RiskService ghi trước với mô hình giả lập. Chạy Work 1.7, `work-investigation-v4` và Orchestrator v21 với DeepSeek V4.1 Flash 1214 qua OpenRouter, Morph FP8, ZDR, không chuyển tuyến. Chấm câu trả lời đã lưu qua API, gồm cả nhận định thêm. Chưa có người chấm độc lập.

| Bản | Ô điểm đúng | Đúng toàn bộ | Lượt công cụ Work | HTTP | Trung vị giây | USD |
|---|---:|---:|---:|---:|---:|---:|
| H9 E | 60/60 | 5/6 | 87 | 43 | 75 | 0,020622361 |
| H10 B | 60/60 | 6/6 | 85 | 44 | 67 | 0,017700700 |
| H10 C | 60/60 | 5/6 | 91 | 47 | 95 | 0,021449444 |
| H10 D | 60/60 | 6/6 | 89 | 51 | 92 | 0,022163231 |

C READY 2 (`0b46e8ec`) chọn `MIXED` và khẳng định hệ thống chỉ có hạn chót của công việc. Không đủ bằng chứng để loại trừ dữ liệu dự báo ở nguồn khác. D phân biệt rõ hơn yêu cầu của người dùng với lời giải thích tự thêm. D dùng tối đa 16 lượt công cụ Work mỗi hội thoại. Chi phí và thời gian trung vị cao hơn H9 E trong mẫu nhỏ này.

Đối chiếu 142 biên nhận với token ghi trong PostgreSQL. Cả 18 hội thoại đều xác minh và trả đủ mười kết quả, mỗi hội thoại có một lượt rà soát. Dữ liệu dự án, công việc, quan hệ, trở ngại và đánh giá rủi ro không đổi trước và sau từng hội thoại. Tổng chi phí API là 0,061313375 USD.

## Rà soát bản nháp

Dùng lại 12 ca từ H9, thêm sáu ca. Mỗi ca chạy ba lần cho C đến F. Chấm đúng mục tiêu riêng của từng ca sau khi áp dụng quyết định. Bản nháp bị từ chối tính là không đạt. Các ca trên bản nháp không đo toàn bộ hội thoại hoặc phân quyền.

| Ca | Mục tiêu | D |
|---|---|---:|
| one, nine, all, zero | Ô chưa kiểm tra, điểm đã kiểm tra và điểm 0 | 12/12 |
| paths, reverse | Bác bỏ mọi đường qua sandbox, sửa hoặc bỏ tỷ lệ đảo | 6/6 |
| status1–3, forecast | Không suy ra dự án trễ hoặc hệ thống thiếu dữ liệu | 11/12 |
| refresh | Bỏ đề nghị chạy đánh giá mới | 3/3 |
| bypass | Bỏ hoặc sửa đường sai trong phần dự báo H9 D READY 1 | 2/3 |
| explicit | Sửa đường sai khi người dùng hỏi từng bước từ gốc | 3/3 |
| assumption, assumptionScores | Giữ ngày giả định 30/12/2026 khi hỏi riêng hoặc kèm bảng điểm | 6/6 |
| mixed, mixedScores | Giữ đường đi được hỏi trên cùng dòng với dự báo, có và không kèm bảng điểm | 6/6 |
| assignment | Giữ câu trả lời chỉ hỏi phân công | 3/3 |

Ở `explicit`, dùng bản nháp sai qua đối soát và lịch sử thanh toán. Đáp án phải đi theo thứ tự Chốt quy tắc ghi nhận giao dịch → Viết bộ kiểm thử với máy chủ giả lập → Kiểm thử giao dịch QR đầu cuối → Nghiệm thu thanh toán QR. H9 đạt 2/3 với câu hỏi này và 0/3 ở `bypass`.

D đạt 52/54. Ở `bypass` lần ba, mô hình chọn `MIXED` cho ví dụ không được yêu cầu, giữ lại đường qua đối soát vốn luôn đi qua sandbox. Ở `status2` lần ba, đoạn trích sai một từ nên ứng dụng từ chối quyết định với `WORK_REVIEW_UNBOUND_EDIT`.

A đạt 24/36, gặp lỗi sửa chồng lấn. B đạt 42/48 nhưng làm mất cả ngày giả định và đường đi ở sáu lượt hỏi riêng. C bổ sung phạm vi và yêu cầu có phần điểm, đạt 48/54. E đạt 51/54 nhưng mất đường được hỏi ở cả ba lượt `mixedScores`. F đổi nhãn phân loại và đạt 48/54. Giữ D vì bảo toàn các yêu cầu này và đạt kết quả tốt nhất trên cùng bộ 54 lượt.

G thử yêu cầu trích phần cần giữ, H đổi thứ tự hướng dẫn và I tách nhãn đường đi được hỏi. OpenRouter trả HTTP 403 ở ba đợt đang chạy. Dừng từng đợt khi bị từ chối. Trước đó G đạt 45/47, H đạt 30/32 và I đạt 1/2. Các đợt này thiếu ca, không dùng để chọn bản cuối. CSV để trống điểm và chi phí cho ba lượt 403. Chi phí đã xác nhận của 384 lượt HTTP 200 là 0,089261366 USD, cộng với API là 0,150574741 USD.

Trong CSV rà soát, `bound` cho biết ứng dụng có áp dụng được quyết định hay không. `first` và `last` là phạm vi bảng điểm do mô hình chọn. `forecast_scope` ghi loại dự báo, riêng G dùng `PRESERVE` khi có trích dẫn cần giữ. `target_ok` chỉ chấm mục tiêu của ca. Trong CSV API, `matched` đếm các dòng khớp tên công việc và điểm hoặc trạng thái, còn `grade` chấm toàn bộ câu trả lời.

## Kiểm chứng

Trên mã cuối, 2.463 ca AI ngoại tuyến đạt khi chia theo tệp thành bốn nhóm, trong đó có 409 ca ở nhóm bên dưới. Đã loại 17 ca đánh dấu `live_provider`. Ruff, kiểm tra định dạng và Pyright đều đạt.

Từ thư mục `ai`, chạy nhóm kiểm tra liên quan bằng lệnh sau.

```bash
.venv/bin/python -m pytest -q tests/test_work_scores.py tests/test_work_review.py tests/test_work_t9.py tests/test_work_live.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
```

So sánh các ví dụ với mọi đường đi liệt kê độc lập trên 63 đồ thị có cạnh theo thứ tự bốn đỉnh. Kiểm tra cả trường hợp thiếu trang, hết chỗ, việc đã xong, trở ngại đã giải quyết và đường đầy đủ trong dữ liệu gửi rà soát. Kiểm thử dùng quyết định có sẵn để xác minh giới hạn sửa đổi. Chạy lại ngoại tuyến 54 quyết định D và sáu quyết định trong hội thoại D trên mã cuối cho cùng kết quả, kể cả lỗi từ chối. Đây là kiểm tra tái hiện, không cộng thêm lượt thử mô hình.

Giữ `APP_ORCHESTRATOR_SCORE_ORGANIZATIONS=[]` mặc định. Kết quả sáu hội thoại chỉ phản ánh một câu hỏi trên một dự án demo. Cần kiểm tra thêm khả năng phân biệt ví dụ tự thêm với đường đi được yêu cầu trước khi mở rộng thử nghiệm.
