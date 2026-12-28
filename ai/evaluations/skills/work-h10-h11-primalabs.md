# H10 D và H11 trên cùng cấu hình PrimaLabs

29/12/2026 · [Kết quả từng lượt](work-h10-h11-primalabs.csv) · [H10 D](work-h10-forecast-paths.md) · [H11](work-h11-request-scope.md)

**H10 D đạt 5/6 câu đúng toàn bộ, H11 đạt 2/6.** Giữ H10 D làm đối chứng và v21 tắt mặc định. Cả hai đều dưới mục tiêu 6/6. Sáu cặp lặp lại một câu hỏi trên hai trạng thái dữ liệu chỉ cho biết kết quả của ca này.

| Kết quả trên sáu cặp | H10 D | H11 |
|---|---:|---:|
| Đúng toàn bộ với READY | 2/3 | 0/3 |
| Đúng toàn bộ với STALE | 3/3 | 2/3 |
| Đúng một phần | 0 | 2 |
| Không trả lời do lỗi đầu ra | 1 | 2 |
| Ô đúng người dùng nhận được | 50/60 | 40/60 |
| HTTP 200 / tổng yêu cầu | 45/46 | 42/43 |
| Token vào / ra | 467.937 / 32.851 | 450.832 / 34.333 |
| Trung vị thời gian toàn lượt | 101 giây | 100 giây |
| USD có biên nhận | 0,012233728 | 0,012107156 |

Work xác minh và chuyển đủ mười điểm hoặc trạng thái cho cả 12 lượt. Chín câu đến được người dùng đều khớp 10/10 ô. Ba lượt thất bại đều do bước rà soát đề xuất sửa đoạn trích không khớp bản nháp. H11 nhận diện đúng 40/42 cờ và đúng cả bộ ở 5/6 lượt. Hai câu H11 chỉ đúng một phần đều không chọn vùng thay thế dự báo.

Hai bản cùng nhận HTTP 429 ở STALE 3 và đều trả lời đúng sau khi thử lại. H10 còn gặp `missing_final_call` trong lúc Work điều tra READY 2 và 3, nhưng cả hai lượt đều tiếp tục đến bước rà soát. Tổng phí xác nhận là **0,024340884 USD** cho mẫu chính và **0,028342636 USD** nếu tính cả các lượt gián đoạn. Một yêu cầu bị ngắt trước khi ghi nhận phản hồi nên phí thực tế có thể cao hơn. Mức chênh chi phí khoảng 1% giữa hai bản đi kèm số câu trả lời thành công khác nhau.

Đã đối chiếu từng biên nhận HTTP 200 với số token trong PostgreSQL, kiểm tra cấu hình cả sáu cặp và chạy lại ngoại tuyến các quyết định rà soát. Tái hiện đủ chín câu trả lời và ba lỗi. Các nhóm kiểm thử liên quan đạt 615 ca AI và 52 ca backend.

## Cách so sánh

