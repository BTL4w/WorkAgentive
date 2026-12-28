# H8 · Phân biệt trạng thái điểm rủi ro theo công việc

28/12/2026 · [Đối chứng H7](work-h7-answer-accuracy.md) · [Rà soát bản nháp](work-h8-probes.csv) · [Kết quả từ API](work-h8-trials.csv)

**Giữ v21 tắt mặc định.** Bản E trong mã nguồn trả được 6/6 câu, nhưng chỉ 3/6 câu có đủ mười điểm hoặc trạng thái đánh giá đúng, giảm so với 4/6 câu đúng toàn bộ ở bản B. Trong 60 ô, E trả đúng 55 giá trị đã xác minh và ghi rõ năm ô chưa kiểm tra. Hai lượt chạm trần công cụ vẫn giữ được lần lượt chín và tám đánh giá cũ. Chưa đạt mục tiêu 6/6.

[H9](work-h9-project-scores.md) kiểm tra cách dành ngân sách cho điểm ngay khi lấy danh sách công việc và xử lý khi các lượt đọc sau không còn tiến triển.

## Vì sao cần thay đổi

Ở H7, một câu trả lời ghi chín việc chưa được kiểm tra là chưa có đánh giá. Lần khác, phần tóm tắt đã được sửa nhưng bảng vẫn sai. Việc sửa từng câu yêu cầu trích dẫn duy nhất và chỉ cho phép tám đoạn. Chín ô sai giống nhau không thể sửa độc lập theo cách đó.

Trong v21, [mô hình rà soát](../../src/work_management_ai/agents/orchestrator/work_review.py) xác định người dùng có yêu cầu điểm của từng việc hay không. Nếu có một phần riêng dành cho điểm, mô hình chọn dòng đầu và cuối, tính từ 1. Ứng dụng thay phần này bằng [bảng tạo từ bằng chứng](../../src/work_management_ai/agents/orchestrator/work_scores.py). Khi bảng gốc chứa thông tin khác mà người dùng cũng yêu cầu, mô hình được hướng dẫn giữ bảng và sửa theo từng đoạn. Phần ngoài bảng vẫn phụ thuộc chất lượng rà soát của mô hình.

Chỉ xét những dòng hiện trong lần tổng hợp. Cần một kết quả Work, một tổ chức, một dự án và ít nhất hai công việc phân biệt được. Ghép theo ID, phiên bản và tham chiếu. Tên chỉ dùng để hiển thị. Kiểm tra thêm fingerprint cho dữ liệu rủi ro. Kết quả Risk riêng chỉ bổ sung cho công việc gốc có tham chiếu khớp ngay trong kết quả đó. Nếu không ghép được an toàn hoặc có mâu thuẫn, dùng cơ chế rà soát của v20. Không bổ sung dòng bị lược bỏ từ nhật ký hay từ lượt trước.

| Dữ liệu được phép xem | Nội dung ô |
|---|---|
| Không thấy kết quả kiểm tra tương ứng | Chưa kiểm tra |
| Phạm vi OWN_WORK | Không có quyền xem điểm |
| READY của quản lý với điểm hợp lệ | Giữ giá trị, kể cả 0 |
| STALE | Đánh giá đã cũ |
| PENDING | Đang chờ đánh giá |
| UNAVAILABLE của quản lý, xác minh toàn bộ và ID đánh giá là null | Chưa có đánh giá được lưu |
| Các trường hợp khác | Không có điểm khả dụng |

[RiskReadContext](../../../backend/app/modules/risk/domain/read_context.py) ẩn đánh giá ở phạm vi OWN_WORK. Lượt đọc nhóm cũng thiếu ID đánh giá. [Work 1.7](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) chỉ thêm cờ `no_stored_assessment=true` sau khi đọc lại đầy đủ theo quyền quản lý, đối chiếu phiên bản, fingerprint, trạng thái, quyền xem và điểm. Cờ này có thể xuất hiện ở các phiên bản Orchestrator cũ dùng chung Work 1.7. Không thêm lần đọc hoặc đưa ID đánh giá vào dòng Work.

## Rà soát cùng bản nháp

Mỗi cấu hình thử ba lần trên từng ca. Gọi riêng gateway với `work_answer_review=off`, sau đó áp dụng quyết định qua `WorkReview.apply`. Cột `bound` cho biết quyết định áp dụng được. Cột `target_ok` chấm đúng các ô điểm hoặc kết luận về đường phụ thuộc. Những nhận xét khác ngoài mục tiêu của ca được chấm riêng ở bài kiểm tra qua API.

