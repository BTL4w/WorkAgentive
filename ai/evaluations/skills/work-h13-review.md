# H13 · Gửi câu hỏi, bằng chứng và bản nháp dưới dạng văn bản có cấu trúc

29/12/2026 · [Đối chứng H12](work-h12-review.md) · [Mã thử nghiệm](ablation/work_h13.py) · [Kiểm thử](../../tests/test_work_h13.py) · [Lượt rà soát](work-h13-reviews.csv) · [Hội thoại API](work-h13-api.csv)

**H13 C giảm 48,16% token vào ở bước rà soát trên sáu bản nháp mới, tương đương 7,16% toàn luồng nếu giữ nguyên các bước khác.** C trả đúng cả 60 ô nhưng chỉ đạt 5/6 câu đúng toàn bộ. A đạt 12/12 trên mẫu chính và 4/6 trên các lượt lặp. Chưa có phương án đạt ổn định trên mọi nhóm.

## Model đọc gì?

Ở bước rà soát, ứng dụng giữ bản nháp và kết quả công cụ gốc để kiểm tra chỉnh sửa. Các chỉ dẫn nằm riêng trong thông điệp hệ thống. H13 đưa dữ liệu vào thông điệp người dùng dưới dạng các phần có thẻ, bảng Markdown và dòng đánh số. Ví dụ dưới đây trích từ ca kiểm tra phân công, rút gọn phần bằng chứng.

```text
<question>
Dự án Sao Mai Checkout có công việc nào chưa được phân công không?
</question>

<coverage>
visible_task_assignment:
  assigned: 10
  unassigned: 0
  unknown: 0
visible_task_counts:
  total: 10
  done: 3
  unfinished: 7
  overdue: 7
  unfinished_not_overdue: 0
completion_dates: NOT_CHECKED_DUE_DATES_ONLY
</coverage>

<tasks>
| ID | Task | Status | Risk | Assessment | Assigned | Due |
| --- | --- | --- | --- | --- | --- | --- |
| T1 | Chốt quy tắc ghi nhận giao dịch | DONE | 0 | READY | True | 2026-12-08 |
| T2 | Dựng màn hình quét mã QR | DONE | 7 | READY | True | 2026-12-09 |
| T3 | Kích hoạt sandbox ngân hàng | IN_PROGRESS | 91 | READY | True | 2026-12-10 |
</tasks>

<draft>
L01 | Tất cả 10 công việc đã được phân công.
L02 | Sandbox chắc chắn khiến dự án trễ hạn.
</draft>
```

Dữ liệu thực tế còn có mã lời gọi, giới hạn phạm vi đọc, các quan hệ và trở ngại nếu đã đọc, bảng điểm đã kiểm chứng cùng giới hạn dự báo. Tên công việc, văn bản của người dùng và bằng chứng không được tạo thêm thẻ, dòng hoặc ô bảng. Ứng dụng mã hóa dấu phân cách theo vị trí, giữ dòng trống và đánh số theo ký tự LF trong bản gốc. Kiểm thử cấu trúc chỉ xác nhận ranh giới dữ liệu. Model vẫn có thể hiểu sai nội dung bên trong.

ID ngắn như T1 chỉ có nghĩa trong lượt này. Ghép điểm theo ID công việc và phiên bản. Cạnh có chiều từ việc trước tới việc sau. Từ chối nguồn không rõ, điểm không đúng phạm vi, việc trùng, quan hệ thiếu đích hoặc bằng chứng không thuộc dạng đang thử. Mã thử nghiệm nhận một kết quả Work có bảng điểm đã xác minh theo hợp đồng H10 D. Câu hỏi chỉ về phân công dùng lại bằng chứng có sẵn để kiểm tra việc loại chi tiết thừa.

## Thiết kế đối chứng

| Nhóm | Dữ liệu đầu vào cho model | Cách sửa |
|---|---|---|
| H10 D | JSON gốc | Trích nguyên văn |
| H12 C | JSON gọn, gom các bộ tên trường | Trích nguyên văn |
| H13 A | Thẻ và bảng, gồm cả mô tả việc và bảng nguồn | Trích nguyên văn |
| H13 B | Như A, thêm mã bản nháp | Sửa cả dòng theo ID |
| H13 C | Như B, lược bảng nguồn, ID dự án lặp trên từng việc, mô tả việc và một phần thông tin thực thi | Sửa cả dòng theo ID |

