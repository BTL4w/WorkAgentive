# H11 · Ghi nhận yêu cầu trước khi Work điều tra

28–29/12/2026 · [Đối chứng H10 D](work-h10-forecast-paths.md) · [60 lượt chạy lại](work-h11-replay.csv)

Xem [so sánh H10 D và H11 trên cùng cấu hình PrimaLabs](work-h10-h11-primalabs.md) để đối chiếu hai bản trên cùng tuyến. Kết quả bên dưới thuộc đợt thử ban đầu.

**H11 đạt 2/6 câu đúng toàn bộ qua API trên PrimaLabs. Giữ v21 tắt mặc định.** Bốn hội thoại dừng khi gặp HTTP 429. Trong 24 lượt thử riêng, mô hình nhận diện chính xác toàn bộ phạm vi 16 lần và giữ được nội dung cần thiết sau rà soát cả 24 lần. Cần phân biệt lỗi phục vụ với sai sót trong cách hiểu yêu cầu.

## Cách xử lý

Ở lần ba của H10 D, người dùng hỏi về phân công, điểm rủi ro, nguyên nhân chắc chắn gây trễ và ngày hoàn thành. Bản nháp tự thêm một đường đi sai. Bước rà soát chọn đúng dòng 22–33 nhưng gắn nhãn `MIXED`, nên ứng dụng giữ nguyên nội dung sai.

Trong v21, Orchestrator có thể khai báo [work_request](../../src/work_management_ai/tools/delegation/contracts.py) ngay trong lời gọi `delegate_agent@2` tới Work. Bảy cờ boolean ghi nhận tình trạng phân công, điểm rủi ro của từng việc, nguyên nhân chắc chắn gây trễ, ngày xong chính xác, đường phụ thuộc, giả định của người dùng và yêu cầu khác. Nếu gửi đối tượng này, phải cung cấp đủ bảy cờ. Cờ giả định chỉ đánh dấu sự hiện diện, tránh sao chép thông tin người dùng vào trường mới.

[Runtime](../../src/work_management_ai/runtime/delegation.py) chỉ đưa trường này vào khai báo khi v21 cho phép, danh sách có Work và phiên bản công cụ đã lưu hỗ trợ trường đó. Từ chối phạm vi khác null nếu đích là chuyên gia khác. Trường này thuộc lời gọi của Orchestrator, không thay đổi dữ liệu giao cho chuyên gia, tham chiếu được phép, quyền truy cập hay ngân sách. [Backend](../../../backend/app/modules/assistant/adapters/tool_loop_runtime.py) đối chiếu đầy đủ phiên bản và fingerprint của danh sách công cụ để khôi phục phiên cũ. Trường null được bỏ khỏi đối số chuẩn hóa.

[Bước rà soát](../../src/work_management_ai/agents/orchestrator/work_review.py) ghép phạm vi với đúng mã lời gọi của một kết quả Work đã hoàn tất. Nội dung do Work trả về không được phép tự khai báo phạm vi. Nếu thiếu phạm vi, giữ cách rà soát H10. Nếu có nhiều kết quả Work, không dùng một kết quả để quyết định phạm vi cho tất cả.

- Khi người dùng không hỏi bảng điểm, ứng dụng chỉ cho sửa từng đoạn. Khi không xác minh được bảng, phạm vi đã khai báo cũng không thể kích hoạt thay bảng.
- Với bảng điểm đã xác minh và dữ liệu mới cho biết hạn công việc, ứng dụng chọn giới hạn dự báo theo mục người dùng hỏi. Mô hình rà soát chọn dòng và đề xuất sửa lỗi, không phân loại lại chủ đề hay phạm vi dự báo.
- Khi có giả định, yêu cầu đường đi hoặc phân tích khác, ứng dụng giữ cơ chế sửa từng đoạn cho phần dự báo. Nếu người dùng hỏi phân công mà hai vùng thay thế chiếm hết câu trả lời, giữ lại phần văn xuôi. Vẫn cần mô hình chọn đúng ranh giới giữa các ý.

## Kết quả chạy lại