| Bản nháp và yêu cầu | v20 | v21 A | v21 B |
|---|---:|---:|---:|
| `one` · Work chưa đọc điểm, Risk xác nhận sandbox có đánh giá cũ, chín việc chưa kiểm tra | 0/3 | 2/3 | 3/3 |
| `zero` · Giữ bản nháp trên và thay kết quả Risk bằng điểm 0 giả lập | 0/3 | 1/3 | 3/3 |
| `nine` · Chín đánh giá cũ, riêng sandbox chưa kiểm tra | 1/3 | 1/3 | 3/3 |
| `all` · Mười điểm đúng, có điểm 0 | 3/3 | 3/3 | 3/3 |
| `paths` · Bác bỏ nhận định mọi đường đến nghiệm thu đều qua sandbox, không thêm bảng | 3/3 | 3/3 | 3/3 |
| **Đạt mục tiêu** | **7/15** | **10/15** | **15/15** |
| Quyết định áp dụng được | 13/15 | 10/15 | 15/15 |
| Token ra | 4.341 | 3.362 | 3.940 |
| USD | 0,003404906 | 0,005411007 | 0,003597102 |

Hai bản nháp lỗi lấy từ H7 `416099d3` và `e2bb238f`. Ca đủ điểm dùng H7 E READY 1. Dùng lại các quan sát đã gửi cho mô hình và dựng lại tham chiếu từ những dòng này để thử riêng bước rà soát. Ca đường phụ thuộc dùng dữ liệu ca 7 của [bộ T9](../../tests/fixtures/checkout_t9.py) và câu hỏi trực tiếp về đường tới nghiệm thu. Các bản nháp giữ nguyên giữa các cấu hình. Phép thử này không kiểm tra lại quyền truy cập hay quyết định chọn công cụ.

Ở A, năm quyết định sửa cả câu bên trong phần được chọn thay thế. Cả năm bị từ chối do chồng lấn. Một quyết định còn chọn cả đoạn về phân công. B giới hạn vùng thay bảng ở tối đa một đoạn dẫn và bảng liền sau, bỏ qua đề nghị sửa đã xác định duy nhất nằm trọn trong vùng bị thay. Đoạn trích sai, vượt biên hoặc chồng lên vùng khác vẫn bị từ chối. B cũng hướng dẫn mô hình giữ thông tin khác mà người dùng yêu cầu và coi tên công việc là dữ liệu không tin cậy. Chạy lại 15 lần với B sau khi xem kết quả của A. B là đối chứng cho lần chạy tiếp theo.

## Kiểm tra qua API

Dùng lại câu hỏi, tiêu chí chấm và môi trường thử nghiệm của [H7](work-h7-answer-accuracy.md). Mỗi lượt dùng hội thoại mới, tài khoản quản lý demo, bản sao PostgreSQL và namespace Redis riêng. Điểm READY do RiskService ghi bằng mô hình giả lập. Điều tra, tổng hợp và rà soát dùng DeepSeek V4.1 Flash 1214 qua OpenRouter, Morph FP8, ZDR, không chuyển tuyến. Kiểm tra dữ liệu dự án trước và sau, đối chiếu các lần đọc và xác minh với RiskReadService, rồi đọc lại câu trả lời qua API. Codex chấm nội dung, chưa có người chấm độc lập.

| Cấu hình | Có câu trả lời | Đủ mười dòng điểm đúng | Đúng toàn bộ | Chi phí đã xác nhận qua API (USD) |
|---|---:|---:|---:|---:|
| H7 v20 E và E2 | 12/12 | 10/12 | 9/12 | Xem [H7](work-h7-answer-accuracy.md) |
| v21 A | 6/6 | 6/6 | 4/6 | 0,023985910 |
| v21 B | 6/6 | 5/6 | 4/6 | 0,026464261 |

Các điểm chưa đạt khi chấm toàn bộ câu trả lời gồm những trường hợp sau.

- A STALE 1 (`ba279301`) đề nghị chạy đánh giá mới cho một công việc. Trong lượt này Risk chỉ được phép đọc. Không có thao tác chấm điểm nào được thực hiện.
- A STALE 3 (`15a22223`) sửa được nhận định mọi đường đều qua sandbox, nhưng vẫn kết luận dự án chắc chắn tiếp tục trễ dù chỉ có hạn của công việc.
- B STALE 1 (`1cb6fed6`) ghi 2/3 đường tới nghiệm thu và triển khai đi vòng qua sandbox. Thực tế 2/3 đường đi qua sandbox và 1/3 bỏ qua. Rà soát chỉ sửa một lỗi diễn đạt.
- B STALE 3 (`f6522df1`) đọc riêng chín việc, sau đó Work dừng với `SPECIALIST_TIMEOUT` trước bước xác minh. Lần gọi Work tiếp theo dừng với `BUDGET_EXHAUSTED`. Không có kết quả Work đã xác minh, nên không tạo bảng hay rà soát. Câu trả lời nêu rõ giới hạn dữ liệu, còn thiếu kết quả phân công và điểm.

