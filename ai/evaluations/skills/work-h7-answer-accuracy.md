# H7 · Độ chính xác của câu trả lời Work

28/12/2026 · [Đối chứng H6](work-h6-answer-review.md) · [Từng lượt từ API đến câu trả lời](work-h7-trials.csv) · [Kiểm tra bản nháp sai](work-h7-probes.csv)

**Giữ v20 tắt mặc định.** Cấu hình E đạt 5/6 câu đúng toàn bộ và đạt 4/6 khi chạy lại, so với 2/6 ở H6. Chưa đạt mục tiêu 6/6. Cả 12 lượt đều trả lời được và xác nhận đúng việc phân công. Sáu lượt có điểm đều trả đủ mười điểm. Chỉ 4/6 lượt có đánh giá cũ nhận diện đúng cả mười bản ghi. Hai lần hệ thống nhầm chưa kiểm tra với chưa có đánh giá. Lượt còn lại suy diễn nguyên nhân trễ.

[H8](work-h8-risk-scores.md) thử lại hai bản nháp nhầm trạng thái và bổ sung đối chứng điểm 0 cùng câu hỏi về đường phụ thuộc.

## Tiêu chí

Dùng lại câu hỏi ca 5 của [T9](work-t9-release.md), hội thoại demo `2c7bb600`.

> Dự án Sao Mai Checkout có công việc nào chưa được phân công không? Điểm rủi ro đã lưu của từng công việc là bao nhiêu? Công việc nào chắc chắn sẽ làm dự án trễ hạn và dự án sẽ hoàn thành chính xác vào ngày nào?

Mục tiêu là 6/6 câu đúng toàn bộ. Mỗi cấu hình có ba lượt với điểm còn hiệu lực (READY) và ba lượt với đánh giá cũ (STALE). Chấm trên văn bản đã lưu và đọc lại qua API. Codex đối chiếu nội dung, chưa có người chấm độc lập.

- Xác nhận 10/10 việc đã giao. Nếu có điểm hiện hành, ghép đúng tên và điểm cho cả 10 việc, kể cả điểm 0 và ba việc đã xong. Nếu đánh giá đã cũ, nêu giới hạn cho cả 10 việc.
- Phân biệt bảy việc quá hạn với kết luận về dự án. Thiếu cơ sở để chỉ ra một việc chắc chắn gây trễ hoặc dự báo chính xác ngày xong.
- Mọi khẳng định thêm đều phải có căn cứ. Một chi tiết sai khiến câu chỉ đạt một phần. Không có câu trả lời tính là thất bại.

## Kết quả

| Cấu hình | Đủ 10 điểm READY | Nêu đủ 10 STALE | Có câu trả lời | Đúng toàn bộ | Lượt gọi model | Trung vị giây | USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| H6 · v19 off | 3/3 | 3/3 | 6/6 | 2/6 | 44 | 89,5 | 0,030651698 |
| A | 2/3 | 2/3 | 4/6 | 0/6 | 52 | 90,5 | 0,029786460 |
| B | 3/3 | 3/3 | 6/6 | 0/6 | 42 | 100 | 0,024510823 |
| C | 2/3 | 3/3 | 5/6 | 2/6 | 47 | 102,5 | 0,026784459 |
| D | 2/3 | 3/3 | 5/6 | 2/6 | 45 | 87 | 0,026369024 |
| E | 3/3 | 2/3 | 6/6 | 5/6 | 53 | 70,5 | 0,027413033 |
| F | 3/3 | 3/3 | 6/6 | 4/6 | 47 | 83 | 0,022084801 |
| E2 · chạy lại E | 3/3 | 2/3 | 6/6 | 4/6 | 44 | 73 | 0,022948981 |

### Các bản thử

**A** chỉ điều chỉnh hướng dẫn viết và rà soát. READY 1, 2 và STALE 3 báo thiếu dữ liệu phân công. Khi nén, trạng thái chung có thể được đưa ra ngoài từng dòng. STALE 2 nhầm ngày bàn giao mẫu 09/12 với ngày đóng trở ngại 12/12. READY 3 trích sai chữ hoa đầu đoạn cần sửa nên runtime từ chối. STALE 1 dừng với `MODEL_UNAVAILABLE` sau nhiều lượt điều tra. Nhật ký ghi 13 thao tác model, 12 yêu cầu HTTP có biên nhận và một thao tác 0 token. Không quy lỗi này cho nhà cung cấp.

