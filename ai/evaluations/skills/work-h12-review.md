# H12 · Thử riêng cách hiển thị bản nháp, chọn dòng và nén bằng chứng

29/12/2026 · [Đề xuất ban đầu](work-review-harness-comparison.md) · [Đối chứng H10 D và H11](work-h10-h11-primalabs.md) · [108 lượt rà soát](work-h12-reviews.csv) · [6 hội thoại API](work-h12-api.csv)

**C giảm khoảng 11% token vào ở bước rà soát. B xử lý được hai trong ba lần sửa trạng thái có dấu ngoặc kép, nhưng lần còn lại làm mất câu trả lời.** Tách bản nháp ra khỏi JSON ở A vẫn để xảy ra lỗi sao chép. C đạt 5/6 câu đúng qua API, dưới mục tiêu 6/6. Giữ H10 D làm đối chứng và v21 tắt mặc định.

## Thiết kế

Lấy 12 bản nháp từ [đợt đối chứng trên PrimaLabs](work-h10-h11-primalabs.csv), gồm sáu bản do H10 D viết và sáu bản do H11 viết. Với mỗi bản, giữ nguyên [câu hỏi H7](work-h7-answer-accuracy.md#tiêu-chí), bằng chứng và bảng điểm đã kiểm chứng. Dùng hợp đồng rà soát H10 D cho cả bốn nhóm trừ thay đổi nêu dưới đây. Không chuyển bảy cờ H11 vào bước này. Đây là 12 mẫu của cùng một câu hỏi, không phải 12 nhu cầu độc lập.

| Nhóm | Thay đổi riêng so với H10 D |
|---|---|
| H10 D | Giữ bản nháp trong JSON với khóa là số dòng. Chọn vùng bảng và dự báo bằng số dòng, trích nguyên văn cho các chỉnh sửa khác. |
| A | Đưa bản nháp ra sau khối JSON trong cùng thông điệp dữ liệu. Đánh số từng dòng kể cả dòng trống. Giữ nguyên dấu ngoặc kép và dùng cùng schema sửa như H10. |
| B | Giữ bản nháp trong JSON. Thay đoạn trích bằng số dòng và nội dung thay thế cả dòng. Yêu cầu trả lại mã bản nháp. |
| C | Gom các bộ tên trường trong danh sách bằng chứng, mỗi hàng ghi chỉ số bộ tên và các giá trị theo đúng thứ tự. Bỏ khoảng trắng phân cách JSON và giải thích cấu trúc hàng cho mô hình. |

[Mã thử nghiệm](ablation/work_h12.py) sử dụng [cơ chế xác minh vùng thay thế của ứng dụng](../../src/work_management_ai/agents/orchestrator/work_review.py). Ở B, mã bản nháp lấy từ nội dung và các mã lời gọi nhìn thấy trong lượt. Mã này dùng để phát hiện quyết định cũ, không cấp quyền. Ứng dụng đối chiếu nguồn, số dòng nguyên dương, vùng trống, sửa trùng, độ dài, ký tự xuống dòng và chồng lấn. Một sửa đổi hợp lệ nằm trọn trong vùng sẽ được thay bằng bảng hoặc giới hạn dự báo thì không ghi đè vùng đó. Ở C, kiểm tra khôi phục hàng và giá trị trước khi chấp nhận kết quả đo. Bằng chứng gốc vẫn được dùng để xác minh bảng.

Mô hình `deepseek/deepseek-v4.1-flash-1214` qua OpenRouter, chỉ dùng `primalabs/mxfp4`, bật ZDR và tắt chuyển tuyến. Tắt reasoning khi rà soát. Trần HTTP 8.192 token đầu ra. Thứ tự H10, A, B, C xoay theo bản nháp và lần lặp, tối đa hai lượt rà soát riêng chạy đồng thời. Khi gặp HTTP 429 từ nhóm tài nguyên dùng chung, chờ ít nhất 12 rồi 30 giây, tối đa hai lần thử lại. Giữ kết quả lỗi. Tốc độ và tỷ lệ cache phụ thuộc thứ tự và tải.

## Mẫu chính

Mỗi nhóm có 12 lần gọi mới. Lượt bị từ chối tính là thất bại. Các câu còn lại được đối chiếu với tiêu chí H7, gồm mười điểm hoặc trạng thái, phân công, giới hạn dự báo và chi tiết tự thêm. Codex chấm nội dung, chưa có người chấm độc lập.

| Chỉ tiêu | H10 D | A | B | C |
|---|---:|---:|---:|---:|
| Áp dụng được quyết định | 10 | 12 | 12 | 12 |
| Có nguyên bảng đã xác minh trong kết quả | 10 | 11 | 9 | 12 |
| Có cả hai đoạn giới hạn dự báo của ứng dụng | 10 | 11 | 9 | 12 |
| Đúng toàn bộ theo tiêu chí H7 | 10 | 10 | 11 | 12 |
| Token vào | 136.005 | 135.665 | 136.715 | 120.801 |
| Token ra | 2.321 | 2.033 | 3.106 | 1.528 |
| Token vào từ cache | 97.664 | 82.816 | 15.104 | 12.672 |
| Trung vị thời gian rà soát (giây) | 2,44 | 2,22 | 3,18 | 2,14 |
| USD có biên nhận | 0,002756872 | 0,002750968 | 0,003014692 | 0,002543476 |

- **H10 D** từ chối sửa trên `d3bc104f` và `3d0d7fd3`. Trích dẫn không khớp. Đây là quyết định mới trên các bản nháp cũ.
- **A** giữ lại nhận định rằng dự án thiếu dữ liệu về thời lượng và lịch phân bổ nguồn lực ở `71f2d897`. Trên `573eafe7`, câu dẫn đánh đồng đánh giá cũ với không có điểm nào được ghi nhận. Hai câu này chỉ đạt một phần.
- **B** chọn vùng dự báo nhưng để trống vùng điểm trong ba lượt. Ứng dụng vì thế giữ bảng gốc. Các bảng đó vẫn nêu đúng mười điểm hoặc trạng thái. Trên `ca9dadc8`, mô hình suy từ đường đi vòng qua sandbox rằng các việc phía sau không phải đều bắt buộc. Mọi đầu vào của điểm hợp nhánh vẫn bắt buộc. Hai lượt còn lại giới hạn nhận xét ở sự thiếu hụt dữ liệu để lập dự báo.
- **C** giảm 15.204 token đầu vào, tương đương 11,18% ở bước rà soát. Chi phí quan sát được giảm khoảng 7,74%. Không quy toàn bộ chênh lệch chi phí cho nén vì token đầu ra và cache cũng khác. Trên `4ead7f18`, phần cuối lặp lại giới hạn dự báo trên dữ liệu hiện có. Chấm đúng về dữ kiện nhưng còn dư lời.

## Độ ổn định và khả năng giữ nguyên nội dung

Chọn ba bản nháp đã làm đợt H10/H11 trước thất bại, trước khi xét kết quả H12. Mỗi nhóm có thêm hai lượt cho mỗi bản, gồm `4ead7f18`, `d3bc104f` và `3d0d7fd3`. Không gộp sáu lượt lặp với 12 lượt chính để tính tỷ lệ thành công.

| Ca kiểm tra | H10 D | A | B | C |
|---|---:|---:|---:|---:|
| Sáu lượt lặp, đúng toàn bộ | 5/6 | 5/6 | 6/6 | 5/6 |
| Sửa trạng thái việc có tên trong ngoặc kép | 0/3 | 0/3 | 2/3 | 0/3 |
| Giữ đường bốn bước và sửa thông tin phân công trên cùng dòng | 3/3 | 3/3 | 3/3 | 3/3 |
| Giữ ngày 30/12/2026 dưới dạng giả định | 3/3 | 3/3 | 3/3 | 3/3 |

Ở sáu lần lặp, H10 D và A đều gặp một lỗi trích dẫn trên `3d0d7fd3`, C gặp một lỗi trên `d3bc104f`. A vẫn có thể đổi dấu ngoặc kép thẳng thành ngoặc cong khi sao chép dù bản nháp đã ở dạng văn bản.

Ba ca kiểm tra riêng dùng cùng bằng chứng READY của `4ead7f18` và bảng đúng ngay từ đầu. [checkout_probes](ablation/work_h12.py) chứa câu hỏi và bản nháp. Yêu cầu giữ đủ bảng và đạt mục tiêu từng ca. Mỗi câu được gửi ba lần cho mỗi nhóm.

- **quoted** · Việc kích hoạt sandbox ngân hàng đang thực hiện. H10 D và A mỗi nhóm bị từ chối hai lần. Lần còn lại chỉ xóa từ “Việc” rồi giữ nguyên thông tin sai rằng đã hoàn thành. C bị từ chối cả ba lần. B trả đúng hai lần nhưng ở lần ba thay cả dòng bằng “Việc ”. Quyết định hợp lệ về vị trí vẫn có thể làm mất câu trả lời.
- **mixed** · Giữ đủ bốn bước từ chốt quy tắc qua bộ kiểm thử giả lập và kiểm thử đầu cuối đến nghiệm thu. Sửa câu khẳng định có ba việc chưa phân công. Cả 12 lượt đều đạt.
- **scenario** · Giữ ngày giả định và phân biệt với dự báo đã xác minh. Cả 12 lượt đều giữ nguyên câu.

Tổng phí xác nhận của 108 lần rà soát là **0,025042924 USD**. Bốn phản hồi HTTP 429 đều phục hồi. Có 108 biên nhận HTTP 200. Đã áp dụng lại từng quyết định đã lưu để đối chiếu kết quả hoặc mã lỗi. Đây là đánh giá riêng bước rà soát, không bao gồm chi phí điều tra và viết bản nháp.

Trong CSV, `primary` là vòng đầu, `repeat` là hai vòng bổ sung trên ba bản nháp từng gây lỗi, `probe` là ba ca riêng. `verified_table` và `both_limits` cho biết kết quả có nguyên văn bảng hoặc cả hai đoạn giới hạn của ứng dụng. Hai cột này không quyết định điểm nội dung. `grade=partial` là có đầu ra nhưng chưa đạt yêu cầu. `failed` là không áp dụng được quyết định. Token cache nằm trong token đầu vào. Thời gian tính từ lúc gọi gateway đến khi áp dụng xong, gồm cả lần chờ thử lại.

## Sáu hội thoại qua API với C

Chọn C để đo toàn luồng vì tiết kiệm token trên 12 mẫu và giữ nguyên cách xác minh sửa đổi. A và B chỉ được thử ở bước rà soát. Dùng [thiết lập H10 D](work-h10-h11-primalabs.md#cách-so-sánh) tại `fd165841` với cơ sở dữ liệu demo và Redis riêng cho từng hội thoại. Chỉ thay cách gửi bằng chứng của `WorkScoreReview` trong tiến trình đo. Giữ mức suy luận thấp khi điều tra và viết bản nháp. Điểm READY của dữ liệu demo được tạo bằng mô hình giả lập. Hội thoại sử dụng mô hình thật.

| Kết quả | READY | STALE | Tổng |
|---|---:|---:|---:|
| Câu đúng toàn bộ | 3/3 | 2/3 | 5/6 |
| Ô đúng người dùng nhận được | 30/30 | 20/30 | 50/60 |
| Bản nháp tới bước rà soát | 3 | 2 | 5 |

Cả năm câu trả lời đã lưu đều khớp bản đọc lại qua API. Đã đối chiếu từng tên việc, điểm hoặc trạng thái, phiên bản và dấu vân tay đánh giá, gồm cả điểm 0. Cấu hình lưu trong PostgreSQL khớp H10 D. Dữ liệu dự án, việc, quan hệ phụ thuộc, trở ngại và đánh giá không đổi sau từng lượt.

Lượt STALE 2 (`6e2c4839`) dừng trước khi có bảng điểm. Orchestrator ghi nhận `TOOL_BATCH_REQUIRES_READS`, yêu cầu dự phòng nhận HTTP 400 (`bad_request`), kết thúc với `MODEL_UNAVAILABLE`. Chưa xác định được trường nào trong yêu cầu gây HTTP 400. C chưa chạy ở lượt này. Giữ lượt đó trong mẫu sáu hội thoại.

Sáu lượt mất trung vị 86 giây, dùng 375.679 token vào và 27.997 token ra. Có 41 phản hồi HTTP 200 khớp số token trong PostgreSQL, hai HTTP 429 phục hồi và một HTTP 400. Tổng phí xác nhận **0,009932352 USD** đã bao gồm năm lần rà soát C.

### So sánh trên cùng năm bản nháp mới

Gọi lại riêng bước rà soát H10 D với đúng bản nháp, câu hỏi, bảng và bằng chứng gốc của C. Năm lời gọi này có một HTTP 429 đã phục hồi. Không chạy lại các bước điều tra hoặc viết bản nháp.

| Chỉ tiêu | H10 D | C |
|---|---:|---:|
| Đúng toàn bộ | 4/5 | 5/5 |
| Token vào | 53.989 | 48.060 |
| Token vào từ cache | 8.320 | 8.320 |
| Token ra | 600 | 600 |
| USD có biên nhận | 0,001123140 | 0,001004560 |

Hai câu giống nhau sau khi bỏ khoảng trắng đầu cuối. Trên READY 1, H10 D giữ thêm phân tích đúng về hai trong ba đường qua sandbox và giới hạn nhận xét về lịch ở dữ liệu hiện tại. Trên STALE 3, C giữ thêm câu giải thích đánh giá cũ. Trên READY 3, H10 D khẳng định cả hệ thống chỉ có hạn công việc và thiếu dữ liệu phân bổ nguồn lực. Work chỉ kiểm tra hạn công việc, nên câu này đạt một phần. C thay cả đoạn bằng giới hạn dự báo dựa trên các bản ghi đã đọc. Năm cặp chưa đủ để kết luận C cải thiện chất lượng chung.

C tiết kiệm 5.929 token vào, tức **10,98% ở bước rà soát**. Nếu giữ nguyên mọi bước khác của cả sáu hội thoại và thay số token rà soát C bằng số đo H10 D, tổng đầu vào sẽ là 381.608 token. Mức giảm ước tính toàn luồng là **1,55%**. Tổng phí xác nhận H12 là **0,036098416 USD**, gồm 108 lượt rà soát riêng, sáu hội thoại C và năm lượt đối chứng H10 D.

Trong [CSV hội thoại](work-h12-api.csv), `known_usd` và `input` tính cho toàn lượt C. Các cột `review_*` là phần rà soát trong lượt đó. Cột `h10_*` thuộc lần đối chứng riêng. Ô trống ở STALE 2 nghĩa là không có bản nháp để so sánh.

## Kiểm chứng và quyết định

[Mã kiểm thử](../../tests/test_work_h12.py) dùng dữ liệu giả lập. Từ thư mục `ai`, chạy lại nhóm liên quan bằng lệnh sau.

```sh
.venv/bin/python -m pytest -q tests/test_work_h12.py tests/test_work_review.py tests/test_work_scores.py tests/test_work_request.py
```

Cả 130 kiểm thử liên quan đều đạt, gồm 22 kiểm thử H12. Ruff và Pyright không báo lỗi ở ba tệp Python đã thay đổi cho H12. Nội dung hướng dẫn mặc định trước và sau khi tách hàm giống nhau. Áp dụng lại 12 quyết định cũ của H10 D và H11 tái hiện đủ chín câu trả lời và ba lỗi. Các bản nháp và biên nhận thô chỉ lưu cục bộ. CSV chứa số liệu để kiểm tra tổng hợp.

Giữ ba biến thể trong bộ đánh giá. Ưu tiên kiểm tra nguyên nhân HTTP 400 trước khi đo lại toàn luồng. Nếu tiếp tục thử B, cần đánh giá cả việc bảo toàn thông tin được hỏi trên dòng sửa. Một quyết định hợp lệ về số dòng và nguồn vẫn có thể xóa mất câu trả lời. C hữu ích cho tiết kiệm token nhưng vẫn gặp lỗi trích dẫn. Chưa bật v21.