Trong CSV, `verified` và `returned` đếm công việc được xác minh và trả về từ Work. `matched` đếm tên và giá trị đúng ở cùng hàng trong câu trả lời đã lưu. `section` ghi nhận mô hình đã chọn thay phần điểm hay chưa. `grade` chấm toàn bộ câu trả lời, gồm cả các khẳng định bổ sung. Cả 12 lượt đều có nội dung qua API trùng với bản lưu trong PostgreSQL.

Có 93 yêu cầu HTTP cho 12 hội thoại. Đối chiếu từng cặp token vào và ra của 92 biên nhận với sổ sử dụng trong PostgreSQL. Một yêu cầu `InvestigationFinal` ở B STALE 3 bị hủy sau 1,19 giây, sổ ghi 0 token và thiếu biên nhận từ nhà cung cấp. Chưa xác định được chi phí yêu cầu đó. Cộng thêm 0,012413015 USD của 45 lượt rà soát riêng, tổng chi phí đã xác nhận của đợt A và B cùng đối chứng v20 là **0,062863186 USD**.

Mẫu nhỏ, cùng một dự án, cùng câu hỏi và có những lúc chạy đồng thời với kiểm thử ngoại tuyến. A và B là hai lần thử riêng trên dữ liệu cách ly. Chưa thể kết luận v21 cải thiện độ đúng toàn bộ so với H7. Ưu tiên kiểm tra tiếp khả năng khôi phục khi Work gần hết ngân sách và hướng đếm đường phụ thuộc. Giữ kiểm tra riêng cho trường hợp chưa có đánh giá thực sự và tài khoản bị giới hạn quyền. Hai trường hợp này mới được kiểm thử ngoại tuyến.

## Chạy tiếp sau commit `476b7c2`

C, D và E giữ cấu hình v21, câu hỏi, mô hình và ngân sách từng lượt của đợt trước. Mỗi lượt dùng một hội thoại, một cơ sở dữ liệu sao chép và một namespace Redis riêng. Các đợt chạy có thời gian trùng nhau và trùng với kiểm thử ngoại tuyến. Không dùng độ trễ để kết luận bản nào nhanh hơn.

### Những thay đổi từ bản B

- Work 1.7 từng gợi ý danh sách ID cho các lượt đọc lẻ ngay khi đã có đủ danh sách dự án. Với phạm vi này, Work chuyển sang báo số việc chưa kiểm tra và số việc còn đọc được theo nhóm. Mô hình vẫn phải chọn `check_all_task_risks` để yêu cầu đọc cả dự án. Các phạm vi nhỏ hơn vẫn dùng được lượt đọc riêng.
- Khi không còn lượt đọc ngoài số đã dành để xác minh, Work có thể trả bằng chứng một phần mà không gọi mô hình thêm. Điều này yêu cầu đã đọc đủ danh sách việc, quan hệ và trở ngại toàn dự án, đã đọc một phần điểm và không trong bước sửa lỗi. Work kiểm tra lại quyền cùng từng phiên bản và fingerprint trước khi trả `WORK_VERIFIED_EVIDENCE_ONLY` với `WORK_RISK_INCOMPLETE`. Hết thời gian thật sự vẫn dừng. Không đọc thêm sau hạn và không suy ra điểm cho việc chưa kiểm tra.
- Trong v21, `blocker_exposure` bổ sung số đường đi vòng qua từng đầu vào, tính bằng tổng số đường đến đúng đích trừ số đi qua đầu vào đó. So sánh với phép liệt kê độc lập trên 63 đồ thị nhỏ. Cột này vẫn chịu giới hạn 1.024 byte của bảng. Bước rà soát đối chiếu hướng đếm và có thể bỏ tỷ lệ ngoài yêu cầu.
- Sau đợt READY của C, bổ sung xử lý đề nghị sửa lặp. Nếu mọi lần xuất hiện của đoạn trích đều nằm trong phần bị thay bằng bảng đã xác minh, bỏ qua đề nghị đó. Nếu một lần nằm ngoài hoặc cắt qua biên, vẫn từ chối sửa mơ hồ. Đợt STALE của C và toàn bộ D dùng quy tắc này. D bổ sung hướng dẫn giữ tham chiếu dự án trong mỗi lần bàn giao và giới hạn yêu cầu đọc theo câu hỏi.