Dùng [câu hỏi và tiêu chí H7](work-h7-answer-accuracy.md#tiêu-chí) về dự án Sao Mai Checkout. Mỗi bản chạy ba hội thoại với điểm hiện hành (READY) và ba với đánh giá cũ (STALE). Hai bản trong một cặp bắt đầu gần như đồng thời. Mỗi hội thoại dùng tài khoản quản lý demo, cơ sở dữ liệu PostgreSQL và namespace Redis riêng. Đối chiếu dữ liệu dự án, công việc, phụ thuộc, trở ngại và đánh giá trước và sau mỗi lượt, rồi so sánh giữa hai bản.

- **Mã nguồn** · H10 D lấy từ `fd165841016cb94dc43dfd4e40e2b503e72e0fe6`. H11 dùng bảy mô-đun AI và backend đã sửa trên `main`. Kiểm tra mã băm từng mô-đun trước khi nạp vào tiến trình riêng. H10 phân loại dự báo lúc rà soát. H11 cho Orchestrator khai báo `work_request` khi giao việc.
- **Mô hình** · `deepseek/deepseek-v4.1-flash-1214` qua OpenRouter, chỉ `primalabs/mxfp4`, bật ZDR, tắt chuyển tuyến. Mức suy luận thấp khi điều tra và tổng hợp, tắt khi rà soát. Tối đa 8.192 token đầu ra, riêng Work 8.000. Với HTTP 429 do nhóm tài nguyên dùng chung, chương trình đo cho phép thử lại tối đa hai lần, chờ ít nhất 12 rồi 30 giây và dừng nếu Retry-After vượt 60 giây.
- **Ứng dụng** · Orchestrator v21, Work 1.7.0 và `work-investigation-v4`. Tắt khôi phục ngữ cảnh và xem trước câu trả lời. Đối chiếu cấu hình gửi đi với cấu hình lưu trong PostgreSQL. Hai bản dùng cùng phiên bản `delegate_agent@2` nhưng khác dấu vân tay của hợp đồng công cụ.
- **Dữ liệu** · Bản sao tổ chức demo giữ lịch sử đánh giá của dự án đến hết 28/12 theo giờ Việt Nam. RiskReadService xác nhận mười đánh giá cũ. RiskService tạo mười điểm READY với mô hình giả lập, có điểm 0. Các bước hỏi đáp gọi mô hình thật.
- **Chấm điểm** · Đọc lại qua API và so với bản lưu. `matched` đếm các cặp tên việc và điểm hoặc trạng thái đúng trong câu trả lời. `grade` xét thêm phân công, giới hạn dự báo và mọi khẳng định tự thêm. Thiếu căn cứ thì chỉ đạt một phần. Không có câu trả lời tính là thất bại, 0/10 ô. Codex chấm, chưa có người chấm độc lập.

## Phân tích các câu chưa đạt

**H11 READY 1** (`de280768`) đúng cả mười điểm và khoảng quá hạn 7–19 ngày. Mô hình bỏ sót hai yêu cầu về nguyên nhân trễ và ngày xong khi giao việc (`1100000`). Bước rà soát không chọn đoạn dự báo để thay. Câu trả lời nói trong dự án chỉ có ngày đến hạn và không có thông tin về lịch phân bổ nguồn lực. Work chỉ đọc công việc và điểm, với phạm vi `NOT_CHECKED_DUE_DATES_ONLY`. Chưa đủ căn cứ khẳng định dữ liệu đó không tồn tại trong dự án. Giữ mức đạt một phần.

**H11 READY 2** (`4ead7f18`) khai báo đúng cả bảy cờ và Work chuyển đủ mười điểm. Bước rà soát chọn dòng 22–28 để thay nhưng còn đề xuất sửa một đoạn trong vùng này. Trích dẫn dùng `&quot;` thay cho dấu ngoặc kép, nên không khớp bản nháp. [WorkReview.apply](../../src/work_management_ai/agents/orchestrator/work_review.py) yêu cầu mọi trích dẫn khớp trước khi bỏ qua phần sửa dư thừa. API chỉ trả `safe_error` với lượt kết thúc bằng `MODEL_INVALID_OUTPUT`.

Chạy lại ngoại tuyến với bản nháp, bằng chứng và quyết định đã lưu tái hiện `WORK_REVIEW_UNBOUND_EDIT`. Khi chỉ giải mã dấu ngoặc kép trong trích dẫn, đoạn khớp đúng một lần và ứng dụng áp dụng được bảng điểm. Phép thử này giữ nguyên mã ứng dụng và không thay đổi điểm của lượt API.

**H11 STALE 2** (`d3bc104f`) cũng khai báo đúng phạm vi, nhận đủ mười đánh giá cũ và chọn vùng dự báo ở dòng 20–22. Một đề xuất sửa có nguồn khớp. Đề xuất thứ hai yêu cầu xóa “Scores cũ”, cụm từ không có trong bản nháp. Lượt này cũng kết thúc bằng `MODEL_INVALID_OUTPUT`. Chạy lại ngoại tuyến tái hiện `WORK_REVIEW_UNBOUND_EDIT`. Khi bỏ riêng đề xuất thứ hai trong phép thử, ứng dụng áp dụng được bảng. Không có đủ căn cứ để tự động bỏ qua mọi đề xuất không khớp.

**H10 READY 3** (`3d0d7fd3`) chọn đúng vùng dự báo 22–26 nhưng yêu cầu xóa một câu không có trong bản nháp. Chạy lại bằng mã H10 cũng gặp `WORK_REVIEW_UNBOUND_EDIT`. Chỉ bỏ đề xuất đó trong phép thử thì ứng dụng áp dụng được bảng. Cả hai bản đều có thể gặp lỗi trích dẫn ở bước rà soát.

**H11 READY 3** (`8accba18`) khai báo đúng phạm vi nhưng để trống vùng dự báo. Bước rà soát sửa tên các việc mà vẫn giữ tỷ lệ đường đi vòng qua sandbox là 2/3 cho nghiệm thu và triển khai thử. Theo `blocker_exposure`, trong ba đường đến từng đích, hai đường đi qua sandbox và chỉ một đường tránh sandbox. Đúng cả mười điểm nhưng sai phần giải thích.

## Các cặp bị gián đoạn và cách đọc CSV

Ba cặp READY 1, STALE 1 và READY 2 kết thúc trước khi phiên Codex dừng. Giữ nguyên mọi kết quả, kể cả lỗi của H11. Cả bốn tiến trình ở STALE 2 và READY 3 đều dừng giữa chừng. Chạy lại cả hai phía của từng cặp trên bản sao mới, sau đó chạy STALE 3. Trong CSV, `pair` là thứ tự cặp được chấm, `trial` là số lượt trong mỗi trạng thái, `attempt` là số gốc của môi trường đo. Hai cặp chạy lại có `attempt=4`.

| Lượt gián đoạn, ngoài mẫu | Mã H10 / H11 | HTTP 200 | HTTP 429 | Chưa có phản hồi ghi nhận | USD có biên nhận |
|---|---|---:|---:|---:|---:|
| STALE 2 | `2cbcc279` / `32d45786` | 12 | 2 | 0 | 0,003491872 |
| READY 3 | `c73ddfc2` / `403acedb` | 4 | 2 | 1 | 0,000509880 |

`work_request` dùng [thứ tự bảy cờ H11](work-h11-request-scope.md#phạm-vi-và-sửa-bản-nháp), giá trị đúng là `1111000`. H10 không có trường này. `forecast_range` là các dòng mô hình chọn trước khi kiểm tra trích dẫn. `verified` và `returned` lần lượt đếm số việc Work kiểm chứng và chuyển về. `http` tính cả lần thử lại. `receipts` đếm HTTP 200 có biên nhận. `provider_s` cộng thời gian các yêu cầu HTTP 200. `elapsed_s` lấy từ PostgreSQL, làm tròn theo giây, gồm cả chờ và thử lại. `cached` nằm trong token đầu vào và `reasoning` nằm trong token đầu ra. `known_usd` chỉ tính biên nhận có chi phí.