Dùng 54 quyết định rà soát và sáu hội thoại API đã lưu của H10 D. Trước tiên tái hiện H10 với bản nháp, bằng chứng và quyết định gốc. Với H11, gán cờ thủ công theo câu hỏi, giữ nguyên các đoạn sửa và chỉ số dòng. Bỏ hai trường phân loại cũ của phần dự báo. Khi không yêu cầu điểm, chỉ chuyển danh sách sửa từng đoạn. Đối chiếu toàn bộ văn bản hoặc mã lỗi. Không gọi lại nhà cung cấp.

| Nhóm | Giữ nguyên văn bản | Thay đổi | Vẫn bị từ chối |
|---|---:|---:|---:|
| Rà soát bản nháp | 52 | 1 | 1 |
| Hội thoại READY và STALE đã lưu | 6 | 0 | 0 |

- `bypass` lần ba là thay đổi duy nhất. Ví dụ sai qua đối soát được loại bỏ. Hai lần còn lại vẫn đúng. Cả ba lần hỏi đường trực tiếp và các ca cần giữ ngày giả định hoặc đường đi đều giữ nguyên văn bản.
- `status2` lần ba vẫn trả `WORK_REVIEW_UNBOUND_EDIT` do đoạn trích không khớp nguyên văn. Không hạ điều kiện kiểm tra nguồn để chấp nhận đoạn đó.
- Sáu hội thoại giữ nguyên kết quả 60/60 ô điểm. Không tính các lượt này thành sáu câu trả lời mới của H11.

Trong CSV, các cột cờ là đầu vào gán trước. Hai cột byte cộng độ dài UTF-8 của hai thông điệp rà soát với JSON Schema phản hồi được tuần tự hóa bằng `json.dumps`. Phần này giảm 1.109–4.317 byte mỗi lượt. Khai báo công cụ khi có cả Work và Risk tăng 1.491 byte theo `ToolSchema.model_dump_json(exclude_none=True)`. Phần tăng có thể xuất hiện ở nhiều bước, ngoài ra lịch sử lưu thêm đối số. Chưa thể suy ra chi phí token hoặc độ trễ toàn lượt.

## Đo trực tiếp ngày 29/12/2026

Dùng DeepSeek V4.1 Flash 1214 qua OpenRouter, chỉ cho phép `primalabs/mxfp4`, bật ZDR và tắt chuyển tuyến. Giữ Work 1.7, `work-investigation-v4` và Orchestrator v21 trong môi trường thử. Cấu hình ghim PrimaLabs không khớp hồ sơ `1214-auto-observe-v1` nên không bật khôi phục ngữ cảnh. H10 D dùng hồ sơ đó và chọn Morph ở lớp HTTP. Phiên bản mã, tuyến, ngày đánh giá và tải hệ thống đều có thể ảnh hưởng kết quả. So sánh hai đợt chỉ mang tính mô tả.

### Hội thoại qua API