### Thử lại bản nháp

Thử ba lần với từng bản nháp trước khi sửa xử lý đoạn lặp. Ngoài năm ca cũ, ca `reverse` dùng nguyên bản nháp và câu hỏi của B STALE 1. B nhận quan sát cũ. C có thêm cột số đường đi vòng trong ca này, tính lại từ từng hàng đã lưu. Năm ca cũ giữ nguyên quan sát để kiểm tra thay đổi ở hướng dẫn rà soát.

| Mục tiêu | B | C |
|---|---:|---:|
| Đúng ô điểm trong bốn ca cũ | 12/12 | 11/12 |
| Bác bỏ nhận định mọi đường đều qua sandbox | 3/3 | 3/3 |
| Bỏ hoặc sửa đúng tỷ lệ đi vòng bị đảo | 0/3 | 2/3 |

Trong ca `one` lần 2, C sửa đúng chín ô qua các đề nghị sửa riêng, nhưng câu dẫn vẫn diễn đạt quá mức bằng chứng. Ca này chỉ đạt mục tiêu ô điểm. Ở lần 3, cùng đoạn trích khớp chín ô khiến cả quyết định bị từ chối. Áp dụng lại chính quyết định đó sau sửa đổi cho đủ chín ô chưa kiểm tra. Giữ nguyên kết quả gốc trong CSV. Chi phí 21 yêu cầu mới là **0,004577133 USD**. Ba lần thử `reverse` với B được ghi riêng trong cùng CSV, không thuộc 15 lượt ban đầu.

Ở E, chạy thêm 18 lượt rà soát với hướng dẫn cuối cùng. Bổ sung cột số đường đi vòng cho mọi quan sát có bảng `blocker_exposure`. E đạt 12/12 lượt về ô điểm và 3/3 lượt hỏi trực tiếp về đường đi, nhưng chỉ sửa được 1/3 bản nháp `reverse`. Lần đầu còn đảo tỷ lệ. Lần thứ hai chọn đúng tỷ lệ nhưng một đoạn trích khác không khớp bản nháp nên cả quyết định bị từ chối. Lần thứ ba sửa đúng thành 1/3 đường đi vòng. Tổng cộng **16/18**, chi phí 0,004160133 USD.

### Kết quả qua API của các bản tiếp theo

| Bản | Xác minh đủ 10 việc | Có câu trả lời | Đúng cả 10 dòng | Đúng toàn bộ | HTTP | Trung vị giây | USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| C | 4/6 | 5/6 | 3/6 | 3/6 | 58 | 93,5 | 0,029300397 |
| D | 6/6 | 4/6 | 4/6 | 4/6 | 37 | 64 | 0,013842476 |
| E | 3/6 | 6/6 | 3/6 | 3/6 | 50 | 87 | 0,029287834 |

- C READY 1 (`8c1a537d`) chỉ có bảy điểm. Lần gọi lại Work thiếu tham chiếu dự án. Một lần bàn giao không liên quan cho Daily Update dừng để hỏi thêm. Không có cập nhật nào được thực hiện.
- C STALE 1 (`256045d4`) đọc bảy việc nhưng hết ngân sách trước khi xác minh. Bảng đánh dấu đúng mười ô chưa kiểm tra. Câu dẫn còn nhầm chưa kiểm tra với chưa có đánh giá, nằm ngoài đoạn thay thế vì giữa câu này và bảng còn một tiêu đề riêng.
- C STALE 2 (`7f6df247`) chọn cả đoạn kết sau bảng nên bị từ chối. E thu hẹp vùng chọn khi có đoạn riêng ngay sau một bảng Markdown, giữ lại đoạn này và vẫn giới hạn phần dẫn ở một đoạn. Áp dụng lại quyết định cũ trên bản nháp với bảng thử gồm mười đánh giá cũ đã giữ được đoạn kết và sửa được câu về đường phụ thuộc. Không đổi điểm lần chạy C.
- D READY 3 (`26b08a22`) thiếu lời gọi trả quyết định rà soát. Chạy lại riêng bản nháp này với cách gọi mặc định và với `tool_choice=required` đều đạt 3/3, tổng cộng 0,000261246 USD. Chưa đủ bằng chứng để đổi giao thức. E nhắc trả quyết định có cấu trúc. Hệ thống vẫn dừng nếu thiếu quyết định hợp lệ.
- D STALE 1 (`c05826a7`) đã xác minh đủ mười việc qua các lần đọc lẻ. Lịch sử sau thu gọn dài 28.558 byte trong khi chỉ còn 28.266 byte. E rút ngắn hướng dẫn tổng hợp 384 byte so với D, giữ nguyên trần và bằng chứng.