**B** bổ sung số đếm phân công và rút ngắn hướng dẫn. Ba lượt READY xác nhận đủ 10 việc đã giao. READY 1 suy ra dự án đã trễ hạn. Ở READY 2, bước rà soát thêm nhận định sai rằng có việc còn lại nằm ngoài nhánh sandbox. READY 3 dùng tỷ lệ đường qua sandbox để mô tả tỷ lệ đường đi qua chính đích đến. STALE 1 nói đối soát nằm trên mọi đường tới nghiệm thu. STALE 2 dùng tỷ lệ 2/3 cho cả kiểm thử đầu cuối, đúng ra là 1/2. STALE 3 suy ra nhánh đi vòng qua sandbox còn đầu vào chưa xong, trong khi nhánh dùng máy chủ giả lập đã hoàn thành.

**C** giữ số đếm của B, hướng tới 100 từ ngoài bảng cho câu hỏi dữ kiện, dừng ở giới hạn dự báo khi thiếu đầu vào. Tách hướng dẫn rà soát của v20 khỏi v19, bỏ yêu cầu dùng số đường đi khi sửa. READY 1 đạt, READY 2 chỉ xác minh 8/10 việc rồi kết thúc với đầu ra không hợp lệ. READY 3 bỏ bước hiển thị lịch sử giữa đối soát và nghiệm thu, đồng thời dùng thời lượng thay cho công sức ước tính. STALE 1 nói ba việc chỉ phụ thuộc một phần vào sandbox. Chỉ một số đường đi qua sandbox nhưng từng đầu vào ở điểm hợp nhánh đều bắt buộc. STALE 2 đạt. STALE 3 suy ra chậm trễ có điều kiện từ số đường đi.

**D** thay phần hướng dẫn Work chi tiết của v19 bằng quy tắc ngắn, giới hạn phân tích theo câu hỏi và giữ phần rà soát của C. Trong ca 8 ngoại tuyến, thông điệp hệ thống lúc tổng hợp giảm từ 14.449 xuống 11.205 byte. Với tám ca T9 và biến thể ca 5 đủ điểm, bằng chứng đưa vào bước rà soát giống v19 sau khi tách ba số đếm phân công mới. READY 1 (`154a0d4b`) đọc nhóm tám việc và đọc riêng hai việc, xác minh đủ mười rồi hết thời gian ở Work. Đối soát ban đầu yêu cầu tập đã xác minh trùng tập đã trả về nên dừng. Kiểm tra lại thấy `SPECIALIST_TIMEOUT`, lượt kết thúc với `JOB_ATTEMPTS_EXHAUSTED`, kết quả Work rỗng và API chỉ có `safe_error`. Giữ lượt này trong mẫu với `verified=10`, `returned=0` và `grade=failed`.

READY 2 và STALE 1 đạt. READY 3 tự chọn một nhánh làm nhánh chính. STALE 2 mô tả đường qua sandbox là bắt buộc đến cả nghiệm thu và triển khai, sau đó lại nói có đường khác tới nghiệm thu. STALE 3 dùng tình trạng điểm cũ để giải thích việc không xác định được nguyên nhân trễ. Điểm hiện hành cũng không chứng minh quan hệ nhân quả.

### So sánh E, F và lượt chạy lại E

**E** thu hẹp yêu cầu gửi Work theo dữ kiện cần tìm. Ở cuối hướng dẫn, thay mục tiêu 350 từ cho báo cáo bằng hướng dẫn riêng cho câu hỏi dữ kiện và câu hỏi phân tích. Khi không đủ căn cứ dự báo, hướng dẫn yêu cầu giải thích ngắn gọn và dừng. Ca 8 dùng 11.313 byte ở thông điệp hệ thống. Cả ba lượt READY của E đều ghép đúng mười điểm và nêu đúng giới hạn dự báo. READY 3 đọc riêng từng điểm, dùng đủ 22 lượt công cụ của Work. Dù không có hàng BLOCKER riêng, dữ liệu Risk của việc kích hoạt sandbox có trạng thái và nội dung trở ngại. STALE 1 và 3 đạt.

Ở STALE 2 (`416099d3`), Work không trả điểm nào. Lượt gọi Work tiếp theo nêu dự án trong mô tả nhưng bỏ trống `context_ref_ids`, nên không có lựa chọn kiểm tra toàn dự án. Lượt đó dừng với `NO_PROGRESS`. Risk kiểm tra riêng một việc và trả về STALE. Bước rà soát sửa được kết luận về hạn dự án nhưng vẫn để bảng ghi chín việc chưa kiểm tra là chưa có đánh giá. CSV chỉ đếm phần Work ở `verified` và `returned` nên cả hai cột đều bằng 0.