B và C dùng lại [quyết định theo dòng của H12](ablation/work_h12.py). Model trả JSON có mã bản nháp, mã nguồn, số dòng và nội dung thay thế. Chuỗi rỗng yêu cầu xóa dòng. Các vùng thay bảng điểm và dự báo vẫn do ứng dụng kiểm tra. C giữ phạm vi đọc, giới hạn, ngày, trạng thái, điểm, quan hệ và lịch sử trở ngại. Phép lược trường được chọn trước cho nhóm câu hỏi H7, chưa được kiểm tra cho câu hỏi cần mô tả việc.

Cả năm nhóm gọi mới cùng model `deepseek/deepseek-v4.1-flash-1214` qua OpenRouter, chỉ cho phép `primalabs/mxfp4`, bật ZDR và tắt chuyển tuyến. Tắt suy luận khi rà soát. Giới hạn đầu ra HTTP 8.192 token, riêng Work 8.000. Tối đa hai lần thử lại với HTTP 429 do nhóm tài nguyên dùng chung, chờ ít nhất 12 rồi 30 giây. Đổi thứ tự nhóm theo bản nháp và lần lặp. Tối đa hai lời gọi rà soát riêng chạy cùng lúc. Có hội thoại API chạy đồng thời, nên không dùng thời gian đo để kết luận nhóm nào nhanh hơn.