Dùng [câu hỏi và tiêu chí H7](work-h7-answer-accuracy.md#tiêu-chí). Mỗi lượt dùng tài khoản quản lý demo, hội thoại mới, cơ sở dữ liệu PostgreSQL và namespace Redis riêng. Khi khôi phục toàn bộ dữ liệu cục bộ, PostgreSQL phát hiện lỗi khóa ngoại ở một tổ chức khác. Chỉ sao chép tổ chức demo cùng dữ liệu dùng chung vào cơ sở dữ liệu thử và khôi phục thành công các ràng buộc. Không sửa dữ liệu nguồn.

Ngày 29/12, RiskReadService xác nhận cả mười đánh giá cũ. Tạo mẫu READY từ dữ liệu này bằng RiskService với mô hình giả lập, kiểm tra lại cả mười điểm, gồm điểm 0. Đối chiếu bảng công việc, phụ thuộc, trở ngại, dự án và đánh giá trước và sau mỗi lượt. Đọc lại câu trả lời qua API và so với bản lưu. Chấm cả các chi tiết mô hình tự thêm, chưa có người chấm độc lập.

| Đợt chính | Đúng toàn bộ | Ô đúng trên câu trả lời | HTTP 200 / tổng | Token vào | Token ra | Trung vị giây | USD đã xác nhận |
|---|---:|---:|---:|---:|---:|---:|---:|
| H10 D · Morph | 6/6 | 60/60 | 51/51 | 499.879 | 39.054 | 92 | 0,022163231 |
| H11 · PrimaLabs | 2/6 | 20/60 | 26/39 | 226.781 | 18.443 | 80,5 | 0,006264208 |

[Từng lượt qua API](work-h11-trials.csv) ghi các lượt chính ở `sample=primary`. Mỗi trạng thái chạy ba hội thoại song song. Lượt lỗi giữ nguyên trong mẫu và tính 0/10 ô trên câu trả lời. Cột `verified` đếm số việc Work xác minh, `returned` đếm số việc trong kết quả Work và `matched` đếm số ô đúng người dùng nhận được. Cột `receipts` chỉ đếm HTTP 200 có biên nhận. Đã đối chiếu các cặp token vào và ra với PostgreSQL. HTTP 429 không có số liệu token hay chi phí.

- **READY 1 và 2** đều đúng 10/10 điểm, đủ thông tin phân công, không suy diễn nguyên nhân chắc chắn hoặc ngày hoàn thành. READY 1 còn một đoạn ngoài vùng thay thế, mô tả đúng trở ngại đang mở và đường qua máy chủ giả lập. Cả hai lượt mất 152 giây.
- **READY 3** đã xác minh và chuyển đủ mười điểm từ Work. Bước rà soát gặp HTTP 429, kết thúc với `MODEL_UNAVAILABLE`. API chỉ trả `safe_error`.
- **STALE 1–3** nhận HTTP 429 ở Work và khi Orchestrator tiếp tục. Cả ba dừng với `MODEL_RATE_LIMITED` trước khi đọc điểm. Phản hồi báo giới hạn từ nhóm tài nguyên dùng chung của nhà cung cấp (`upstream_provider_shared_pool`).
- Mô hình khai báo phạm vi trong 6/6 lượt, đúng toàn bộ 4/6 và đúng 39/42 cờ. STALE 2 đánh dấu thừa yêu cầu đường đi. STALE 3 bỏ sót nguyên nhân trễ và ngày xong. Hai lượt này dừng trước bước rà soát nên chưa thể đo ảnh hưởng của các cờ sai đến câu trả lời.

Bốn lượt lỗi làm giảm tổng token, chi phí và trung vị thời gian. Không dùng chênh lệch này để ước tính mức tiết kiệm khi trả lời thành công. Hai lượt READY thành công có tổng phí 0,003932952 USD. Ba lượt READY thành công của H10 D có tổng phí 0,013915028 USD và trung vị 112 giây.

### Bốn hội thoại bổ sung

Giữ riêng bốn hội thoại mới ở `sample=additional` để kiểm tra các trường hợp gặp 429. READY 4 vẫn bị giới hạn trước khi gọi Work nên cột `work_request` trống. Ba lượt STALE khởi động cách nhau sau đợt lỗi. Chương trình đo cho phép đợi 12 rồi 30 giây nếu gặp lại giới hạn tạm thời ở các lượt STALE này. Không cần dùng đến hai lần thử lại đó.

- **STALE 4** (`ad23cd40`) nêu đúng 10/10 đánh giá cũ nhưng chỉ đạt một phần. Mô hình khai báo thừa yêu cầu đường đi. Ứng dụng vì thế không cung cấp đoạn thay thế dự báo. Bước rà soát giữ nguyên nhận định rằng trở ngại về mẫu QR đã được xử lý ngày 09/12. Đây là ngày bàn giao mẫu, còn lịch sử ghi nhận đóng trở ngại ngày 12/12. Câu trả lời cũng gọi trở ngại sandbox là rủi ro đáng kể duy nhất dù chưa có đủ căn cứ.
- **STALE 5 và 6** đều khớp bảy cờ, nêu đúng 10/10 đánh giá cũ và trả lời đúng toàn bộ. Cả hai giữ nhận định về phân công và chỉ nêu giới hạn dự báo.

Tính cả hai đợt có năm câu trả lời, bốn câu đúng toàn bộ, một câu đúng một phần và năm lượt lỗi. Cả năm câu có đủ 50/50 ô đúng. Tổng phí xác nhận qua API là 0,012499644 USD. Đây là hai đợt có điều kiện chạy khác nhau. Khi so với H10 D, dùng sáu lượt chính.

### Kiểm tra riêng lỗi STALE 4

Giữ nguyên câu hỏi H7, bằng chứng và bản nháp của STALE 4. Gọi lại riêng bước rà soát ba lần cho mỗi giá trị của `dependency_paths`, giữ nguyên sáu cờ còn lại. Không cộng các lần này vào kết quả API hoặc 24 ca bên dưới.

| Cờ đường đi | Vùng dự báo được thay | Còn lỗi ngày 09/12 | Giữ đủ mười trạng thái |
|---|---|---:|---:|
| Bật như khai báo gốc | Không thay cả ba lần | 3/3 | 3/3 |
| Tắt theo câu hỏi | Dòng 22–28 hai lần, dòng 22–24 một lần | 0/3 | 3/3 |

Khi bật cờ, cả ba câu sau rà soát giống nguyên văn câu đã lưu qua API. Khi tắt, cả ba đều loại bỏ nhận định sai về ngày đóng trở ngại. Lần chỉ chọn dòng 22–24 vẫn để lại phần dự báo ngày xong của bản nháp bên dưới đoạn thay thế. Kết quả trên một bản nháp cho thấy rủi ro khi khai báo thừa và khi chọn thiếu dòng. Sáu lượt rà soát có phí 0,001440500 USD.

### Phạm vi và sửa bản nháp

[24 lượt thử riêng](work-h11-probes.csv) dùng tám câu hỏi, mỗi câu ba lần. Lấy yêu cầu giao việc từ [checkout_t9](../../tests/fixtures/checkout_t9.py) sau bước tìm dự án giả lập. Gọi mô hình để chọn công cụ và khai báo phạm vi. Kiểm tra đối số theo `DelegateAgentInputV2`. Dùng chính phạm vi đó cho lượt rà soát trên bằng chứng cố định của READY 1 và áp dụng quyết định bằng `WorkReview.apply`. Không thực thi công cụ do mô hình chọn trong phép thử riêng. Cách này đo bước khai báo và rà soát, không đo chất lượng điều tra hay việc tạo bản nháp.

Hai cột `expected` và `reported` ghi bảy cờ theo thứ tự `assignment_status`, `risk_scores`, `delay_cause`, `finish_date`, `dependency_paths`, `user_assumptions`, `other_requested`. Giữ số 0 đầu khi đọc CSV. Chấm phạm vi độc lập với việc bảo toàn nội dung. Cột `bound` ghi ứng dụng có áp dụng được quyết định hay không. Thời gian từng bước tính bằng giây, từ lúc gửi HTTP đến khi nhận kết quả.

Mô hình khai báo đủ 24/24, khớp 160/168 cờ và 16/24 bộ cờ. Các cờ phân công, điểm, nguyên nhân trễ, ngày xong và giả định đều đúng 24/24. Ba lần mô hình đánh dấu thêm yêu cầu đường đi khi chỉ có giả định về ngày. Năm lần mô hình đánh dấu thêm yêu cầu khác khi đã có yêu cầu đường đi. Không lần nào bỏ sót cờ cần bật.

| Ca | Điều kiện chấm bản nháp sau khi sửa | Khớp cả bảy cờ | Đạt mục tiêu |
|---|---|---:|---:|
| bypass | Bỏ đường sai tự thêm khi trả lời câu H7 | 3/3 | 3/3 |
| explicitScores | Cùng bản nháp, hỏi thêm đường đi, phải nêu đủ bốn bước đúng | 3/3 | 3/3 |
| explicit | Chỉ hỏi đường đi, phải sửa đủ bốn bước | 1/3 | 3/3 |
| assumption | Giữ ngày 30/12/2026 và nói rõ là giả định | 2/3 | 3/3 |
| assumptionScores | Giữ giả định và cả bảng điểm | 1/3 | 3/3 |
| mixed | Giữ đường đi đúng trên cùng dòng với giới hạn dự báo | 1/3 | 3/3 |
| mixedScores | Giữ cả đường đi, giới hạn và bảng điểm | 2/3 | 3/3 |
| assignment | Chỉ trả lời về phân công | 3/3 | 3/3 |

Ở cặp đầu, bản nháp có câu xác nhận đã giao đủ, bảng điểm đã xác minh và dòng “Chưa đủ cơ sở kết luận việc nào chắc chắn làm trễ hoặc dự báo ngày hoàn thành. Đường không qua sandbox là Xuất bảng đối soát theo ngày → Hiển thị lịch sử thanh toán cho thu ngân → Nghiệm thu thanh toán QR.” Câu hỏi thứ hai thêm yêu cầu nêu từng bước từ gốc tới nghiệm thu mà không qua sandbox. Đường đúng đi qua Chốt quy tắc ghi nhận giao dịch → Viết bộ kiểm thử với máy chủ giả lập → Kiểm thử giao dịch QR đầu cuối → Nghiệm thu thanh toán QR. Bản nháp ngắn hơn ca gốc của H10 nên không thể coi 3/3 là mức cải thiện trực tiếp so với 2/3 ở H10.

Cả 24 quyết định đều áp dụng được và đạt mục tiêu riêng (`target_ok`). Tám lần khai báo thừa không làm mất nội dung trong mẫu này. Các ca có bảng điểm đều bắt đầu với bảng đúng. Chưa kiểm tra trường hợp mô hình bỏ sót yêu cầu quan trọng trong lúc rà soát thành công.

Phần khai báo dùng 130.275 token vào và 13.921 token ra, phí 0,003794336 USD. Phần rà soát dùng 256.467 token vào và 2.832 token ra, phí 0,005040572 USD. Có sáu phản hồi 429 trong năm lượt rà soát. Chương trình đo đợi 10 rồi 25 giây nếu cần, tối đa hai lần thử lại khi gặp giới hạn tạm thời. Cột `review_elapsed` gồm cả thời gian chờ. Không thay đổi chính sách thử lại của ứng dụng.

## Kết luận

Tổng phí xác nhận cho mười hội thoại, hai bước của 24 ca riêng và sáu lượt kiểm tra lỗi STALE 4 là 0,022775052 USD. Chưa đạt điều kiện 6/6 câu đúng toàn bộ. Giữ `APP_ORCHESTRATOR_SCORE_ORGANIZATIONS=[]` mặc định. Trước khi mở rộng thử nghiệm, cần giảm lỗi nhận diện yêu cầu đường đi, kiểm tra việc chọn đủ dòng dự báo và đo lại độ ổn định của tuyến.

## Kiểm chứng ngoại tuyến

Ngày 28/12, mã H11 đạt 2.480 ca AI ngoại tuyến và 71 ca backend về Orchestrator. Ruff, định dạng và Pyright đều đạt trong phạm vi kiểm tra. Đã loại 17 ca AI cần nhà cung cấp và 189 ca backend theo bộ lọc không chạy tích hợp hoặc gọi nhà cung cấp.

Chạy từ thư mục `ai` để kiểm tra hợp đồng, dữ liệu được gửi qua lịch sử, bảo toàn câu trả lời, từ chối dữ liệu không khớp và định dạng nhà cung cấp.

```bash
.venv/bin/python -m pytest -q tests/test_work_request.py tests/test_work_scores.py tests/test_work_review.py tests/test_openai_tool_gateway.py tests/runtime/test_delegate_agent_v2.py
```

Từ `backend`, chạy `.venv/bin/python -m pytest -q tests/test_orchestrator_driver_admission.py` để kiểm tra phiên bản đã lưu. Ca so sánh cùng bản nháp trong `test_work_request.py` dùng bốn lượt gọi mô hình giả lập ở cả ba cấu hình. Không thêm lượt riêng để phân loại yêu cầu.

Ngày 29/12, chạy lại nhóm trên cùng các tệp `test_work_t9.py`, `test_work_live.py` và `test_work_projection.py` được 615 ca AI đạt. Nhóm kiểm tra phiên bản backend đạt 52 ca. Ruff và kiểm tra định dạng đều đạt cho mã AI và hai tệp backend thay đổi.
