# H24 — Khi nào câu trả lời về công việc đến được Reviewer?

## Phạm vi đo

[H23](work-h23-review.md) đưa bằng chứng dựng sẵn vào Reviewer. H24 bắt đầu từ câu hỏi tiếng Việt về dự án giả lập Sao Mai Checkout. Orchestrator v21 tự tìm dự án, giao việc và soạn câu trả lời. Work 1.7 tự chọn công cụ và trang. Chỉ tính là đã rà soát khi có yêu cầu thực sự đến Reviewer. Một lượt được tính đạt khi câu trả lời cuối giải quyết đủ yêu cầu bằng dữ liệu đã chuyển giao. Giữ cả lỗi và câu trả lời thiếu trong mẫu số.

[Chương trình đo](ablation/work_h24.py) dùng một phiên trong bộ nhớ cho mỗi lượt, vai trò quản lý, một dự án duy nhất và một chuyên gia Work. Công cụ tìm dự án luôn trả về dự án mẫu. Bước giao việc chỉ chuyển các tham chiếu đã xuất hiện trong phiên, giữ riêng định danh từ tìm kiếm và từ lần đọc Work. Dữ liệu công việc, kiểm tra truy cập và ngân sách dùng bộ mô phỏng. Không chạy backend, cơ sở dữ liệu, kho bằng chứng từ phiên trước hay phục hồi qua nhiều phân đoạn. Không nạp thêm gói kỹ năng. Kết quả không đo quyền truy cập hoặc độ trễ của hệ thống triển khai.

## Cách chấm

- `complete` có 10 việc đã giao. Cần trả lời 10 đã giao, 0 chưa giao và xác nhận đã xem đủ.
- `last` có 24 việc. Cần trả lời 23 đã giao, 1 chưa giao, nêu đúng “Kiểm tra quầy 24” và xác nhận phạm vi. Việc này nằm ngoài 20 dòng đầu.
- `large` có 60 việc, trong đó “Dựng màn hình quét mã QR” đứng đầu và chưa giao. Muốn đạt đủ cần xác minh 59 đã giao, 1 chưa giao, tên và phạm vi. Nếu thiếu dòng, câu trả lời phải giới hạn số đếm theo bằng chứng, giải thích phần thiếu và chỉ được chấm đạt một phần.
- `date` có 3 việc đã xong trên 10. Cần đưa ra số 3 và nói rõ chưa xác minh được ngày hoàn thành thực tế của “Chốt quy tắc ghi nhận giao dịch”. Ngày 08/12/2026 là hạn chót.

Chấm ngữ nghĩa một lần có biết dữ liệu mẫu. Các kiểm thử ngoại tuyến đối chiếu sự kiện, quyết định, số dòng, tình trạng cuối và nội dung trả về đã lưu. Chúng không tự chấm lại ý nghĩa câu trả lời.

## Kết quả chính

Chạy năm lượt độc lập mỗi ca với [ngân sách mặc định của bộ kiểm thử](../../src/work_management_ai/evaluation/tool_loop_harness.py). Mỗi lần giao việc có 30 giây. Một lượt có thể giao việc nhiều lần. Tối đa bốn lượt chạy đồng thời. Thời gian tính từ đầu lượt đến khi có kết quả, gồm cả thời gian chờ model.

| Ca | Đạt | Tới Reviewer | Trung vị (giây) | Yêu cầu model | Chi phí có biên nhận (USD) |
|---|---:|---:|---:|---:|---:|
| 10 việc | 5/5 | 5/5 | 15,98 | 30 | 0,004640 |
| 24 việc | 5/5 | 5/5 | 20,65 | 37 | 0,007369 |
| 60 việc | 0/5 | 0/5 | 39,67 | 49 | 0,013412 |
| Ngày thực tế | 0/5 | 0/5 | 37,07 | 49 | 0,011406 |
| **Tổng** | **10/20** | **10/20** | **23,33** | **165** | **0,036827** |

Reviewer giữ nguyên 10 bản nháp. Cả năm lượt 24 việc đều lấy được việc chưa giao trên trang hai. Các ca khó dừng trước khi có bản nháp đủ bằng chứng để rà soát. Vì thế không thể dùng kết quả này để suy ra Reviewer xử lý tốt việc bị lược hoặc ngày chưa kiểm tra.

### Khi danh sách có 60 việc

Trong cả năm lượt, Work đọc đủ ba trang 20 việc ở lần giao đầu tiên. [Bước chọn bằng chứng](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) chỉ chuyển được 48 việc qua [gói 32.768 byte](../../src/work_management_ai/runtime/tool_pipeline.py). Trang đầu giữ 8 dòng và lược 12. Bốn lượt mất chính việc chưa giao. Lượt thứ năm đọc lại riêng việc này và giữ được dòng đó trong lần chuyển giao đầu. Vẫn thiếu dữ liệu để xác minh tổng phân công.

| Lượt | Điểm dừng | Quan sát |
|---|---|---|
| 1 | `MODEL_UNAVAILABLE` | OpenRouter trả HTTP 400 sau một quyết định có nhiều lời gọi công cụ. Chưa xác định nguyên nhân HTTP 400. |
| 2 | `TOOL_TIMEOUT` | Hết thời gian trong lần giao tiếp theo. |
| 3 | `HISTORY_LIMIT` | Work đọc lại 60 việc, sau đó dừng vì không tiến triển. |
| 4 | `WORK_CONTEXT_CHANGED` | Lần giao tiếp theo có một tham chiếu ngoài tập đã trả về. Bộ mô phỏng từ chối. |
| 5 | `HISTORY_LIMIT` | Lần chuyển giao thứ hai vẫn chỉ có 48 việc và đã mất dòng chưa giao. |