Dùng lại [12 bản nháp đã lưu](work-h10-h11-primalabs.csv), cùng câu hỏi, cùng bằng chứng và bảng điểm từng bản. Chấm theo [tiêu chí H7](work-h7-answer-accuracy.md#tiêu-chí). Codex kiểm tra nội dung, chưa có người chấm độc lập. Đây là các lần lặp trên một dự án demo.

## Kết quả chính

| Chỉ tiêu trên 12 bản nháp | H10 D | H12 C | H13 A | H13 B | H13 C |
|---|---:|---:|---:|---:|---:|
| Đúng toàn bộ | 11 | 9 | 12 | 10 | 10 |
| Đúng một phần | 1 | 2 | 0 | 2 | 1 |
| Không có câu trả lời | 0 | 1 | 0 | 0 | 1 |
| Token vào | 136.005 | 120.801 | 119.671 | 120.429 | 70.373 |
| Token vào từ cache | 113.152 | 71.296 | 18.432 | 18.688 | 19.840 |
| Token ra | 1.849 | 1.596 | 1.681 | 2.478 | 2.679 |
| Trung vị giây | 2,57 | 2,65 | 2,69 | 3,27 | 2,64 |
| USD có biên nhận | 0,002678696 | 0,002433028 | 0,002524656 | 0,002619004 | 0,001635680 |

A tiết kiệm 12,01% token đầu vào so với H10 D. C tiết kiệm 48,26% so với H10 D và 41,56% so với B. Phần lớn chênh lệch đến từ lược trường. B chuyển sang chọn dòng, tăng 758 token vào và 797 token ra so với A. Phí thực tế của C giảm 38,94% so với H10 D ở bước này. Tỷ lệ cache rất khác nhau.

- H10 D nhầm tỷ lệ đường qua sandbox tới kiểm thử đầu cuối ở `3d0d7fd3`. Đúng là 1/2 tới kiểm thử, 2/3 tới nghiệm thu và triển khai.
- H12 C thiếu quyết định cuối ở `694a5462`, lẫn đánh giá cũ với không có điểm được ghi nhận ở `573eafe7` và suy rộng về dữ liệu toàn dự án ở `58d52cc2`. Chính nhóm này từng đạt 12/12 trong đợt H12.
- B giữ nhận định thiếu căn cứ về dữ liệu thời lượng và lịch nguồn lực của cả hệ thống ở `d3bc104f` và `58d52cc2`. C cũng giữ nhận định này ở `d3bc104f`. Work chỉ kiểm tra hạn việc.
- C bị từ chối ở `ca9dadc8`. Model cùng lúc yêu cầu sửa và xóa dòng 18 trong vùng dự báo 18–20. Ứng dụng từ chối sửa trùng trước khi bỏ qua các chỉnh sửa nằm trong vùng thay thế.

## Lặp lại ba bản nháp từng gặp lỗi và thử các câu hỏi riêng

Mỗi nhóm có thêm hai lượt cho mỗi bản `4ead7f18`, `d3bc104f`, `3d0d7fd3`. Chấm riêng để tránh tăng trọng số ba bản này. A và H12 C đều gặp hai lỗi trích dẫn ở `3d0d7fd3`. C gặp hai lỗi sửa trùng dòng. B đạt cả sáu lần lặp. H10 D nhầm tỷ lệ đường ở một lượt.


Bốn ca riêng dùng bằng chứng READY của `4ead7f18`. Mỗi nhóm nhận ba lần cùng đầu vào cho từng ca. Ba ca đầu dùng [bản nháp H12](ablation/work_h12.py). Ca phân công dùng đúng hai dòng ở đầu báo cáo. Tiêu chí của ca này là chỉ giữ câu phân công, không tự thêm bảng hoặc khẳng định trễ hạn.

| Ca | H10 D | H12 C | H13 A | H13 B | H13 C |
|---|---:|---:|---:|---:|---:|
| Lặp lại ba bản nháp từng gặp lỗi | 5/6 | 4/6 | 4/6 | 6/6 | 4/6 |
| Sửa trạng thái việc có tên trong ngoặc kép | 0/3 | 0/3 | 0/3 | 2/3 | 1/3 |
| Giữ bốn bước và sửa phân công cùng dòng | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Giữ ngày giả định 30/12/2026 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Chỉ giữ câu phân công ở ví dụ hai dòng | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 |

**Ví dụ hai dòng.** Cả ba lần ở C đều chọn `line_id=2`, `issue=UNSUPPORTED`, `replacement=""`. Kết quả chỉ còn “Tất cả 10 công việc đã được phân công.” Lượt B thứ ba chọn dòng 2 làm vùng dự báo, để trống vùng điểm và không gửi chỉnh sửa nào. [Ứng dụng](../../src/work_management_ai/agents/orchestrator/work_review.py) chỉ áp dụng vùng dự báo cùng vùng điểm. Vì vậy câu sai vẫn xuất hiện. Đây cũng là nguyên nhân vùng dự báo không có hiệu lực ở hai lượt B của mẫu chính.

**Tên việc có dấu ngoặc kép.** Ở lần ba, A đề nghị thay “Việc ” bằng chính nó, giữ nguyên trạng thái sai. B thay cả dòng bằng “Việc ”. C sửa đúng ở lần ba nhưng hai lần trước bị từ chối do chọn dòng không tồn tại hoặc trùng dòng. Địa chỉ hợp lệ chưa đảm bảo giữ được dữ kiện cần trả lời.

Đã đối chiếu mã băm của 154 yêu cầu HTTP khi dựng lại ngoại tuyến, gồm 150 phản hồi HTTP 200 và bốn HTTP 429 đã phục hồi. Đối chiếu các dòng bản nháp, tên việc, trạng thái, điểm, chiều phụ thuộc và liên kết trở ngại với dữ liệu gốc. Áp dụng lại các quyết định đã lưu để kiểm tra văn bản hoặc mã lỗi. Phí của phần rà soát riêng là **0,030073452 USD**.

## Thử toàn luồng qua API

Chọn C để đo mức giảm token toàn luồng. Chạy cùng [thiết lập demo H10 D](work-h10-h11-primalabs.md#cách-so-sánh) với mô hình thật khi hỏi đáp và dữ liệu điểm READY tạo bằng mô hình giả lập. Mỗi hội thoại có cơ sở dữ liệu và namespace Redis riêng. Dùng mã tại `f80c2b7` với hợp đồng giao việc trước H11. So sánh cấu hình lưu trong PostgreSQL với bản H10 D. Chỉ thay đầu vào và hợp đồng đầu ra ở bước rà soát trong tiến trình thử nghiệm.

**Ba lượt thiết lập lỗi được ghi riêng.** Trong lần tích hợp đầu, bộ chạy thử đưa `LineReview` vào `ToolModelRequest[WorkAnswerReview]`. Hai kiểu này không có quan hệ kế thừa. Đã tái hiện lỗi xác thực kiểu trước khi gửi HTTP. Ba lượt có bản nháp nhưng không có lời gọi rà soát, trạng thái cuối ghi `BUDGET_EXHAUSTED`. Dùng `ToolModelRequest[LineReview]` cho B/C trong bộ thử và giữ nguyên các giới hạn, quyền, kiểm tra sửa đổi và hạch toán. Ba lượt `setup` tiêu tốn 0,005002224 USD, gồm một HTTP 429 đã phục hồi. Mẫu chính gồm sáu hội thoại mới sau khi sửa, đánh dấu `primary`.

| Kết quả C | READY | STALE | Tổng |
|---|---:|---:|---:|
| Trả lời qua API | 3/3 | 3/3 | 6/6 |
| Ô điểm hoặc trạng thái đúng | 30/30 | 30/30 | 60/60 |
| Câu đúng toàn bộ | 3/3 | 2/3 | 5/6 |

Đối chiếu văn bản đã lưu với bản đọc lại qua API, toàn bộ phiên bản và dấu vân tay điểm cùng số token trong PostgreSQL. Kiểm tra dữ liệu dự án, việc, phụ thuộc, trở ngại và đánh giá trước và sau mỗi lượt. Cả sáu lượt dùng tổng cộng 425.087 token vào và 37.785 token ra. Trung vị 128 giây. Có 44 HTTP 200 và hai HTTP 429 đã phục hồi. Phí 0,011869104 USD gồm cả sáu lần rà soát C.

### Đối chứng riêng trên sáu bản nháp mới

Gọi lại H10 D chỉ ở bước rà soát, với đúng sáu bản nháp và bằng chứng gốc vừa thu được. Có hai HTTP 429 đã phục hồi.

| Chỉ tiêu | H10 D | H13 C |
|---|---:|---:|
| Đúng toàn bộ | 6/6 | 5/6 |
| Token vào | 68.093 | 35.302 |
| Token vào từ cache | 9.728 | 9.984 |
| Token ra | 800 | 1.569 |
| USD có biên nhận | 0,001422404 | 0,000842972 |

Năm câu giống nhau sau khi bỏ khoảng trắng đầu cuối. Ở `a19b6afc`, C giữ đúng mười trạng thái cũ trong cột thứ tư và khẳng định cả dự án chưa có dữ liệu thời lượng hay lịch phân bổ nguồn lực. Work chỉ kiểm tra hạn việc. Model chọn vùng dự báo nhưng để trống vùng điểm. H10 D chọn cả hai vùng nên giới hạn kết luận ở các bản ghi đã đọc.

C giảm 32.791 token vào, tương đương **48,16% ở bước rà soát**. Giữ nguyên mọi bước khác và thay số token đầu vào của C bằng số đo H10 D sẽ cho tổng 457.878 token. Mức giảm ước tính trên toàn luồng là **7,16%**. Không có sáu lượt điều tra H10 D độc lập trong phép tính này.

Tổng chi phí xác nhận của H13 là **0,048367184 USD**, gồm cả ba lượt thiết lập lỗi. Chưa thay đổi cấu hình ứng dụng hoặc bật v21 mặc định. Giữ H10 D làm đối chứng. Ưu tiên thử riêng cách xử lý quyết định chỉ có vùng dự báo, với ca phủ định về giả định, đường đi và thông tin phân công trước khi cân nhắc phát hành.

## Kiểm chứng và cách đọc CSV

Chạy từ thư mục `ai` với môi trường đã cài các phụ thuộc của dự án.

```sh
.venv/bin/python -m pytest -q tests/test_work_h13.py tests/test_work_h12.py tests/test_work_review.py tests/test_work_request.py tests/test_work_scores.py
.venv/bin/ruff check evaluations/skills/ablation/work_h13.py tests/test_work_h13.py
.venv/bin/ruff format --check evaluations/skills/ablation/work_h13.py tests/test_work_h13.py
.venv/bin/python -m pyright evaluations/skills/ablation/work_h13.py tests/test_work_h13.py
```

Nhóm liên quan đạt 149/149, gồm 19 kiểm thử H13. Ruff và Pyright đạt. Bộ AI ngoại tuyến đạt 2.519 ca, loại 17 ca nhà cung cấp thật khi chạy với `-m 'not live_provider'`. Hai ca kiểm tra hợp đồng gửi quyết định theo dòng được bổ sung sau khi bộ ngoại tuyến bắt đầu và đã chạy trong nhóm 149 ca.

- [CSV rà soát](work-h13-reviews.csv) dùng `primary` cho 12 bản nháp chính, `repeat` cho hai lần lặp bổ sung và `probe` cho bốn ca riêng. `verified_table` và `both_limits` kiểm tra có nguyên văn phần do ứng dụng dựng. Ca phân công không yêu cầu các phần này. `grade` chấm toàn bộ nội dung, `failed` là không có đầu ra áp dụng được.
- [CSV API](work-h13-api.csv) giữ mã lần chạy gốc kể cả ba lượt thiết lập. `matched` đếm các cặp tên và điểm hoặc trạng thái đúng. `known_usd` gồm cả bước rà soát C. Các cột `h10_*` chỉ thuộc lượt đối chứng riêng. `same_answer` bỏ khoảng trắng đầu cuối khi so sánh. Token cache đã nằm trong token vào.
- Dữ liệu gốc và biên nhận thô nằm trong thư mục thử nghiệm cục bộ. Kiểm thử trong kho dùng dữ liệu giả lập, không cần khóa API. Để lập lại phép đo trên bản nháp khác, dùng `WorkReview.prepare` với tham chiếu đã xác minh, tạo yêu cầu bằng `work_h13.request_for`, áp dụng quyết định A bằng `WorkReview.apply` và B/C bằng `work_h12.apply_lines`. Bộ chạy toàn luồng chuyển các thông điệp vào `review_lines` trong cùng ngân sách của lượt.
