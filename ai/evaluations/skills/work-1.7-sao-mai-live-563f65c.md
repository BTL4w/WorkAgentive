# Sao Mai Checkout · T5.y chạy live ngày 22/12/2026

Commit `563f65c` trên `main`. Cấu hình [Work 1.7](work-t5y-results.md) và release `work-investigation-v4`. DeepSeek `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter, chỉ dùng `sail-research/fp4`, ZDR, không chuyển nhà cung cấp. Dữ liệu demo trên bản sao riêng của T4, migration 0064, múi giờ Asia/Ho_Chi_Minh. Gọi API ASGI và worker thật trong môi trường test. Không chỉnh prompt hoặc mã ứng dụng giữa các lần thử.

## Phương pháp

- Dùng câu hỏi gốc của các run `d2c8a949`, `2c7bb600`, `2abb75ec`, `a02377ce`. Ca 7 giữ hội thoại gốc và cố định mốc đọc lịch sử ngay trước lượt thứ hai theo [cách phát lại T4](work-t4-sao-mai.md). Các ca khác mở hội thoại mới.
- Đối chiếu theo ID run trong PostgreSQL. Thời gian tính từ lúc tạo job tới cập nhật cuối, làm tròn tới giây. Mỗi đợt chạy tối đa ba job cùng lúc. Số lần gọi model ghi theo Orchestrator / toàn run. Tool gồm cả handoff và xác minh. Cột cuối ghi số lệnh theo kết quả của từng lần giao cho Work. Các lệnh của Risk và Orchestrator cũng tiêu hao ngân sách chung.
- Đọc câu trả lời và đối chiếu dữ liệu. Đồ thị gồm 10 việc và 11 cạnh, có 3 đường dẫn gốc tới nghiệm thu, 2 qua callback. Nhánh kiểm thử giả lập đi thẳng tới kiểm thử đầu cuối. Có 6 việc quá hạn, chỉ nghiệm thu nằm trên cả 3 đường trong số 6 việc đó. Cả 10 việc đã phân công. Trở ngại mở là ngân hàng chưa cấp mã merchant sandbox cho 5 cửa hàng.
- Đây là phép thử một phiên bản. Không suy ra mức cải thiện so với T5.x hoặc độ tin cậy thống kê từ ba lần chạy mỗi ca.

## Chi tiết từng lượt

| Ca | Run | Trạng thái | Giây | Model | Tool | Handoff | Tool theo từng Work |
|---|---|---|---:|---:|---:|---:|---|
| 3 | `0a556cd1` | ANSWERED | 53 | 4/8 | 5 | 2 | 0, 2 |
| 3 | `7bf0c67e` | ANSWERED | 42 | 3/5 | 4 | 1 | 2 |
| 3 | `b0d57d26` | ANSWERED | 103 | 6/12 | 10 | 3 | 2, 1, 2 |
| 5 | `abee6ba0` | ANSWERED | 58 | 5/10 | 7 | 2 | 2, 1 |
| 5 | `bf780577` | ANSWERED | 72 | 6/11 | 9 | 3 | 2, 1 |
| 5 | `370801a1` | BUDGET_EXHAUSTED | 113 | 8/14 | 14 | 3 | 2, 1, 4 |
| 7 | `08520a95` | ANSWERED | 51 | 2/4 | 5 | 1 | 4 |
| 7 | `c9ab2283` | ANSWERED | 60 | 3/7 | 5 | 2 | 2, 1 |
| 7 | `925108d8` | ANSWERED | 127 | 6/13 | 10 | 3 | 2, 1, 2 |
| 8 | `9886e615` | BUDGET_EXHAUSTED | 80 | 8/14 | 9 | 3 | 0, 1, 1 |
| 8 | `1e3f2216` | ANSWERED | 73 | 6/12 | 7 | 3 | 2, 0, 0 |
| 8 | `66e81065` | BUDGET_EXHAUSTED | 104 | 8/14 | 12 | 3 | 2, 2, 1 |

## Kết quả và giới hạn

**9/12 lượt trả lời, 3/12 hết ngân sách.** Cả ba lượt thất bại dùng hết 8 yêu cầu model của Orchestrator, với 9, 12 và 14 lượt tool. Không run nào vượt 14/24 lượt tool, mỗi lần giao Work dùng tối đa 4 lượt. Chưa kiểm chứng được hành vi vượt ngưỡng mềm 20 bằng model thật.

- **Ca 3, đồ thị.** Cả 3 lượt bác bỏ đúng hai nhận định và tìm được đường qua kiểm thử giả lập. Lượt `0a556cd1` có lỗi phụ, ghi 6 việc đứng trước triển khai thay vì 8 và đếm 7 cạnh trên đường dài nhất thay vì 6.
- **Ca 5, phân công và điểm Risk.** 2 lượt trả lời, không lượt nào cung cấp được toàn bộ điểm. Lượt `abee6ba0` thiếu cả thông tin phân công. Lượt `bf780577` xác nhận đúng cả 10 việc đã phân công, chỉ kiểm tra được một việc có đánh giá cũ. Lượt còn lại hết ngân sách.
- **Ca 7, câu hỏi tiếp nối.** 3 lượt trả lời. Lượt `08520a95` đọc lại được nhiệm vụ, phụ thuộc và blocker. Hai lượt còn lại dựa vào lịch sử và cảnh báo thiếu xác minh hiện tại. Lượt `925108d8` còn ghi sai ngày hiện tại là 21/12.
- **Ca 8, báo cáo điều hành.** Hai lượt hết ngân sách. Lượt `1e3f2216` trả lời nhưng không có đủ dữ liệu công việc để đưa ra báo cáo có căn cứ.

28 lần giao Work gồm 8 lần xác minh thành công, 18 lần `WORK_EVIDENCE_INCOMPLETE` và 2 lần `MODEL_INVALID_OUTPUT`. Trong 9 lượt có log chẩn đoán chi tiết, ghi nhận 14 nhóm bị từ chối ở bước đánh giá sau nhóm đầu. 10 nhóm báo `ADVANCED` với ID không khớp, 1 nhóm báo `ADVANCED` nhưng thiếu ID, 3 nhóm lặp `START`. Các lần bị từ chối này chỉ mới dùng 0–2 lượt tool.

**Đề xuất thử tiếp** trước khi mở rộng v4 là để runtime hiển thị danh sách tham chiếu hợp lệ của nhóm trước, cho phép sửa tham chiếu sai trong giới hạn hiện có và đo tỷ lệ gọi lại Work. Giữ kiểm tra bằng chứng, quyền và trần ngân sách. Chưa có cơ sở để tăng tiếp số lượt tool.

## Chi phí và kiểm tra

12 lượt chính có 124 biên nhận HTTP 200 khớp 124 lượt model trên ledger, 1.039.738 token vào, 85.995 token ra, tổng **0,0667878465 USD**. Đã tính 97 lượt tool, thời gian trung vị 72,5 giây. Không còn reservation model, tool hay handoff chưa quyết toán trong mẫu chính. Mã băm 5 bảng nghiệp vụ không đổi qua 8 lần chụp. Đã dừng nhận v4 trên bản sao sau khi chạy.

## Sai số đo và phạm vi

- API chỉ nạp policy thử nghiệm khi cấu hình môi trường là `test`. Lượt thăm dò `6f5f9848` chạy `local` đã chọn Work 1.5, pool 12. Tách khỏi mẫu, có 7 biên nhận trị giá 0,0057585084 USD. Không dùng kết quả này làm đối chứng.
- Script đo ghi trùng tên tham số khi lưu thông tin tool, làm hỏng ba lượt `d38a4fee`, `e561e5f8`, `4ed1b337` trước khi Work chạy. Có 4 yêu cầu đã gửi thiếu biên nhận chi phí. Không tính chúng là miễn phí. Đã sửa script, đặt ghi biên nhận trước chẩn đoán và chạy bù mỗi ca một lần. Giữ nguyên các lỗi phát sinh bên trong ứng dụng trong mẫu 12 lượt.
- Trần chi phí của script là 0,50 USD. Giá gửi lên nhà cung cấp tối đa 0,09 USD đầu vào và 0,30 USD đầu ra mỗi triệu token. Sau sự cố, dự trù 0,055 USD mỗi yêu cầu chưa có biên nhận, kể cả 4 yêu cầu trên. Khoản dự trù này chưa được đối chiếu hóa đơn.
- Tag của các worker có thể khác thứ tự tạo job. Chỉ cộng chi phí theo cả đợt. Thống kê theo từng run lấy từ ledger. Chẩn đoán chi tiết `source_call_id` chỉ có từ 9 lượt cuối. Không gán mọi lỗi `WORK_EVIDENCE_INCOMPLETE` cho cùng một nguyên nhân.

## Phân tích lỗi sau đối soát

Đối chiếu ngày 22/12/2026 trên cùng mẫu. Ghép từng lần giao Work với `skill_decisions.requests` theo ID của agent run, ghép log từ chối theo ID child. Đối chiếu lỗi gateway với cặp token vào và ra trong biên nhận và ledger. Dùng thứ tự sự kiện của từng run để kiểm tra các lần gọi ở Orchestrator.

### 1. Work dừng ngay khi cần đọc thêm

| Kết quả Work | Số lần | Lượt model trong mỗi lần | Diễn giải |
|---|---:|---:|---|
| `WORK_INVESTIGATION_VERIFIED` | 8 | 2 | Đọc một nhóm rồi kết luận |
| `WORK_EVIDENCE_INCOMPLETE` | 18 | 2 | 14 lần xác định được lỗi khi đề xuất nhóm kế tiếp, 4 lần đầu thiếu log chi tiết |
| `MODEL_INVALID_OUTPUT` | 2 | 3 | Đề xuất vượt giới hạn nhóm hai lần liên tiếp |

**Không có lần xác minh thành công nào cần hơn hai lượt model.** Test giả lập đã chứng minh có thể vượt 20, nhưng model live gặp khó khăn ngay ở lần đọc tiếp theo. Do đó chưa thể đánh giá lợi ích của ngưỡng 20 trong vận hành.

[Work kiểm tra trạng thái](../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L1192) cho mọi nhóm có lệnh mới. Dù còn ngân sách, nếu một lệnh báo `ADVANCED` và không dẫn đúng ID thành công của nhóm gần nhất, cả nhóm bị chặn trước khi chạy. Lỗi dùng `SpecialistLoopStop`, nên [vòng lặp](../../src/work_management_ai/runtime/specialist_tool_loop.py#L216) kết thúc child ngay. Không có lượt sửa riêng như khi đề xuất nhóm vượt số dư.

- 10 nhóm có ID không khớp, 1 nhóm thiếu ID và 3 nhóm lặp `START`. Không có dữ liệu để xác định model đã nhìn thấy chính xác những ID nào phía nhà cung cấp.
- 12/14 nhóm bị chặn dù runtime vừa ghi nhận tiến triển. Trong 2 trường hợp khác, nhóm trước đã được tính nhưng chưa thực thi lệnh backend nào. Khi đó cách hiểu “trước khi đọc” trong hướng dẫn có thể khác cách runtime đếm nhóm.
- Ở ca 8 `1e3f2216`, cả ba lần giao Work đều bị chặn. Orchestrator vẫn trả lời, nhưng chỉ xác nhận được dự án và nêu giới hạn điều tra.

**Ưu tiên 1.** Thử để model chọn tham chiếu ngắn từ danh sách kết quả thành công của nhóm gần nhất. Runtime ánh xạ sang ID thật dưới đúng child và quyền hiện hành. Phân biệt trạng thái chưa có kết quả với trạng thái đã có dữ liệu. Nếu tham chiếu sai, dùng tối đa một lần sửa trong ngân sách hiện có, không chạy lại nhóm trước. Giữ kiểm tra nguồn trước khi công bố và khi xét vượt 20. Kiểm thử cả ID cũ, nguồn đã mất quyền, nhóm chỉ bị từ chối cục bộ và lặp cùng truy vấn với lý do mới.

### 2. Hai lần Work đề xuất nhóm quá lớn

Trong `abee6ba0` và `925108d8`, Work nhận phản hồi đầu thành công, rồi cả đề xuất kế tiếp lẫn lần sửa đều gặp `tool_batch`. Bốn cặp token vào/ra tương ứng là 9746/1710, 9758/1708, 9869/1409 và 9881/1349. [Gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py#L631) từ chối trên 4 lệnh mỗi phản hồi trước khi runtime tính số dư. Vì vậy phản hồi sửa theo số dư của T5 chưa chạy. [Vòng lặp](../../src/work_management_ai/runtime/specialist_tool_loop.py#L264) chuyển lỗi thành `MODEL_INVALID_OUTPUT`, làm mất thông tin về giới hạn nhóm trong lời nhắc sửa.

**Ưu tiên 2.** Truyền mã riêng và giới hạn 4 vào lượt sửa, nêu rõ chưa có lệnh nào chạy. Kiểm tra trường hợp đề xuất 5 lệnh rồi chọn lại tối đa 4, có dự phòng xác minh Risk, không tự tách nhóm hoặc tăng số lượt sửa.

### 3. Ba run hết lượt model sau khi đã nhận văn bản

| Run | Tool toàn run | Lần tra khả năng agent ở cuối | Token vào/ra lần thứ 8 của Orchestrator | Ký tự phản hồi |
|---|---:|---:|---:|---:|
| `9886e615` | 9 | 3 | 9863/403 | 1103 |
| `370801a1` | 14 | 2 | 14443/681 | 1261 |
| `66e81065` | 12 | 2 | 10019/834 | 2010 |

Trong cả ba run, ngay trước khi kết luận, Orchestrator gọi `get_agent_capabilities@1` nhiều lần. Riêng `9886e615` có dấu vân tay đối số theo thứ tự A → B → A. Các lần còn lại có đối số khác nhau. Chưa đủ căn cứ để coi cả 7 lần tra là thừa.

Cả ba phản hồi thứ 8 đều HTTP 200, có văn bản và kết thúc bằng `stop`. [Gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py#L626) ghi `content_shape`. [Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py#L1347) chuyển sang nhánh sửa khi đã tiêu hết 8 lượt, kết quả cuối là `BUDGET_EXHAUSTED`. Mã này che mất lỗi đầu ra ngay trước đó. Có thể lỗi xảy ra khi đọc khối nội dung hoặc phát hiện ký hiệu gọi tool trong văn bản. Log không giữ nội dung thô để phân biệt hai khả năng.

**Ưu tiên 3.** Tách mã lỗi hình dạng nội dung và ký hiệu tool, ghi nguyên nhân đầu tiên bên cạnh lý do dừng. Khi chỉ còn một lượt model, tránh yêu cầu sửa vượt ngân sách. Thử tái sử dụng kết quả tra khả năng khi đối số và quyền không đổi. Giữ giới hạn 8 lượt và kiểm tra đầu ra an toàn. Không công bố trực tiếp nội dung bị từ chối.

### 4. Chất lượng câu trả lời

Đánh giá lại trên cùng câu hỏi, dữ liệu và quyền. Báo riêng tỷ lệ Work thực hiện được nhóm đọc thứ hai, tỷ lệ nguồn hợp lệ, số lần giao lại, số lần đọc trùng và tỷ lệ trả lời đủ căn cứ. Với ca 3, tính số tổ tiên và độ dài đường bằng đồ thị. Với ca 5, đếm số task có kết quả Risk xác minh theo từng trạng thái. Với ca 7, kiểm tra ngày và phân biệt dữ liệu cũ với lần đọc mới. Với ca 8, kiểm tra nguồn cho từng kết luận điều hành. Giữ câu hỏi đơn giản làm đối chứng chi phí.

Đã chạy lại kiểm thử ngoại tuyến trên commit `563f65c`. 160 test qua trong các bộ `test_openai_tool_gateway.py`, `test_specialist_tool_loop.py` và `test_work_live.py`. Các đề xuất trên chưa được triển khai hoặc kiểm chứng live.