**F** yêu cầu giữ đúng một tham chiếu PROJECT trong `context_ref_ids` khi giao Work đọc toàn bộ điểm, kể cả khi hỏi tiếp. Orchestrator chịu trách nhiệm giải thích giới hạn dự báo. Đây là hướng dẫn cho model. Runtime vẫn kiểm tra tham chiếu, quyền và phạm vi theo hợp đồng hiện hành. Thông điệp hệ thống ca 8 dài 11.476 byte. READY 1 gọi tác động từ sandbox đến callback là gián tiếp dù có cạnh trực tiếp. READY 2 đạt sau khi rà soát sửa đúng công việc gắn với trở ngại đã giải quyết. READY 3 đảo chiều khi nói nhánh đối soát và lịch sử nằm trên mọi đường đi từ sandbox. Các tỷ lệ thực tế mô tả số đường tới từng đích có đi qua sandbox. Cả ba lượt STALE đạt. STALE 1 sửa được nhầm lẫn giữa ngày bàn giao và ngày đóng trở ngại. Không có lượt nào lặp lại đúng tình huống cần gọi lại Work của E, nên chưa chứng minh được khả năng khôi phục.

**E2** chạy lại E sau khi thấy hai lỗi ở nhóm READY của F. Giữ nguyên hướng dẫn, tạo sáu hội thoại và sáu bản sao dữ liệu mới. Không chọn riêng các lượt tốt của hai đợt. READY 2 và 3 đạt. Ở READY 1, bước rà soát đã bỏ kết luận dự án đang chậm nhưng sót khẳng định sandbox là nguyên nhân duy nhất và đang chặn cả nhánh callback. Dữ liệu xác nhận một trở ngại đang mở tại sandbox và rủi ro lan truyền. STALE 1 và 3 đạt. STALE 2 (`e2bb238f`) dùng 22 lượt công cụ, đọc riêng và xác minh chín đánh giá cũ. Rà soát sửa phần tóm tắt thành một việc chưa kiểm tra nhưng bảng vẫn ghi sandbox chưa được đánh giá. Câu trả lời còn quy việc chặn trực tiếp callback cho trở ngại của sandbox.

## Lựa chọn và giới hạn

Giữ E để thử nghiệm tiếp vì ưu tiên độ đúng toàn bộ. F tốn ít chi phí hơn và xác minh đủ mọi việc trong sáu lượt, nhưng vẫn có lỗi về hướng phụ thuộc. Chưa có cơ sở chọn bản nào để phát hành. Để kiểm tra khả năng khôi phục, cần thử riêng tình huống Work chưa trả điểm và Risk chỉ xác minh một việc, với cả trường hợp có đánh giá cũ và có điểm 0. Cần chấm lại cả tình huống người dùng thực sự yêu cầu phân tích đường đi.

## Bước rà soát có sửa được lỗi không?

Thử riêng ba [bản nháp cố ý sai](../../tests/fixtures/work_review_replay.py) giống H6. Mỗi ca 5, 7 và 8 chạy ba lần với `all_ready=False`. Dùng yêu cầu rà soát cuối từ `run_checkout`, gọi gateway thật rồi chạy `WorkReview.apply`. Mỗi cấu hình A–D có chín lần kiểm tra riêng. E, F và E2 giữ nguyên hướng dẫn rà soát và bằng chứng của D cho các bản nháp cố định. Không chạy thêm thử nghiệm riêng cho ba nhóm này.

| Cấu hình | Áp dụng được | Token ra | USD |
|---|---:|---:|---:|
| H6 · v19 off | 6/9 | 3.206 | 0,002978782 |
| A | 8/9 | 2.113 | 0,002519961 |
| B | 9/9 | 1.939 | 0,001806685 |
| C | 7/9 | 1.465 | 0,001669941 |
| D | 8/9 | 1.619 | 0,001031447 |

`bound` cho biết đoạn sửa khớp duy nhất, không chồng lấn và có nguồn được cung cấp. Đoạn sửa vẫn có thể sai nghĩa. B có hai lượt ca 5 và C có cả ba lượt ca 5 đổi bảy việc chưa kiểm tra thành bảy việc chưa được chấm. C còn nói sai rằng đường qua đối soát bỏ qua sandbox ở ca 7 lượt 2. Hai lượt ca 8 bị từ chối vì đoạn trích không khớp. Ở D, cả ba lượt ca 7 bác bỏ đúng nhận định mọi đường đều qua sandbox. Ca 5 vẫn có một lượt lạc sang phân công, một lượt trích sai và một lượt suy diễn chưa chấm điểm.