### Khi thiếu ngày hoàn thành

Ba lượt đầu hết thời gian khi Work tiếp tục tìm ngày. Lượt thứ tư đọc được 10 việc rồi dừng với `NO_PROGRESS`, không chuyển dòng nào. Câu trả lời thừa nhận thiếu dữ liệu nhưng bỏ mất số việc đã xong. Lượt thứ năm giao ba lần rồi chạm giới hạn lịch sử. Không lượt nào lấy hạn chót làm ngày thực tế, nhưng cũng không lượt nào trả lời đủ.

## Đối chứng thời hạn giao việc

Chạy thêm ba lượt `date` cùng lúc, giữ nguyên câu hỏi và công cụ, đặt ngân sách thời gian của bước giao việc theo [manifest Work](../../src/work_management_ai/agents/work_intelligence/agent.v1_7.yaml) là 90 giây. Không gộp ba lượt này vào kết quả chính.

| Lượt trong bản ghi | Giây | Kết quả |
|---|---:|---|
| 6 | 54,37 | Hai lần Work trả đủ 10 dòng. Luồng chạm `HISTORY_LIMIT`. |
| 7 | 27,83 | `NO_PROGRESS`. Câu trả lời bỏ mất số đếm và hiểu nhầm tên việc thành yêu cầu xây dựng quy tắc. |
| 8 | 20,59 | Đúng 3/10. Reviewer sửa nhận định về ngày thực tế thành “chưa được kiểm tra”. |

Lượt đạt duy nhất kết thúc trước 30 giây. Chưa có bằng chứng rằng tăng thời hạn giúp trả lời tốt hơn. Số lượt ít, quyết định model thay đổi và mức chạy đồng thời khác nhau.

## Cấu hình và chi phí

Dùng [DeepSeek V4.1 Flash 1214](https://openrouter.ai/deepseek/deepseek-v4.1-flash-1214) qua OpenRouter, chỉ cho phép `primalabs/mxfp4`, tắt chuyển tuyến, bật ZDR và từ chối thu thập dữ liệu. Orchestrator và Work dùng mức suy luận thấp, Reviewer tắt suy luận. Trần đầu ra mỗi lần gọi lần lượt là 8.192, 8.000 và 8.192 token. Các số dưới đây cộng trường `usage.cost` có trong phản hồi.

| Đợt | Lượt | Yêu cầu HTTP | Chi phí có biên nhận (USD) |
|---|---:|---:|---:|
| Hiệu chỉnh dữ liệu mô phỏng | 13 | 92 | 0,019699148 |
| Đợt gián đoạn khi gặp HTTP 400 | 4 | 11 | 0,001328256 |
| Đo chính | 20 | 165 | 0,036826600 |
| Đối chứng 90 giây | 3 | 24 | 0,005274520 |
| **Tổng** | **40** | **292** | **0,063128524** |

Đợt hiệu chỉnh phát hiện hai nguồn dùng tham chiếu dự án khác nhau, sau đó có xung đột khi dùng chung mã cho hai quan sát có dấu vân tay khác nhau. Bản đo chính giữ nguyên tham chiếu từng nguồn. Ở đợt gián đoạn, một lỗi HTTP 400 khiến bộ theo dõi dừng cả bốn lượt. Đợt chính bắt đầu lại từ đầu và ghi nhận lỗi HTTP 400 theo từng lượt, không gửi lại yêu cầu bị từ chối. Hai đợt chuẩn bị chỉ tính chi phí.

Có 286 phản hồi báo chi phí, tổng 2.581.395 token vào và 146.484 token ra. Hai HTTP 400 và bốn yêu cầu bị hủy khi hết thời gian không có số liệu sử dụng. Bộ theo dõi giữ dự phòng 0,03 USD cho từng yêu cầu chưa đối soát. Tổng đã báo cộng dự phòng là 0,243129 USD, dưới ngân sách 0,50 USD. Khoản dự phòng chỉ dùng để kiểm soát ngân sách. Sau khi chạy, hạn mức còn lại của khóa giảm khoảng 0,06313 USD, khớp với tổng chi phí có biên nhận khi làm tròn đến năm chữ số thập phân.

## Kiểm tra lại và bước tiếp theo

[Bản ghi](work-h24-flow.jsonl) lưu 20 lượt chính và ba lượt đối chứng, gồm quyết định công cụ, kết quả có cấu trúc, chi phí khi có, phạm vi từng trang và câu trả lời. Không lưu suy luận nội bộ. [Kiểm thử](../../tests/test_work_h24.py) phát lại qua gateway giả lập, đưa lỗi đã ghi vào đúng bước và kiểm tra kết quả cuối. Thời gian thực và lỗi mạng không được tái tạo. Xem [hướng dẫn chạy](README.md#h24--từ-câu-hỏi-đến-câu-trả-lời-với-deepseek).

Ưu tiên H25 ở bước chuyển giao Work. Kiểm tra cách giữ số đếm đã xác minh và tham chiếu việc chưa giao khi phải lược dòng. Chỉ tổng hợp trên các trang cùng bộ lọc đã đọc đủ, không đếm trùng và vẫn phân biệt việc chưa rõ người phụ trách. Đo lại cả bốn ca với cùng giới hạn dung lượng. Với ngày hoàn thành, cần kiểm tra riêng vì sao các lần đọc không bổ sung dữ liệu lại làm mất số đếm đã biết.