E có ba lượt dùng nhóm và ba lượt đọc lẻ. Cả ba lượt dùng nhóm trả đúng mười việc. E READY 1 (`06cfac0f`) xác minh được tám điểm, gồm cả điểm 0. E STALE 1 (`66e64f11`) và STALE 3 (`4eb6cf0a`) dùng hết 22 lượt công cụ, trong đó lần lượt chín và tám lượt dành cho xác minh. Cả hai giữ được bằng chứng một phần và không cần thêm lần gọi mô hình để kết thúc điều tra. Cả năm ô còn thiếu của E đều ghi rõ chưa kiểm tra, không bị gán thành chưa có đánh giá.

E tránh được lỗi mất toàn bộ câu trả lời trong mẫu này, nhưng số lần kiểm tra đủ điểm thấp hơn B và D. Không thể kết luận E tốt hơn trên toàn dự án. Mẫu dùng cùng một câu hỏi của quản lý trên một dự án demo. Hạn chế còn lại là mô hình đôi khi chọn đọc từng việc dù đã có thể yêu cầu kiểm tra theo nhóm, hoặc không sửa được tỷ lệ bị đảo trong phần diễn giải. Chưa có người chấm độc lập.

Chi phí đã xác nhận cho đợt chạy tiếp là **0,081429219 USD**, gồm 145 yêu cầu qua API của C, D, E và 45 yêu cầu rà soát riêng. Cả 145 yêu cầu qua API đều có biên nhận khớp số token vào và ra đã ghi trong PostgreSQL. Dữ liệu dự án, công việc, quan hệ, trở ngại và đánh giá rủi ro của từng bản sao không thay đổi sau các hội thoại.

Trong CSV, `fail` là lượt không xuất bản câu trả lời, `partial` là câu đã xuất bản còn thiếu hoặc sai. Từng lượt được đối chiếu với dữ liệu demo và câu trả lời qua API. Các lượt lỗi có khối `safe_error` và không có văn bản trả lời. Không tính điểm cho bản nháp chưa xuất bản.

## Cách thử và hoàn tác

`APP_ORCHESTRATOR_SCORE_ORGANIZATIONS` mặc định là `[]` ở API và worker. Chỉ tổ chức đủ điều kiện điều tra Work 1.7 mới có thể chọn v21 cho lượt mới. Khi nhiều danh sách cùng khớp, v21 được ưu tiên trước v20. Gỡ tổ chức để quay về phiên bản đủ điều kiện tiếp theo. Lượt đang xử lý giữ phiên bản đã lưu và vẫn phải qua kiểm tra quyền trước khi công bố. Giữ nguyên ngân sách, một lần rà soát cho bản nháp đủ điều kiện và cơ chế dừng khi quá giới hạn.

Chạy từ thư mục `ai` để kiểm tra các trạng thái, dữ liệu thu gọn, tham chiếu không khớp, sửa chồng lấn, lựa chọn không thay bảng và giới hạn của Work.

```bash
.venv/bin/python -m pytest -q tests/test_work_scores.py tests/test_work_review.py tests/test_work_t9.py tests/test_work_live.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
```

Đợt đầu, nhóm trên đạt 358/358 sau khi cập nhật kỳ vọng của hai ca rút gọn dữ liệu để kiểm tra cả cờ mới. Lần chạy AI ngoại tuyến ban đầu có 2.407 ca đạt, hai ca này lỗi và 17 ca cần nhà cung cấp được loại. Đã chạy lại riêng hai ca lỗi và cả hai đạt. Ba ca kiểm tra biên bổ sung nằm trong nhóm 358. Backend đạt 79 ca về cấu hình, chọn phiên bản, phục hồi và xác minh trên PostgreSQL. Ruff, Pyright và kiểm tra cấu hình Docker Compose đều đạt.

Đợt chạy tiếp đạt **366/366** trong nhóm trên với mã cuối cùng. Ruff, kiểm tra định dạng và Pyright đạt trên bảy tệp Python thay đổi. Lần chạy toàn bộ AI ngoại tuyến trước các chỉnh sửa cuối đạt 2.416 ca, loại 17 ca cần nhà cung cấp. Chưa chạy lại toàn bộ sau đó. Không đổi backend hoặc cấu hình phát hành. Phần hướng dẫn đọc theo nhóm và cơ chế trả bằng chứng một phần áp dụng cho Work 1.7 dùng chung, kể cả khi Orchestrator chưa chọn v21.