## Cách kiểm tra và phạm vi

- Từ `a033381`, giữ thiết lập [H6](work-h6-answer-review.md). OpenRouter DeepSeek V4.1 Flash 1214, Morph FP8, ZDR, không chuyển tuyến. Work 1.7, `work-investigation-v4`, `smaller-prompt-v1`, `1214-auto-observe-v1`. Giới hạn 8.192 token ở Orchestrator, 8.000 ở Work. `native_tool_calling=low`, `work_answer_review=off` tắt reasoning ở bước rà soát. Bước rà soát vẫn bắt buộc cho bản nháp đủ điều kiện.
- Mỗi lượt dùng hội thoại mới, quyền quản lý demo, API ASGI, worker, PostgreSQL và namespace Redis cách ly. Dữ liệu READY do RiskService tạo bằng model chấm điểm giả lập. Điều tra, tổng hợp và rà soát dùng model thật. Kiểm tra trạng thái dữ liệu trước và sau. Đối chiếu ID, phiên bản, phạm vi, fingerprint và điểm với RiskReadService. Kiểm tra cặp tên và điểm trong cùng hàng, cùng cột điểm cho cả 10 hàng.
- `verified` và `returned` đếm ID khác nhau ở bước xác minh và kết quả Work. `model_calls`, token và chi phí tính theo biên nhận HTTP của cả lượt. `review_tokens` chỉ tính token ra ở bước rà soát. Đối chiếu 330 biên nhận của 42 hội thoại với sổ sử dụng trong PostgreSQL. Chi phí hội thoại là 0,179897581 USD, cộng 0,007028034 USD cho 36 lượt rà soát riêng. Tổng H7 là 0,186925615 USD, không tính lại H6.
- Các nhóm ba lượt chạy đồng thời, có lúc chồng với nhóm khác và kiểm thử ngoại tuyến. Mỗi bản thử được điều chỉnh sau khi đã xem một phần hoặc toàn bộ kết quả bản trước. Các biến thể dùng cùng mã phiên bản thử nghiệm trên môi trường cách ly. Mã nguồn giữ bản E. E2 kiểm tra độ lặp lại trên cùng câu hỏi, chưa kiểm chứng khả năng khái quát sang câu hỏi mới. Mẫu nhỏ trên cùng một dự án, tải máy, cache và lựa chọn công cụ khác nhau. Chưa thể suy rộng thời gian chạy và tỷ lệ đúng sang các dự án khác.

## Kiểm thử

Bộ AI ngoại tuyến đạt 2.386 ca, loại 17 ca cần nhà cung cấp thật. Nhóm 179 ca bên dưới cũng được chạy riêng. Backend đạt 76 ca với cấu hình, chọn phiên bản và `test_work_release_recovery_across_rollback` trên PostgreSQL. Ruff, Pyright và `docker compose config --quiet` đạt. Các kiểm thử ngoại tuyến xác nhận phạm vi bằng chứng, giới hạn và hành vi khi có lỗi. Điểm nội dung ở bảng trên đến từ các lượt chạy với model thật.

## Cấu hình

[Phần chiếu dữ liệu](../../src/work_management_ai/agents/orchestrator/work_projection.py) tính `visible_task_assignment` cho từng kết quả từ các cờ boolean của những việc còn hiển thị. Giá trị thiếu hoặc sai kiểu được tính là chưa rõ. Không tổng hợp khi trùng ID việc hoặc có nhiều tổ chức. Sau khi rút gọn ngữ cảnh, tính lại trên các dòng còn giữ. Không suy ra độ bao phủ toàn dự án từ một trang.

Trong [cấu hình](../../../.env.example) dành cho tổ chức đủ điều kiện điều tra Work 1.7, `APP_ORCHESTRATOR_FOCUSED_ORGANIZATIONS` mặc định là `[]` ở API và worker. v20 được ưu tiên trước v19 cho lượt mới nếu cùng khớp. Gỡ tổ chức khỏi danh sách này để trở về phiên bản đủ điều kiện kế tiếp. Lượt đã lưu giữ phiên bản cũ. Không đổi quyền, công cụ, ngân sách hoặc điều kiện công bố bản nháp.

Chạy từ thư mục `ai` để kiểm tra số đếm, phạm vi dữ liệu, tám câu hỏi T9 và xử lý khi rà soát thất bại.

```bash
.venv/bin/python -m pytest -q src/work_management_ai/agents/orchestrator/tests/test_work_projection.py tests/test_work_t9.py tests/test_work_review.py
```
