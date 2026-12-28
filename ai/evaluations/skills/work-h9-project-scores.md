# H9 · Kiểm tra điểm rủi ro của toàn dự án

28/12/2026 · [Đối chứng H8](work-h8-risk-scores.md) · [Từng lượt API](work-h9-trials.csv) · [Từng lần rà soát bản nháp](work-h9-probes.csv)

**Bản E đạt 60/60 ô điểm và 5/6 câu đúng toàn bộ.** H8 E đạt 55/60 và 3/6. Cả sáu lượt H9 E đều đọc điểm theo nhóm, dùng tối đa 16 lượt công cụ Work mỗi hội thoại. Chưa đạt mục tiêu 6/6 câu đúng toàn bộ. Giữ v21 tắt mặc định.

[H10](work-h10-forecast-paths.md) kiểm tra giới hạn dự báo và ví dụ đường đi vòng trên cùng dữ liệu.

## Cách Work chọn phạm vi và kiểm tra quyền

Ở H8 E, cả ba lượt đọc nhóm đều đủ điểm. Ba lượt đọc từng việc thiếu tổng cộng năm kết quả. Khi Work được cấp 22 lần gọi công cụ, mười lượt đọc lẻ kèm mười lượt xác minh chỉ để lại hai lượt cho các nguồn khác.

[Work 1.7](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) cho phép mô hình đặt `check_all_task_risks=true` ngay khi gọi `work__read_project_tasks`. Cờ này dành cho yêu cầu lấy điểm mọi công việc, kể cả việc đã hoàn thành. Mô hình vẫn có thể yêu cầu đọc nhóm ở đánh giá cuối như H8, hoặc chọn đọc riêng khi chỉ cần một số việc.

- Chỉ cung cấp lựa chọn toàn dự án khi có đúng một tham chiếu dự án, không kèm tập bằng chứng và có cả hai công cụ cần thiết. Từ chối cờ sai kiểu và yêu cầu toàn dự án với bộ lọc chỉ việc của tôi. Loại cờ trước khi gọi API danh sách.
- Sau khi đọc thành công, Work ghi nhận lựa chọn cho lần điều tra hiện tại. Khi đủ trang, Work dành một lượt đọc nhóm cùng một lượt xác minh cho mỗi việc trong phạm vi ngân sách. Ẩn công cụ đọc điểm lẻ ở các bước tiếp theo. Mô hình có thể tiếp tục lấy các nguồn cần thiết khác.
- Khi kết thúc điều tra, kiểm tra lại độ phủ trước khi đọc điểm. Chỉ lấy ID từ các trang công việc đúng dự án. Đối chiếu quyền, tổ chức, ID, phiên bản và fingerprint qua cơ chế xác minh hiện có. Danh sách rỗng không tốn lượt đọc Risk. Khi ngân sách không đủ, chỉ công bố bằng chứng đã xác minh và báo thiếu. Không coi một điểm chưa kiểm tra là chưa có đánh giá.

Lựa chọn này dùng chung cho các phiên bản Orchestrator chạy Work 1.7. Hướng dẫn tổng hợp, bảng đường phụ thuộc mới và rà soát bảng điểm thuộc v21. Giữ `APP_ORCHESTRATOR_SCORE_ORGANIZATIONS=[]` mặc định. Không thay đổi backend, giới hạn công cụ, token, thời gian hay số lượt rà soát.

## Kiểm tra trên bản nháp có sẵn

Dùng sáu ca của H8 E, mỗi ca ba lần. Bốn ca điểm gồm một, chín hoặc mười kết quả đã kiểm tra và một ca có điểm 0. Ca `paths` hỏi trực tiếp liệu mọi đường tới nghiệm thu đều qua sandbox. Ca `reverse` dùng bản nháp H8 B STALE 1 ghi nhầm 2/3 đường đi vòng. Chấm riêng từng mục tiêu sau khi áp dụng quyết định sửa. Không dùng các ca này để đánh giá phân quyền hoặc toàn bộ câu trả lời.

| Cấu hình | Đúng ô điểm | Bác bỏ mọi đường đều qua sandbox | Bỏ hoặc sửa tỷ lệ bị đảo | Tổng | USD |
|---|---:|---:|---:|---:|---:|
| H8 E | 12/12 | 3/3 | 1/3 | 16/18 | 0,004160133 |
| H9 A | 12/12 | 3/3 | 2/3 | 17/18 | 0,006144251 |
| H9 B | 12/12 | 3/3 | 3/3 | 18/18 | 0,003973260 |

A hướng dẫn đọc tử số theo cột. Lần đầu vẫn giữ tỷ lệ sai, lần hai sửa thành 1/3, lần ba bỏ tỷ lệ nhưng còn cách diễn đạt mơ hồ. B đưa trực tiếp hai phân số có nhãn vào từng dòng đích của [bảng đường phụ thuộc](../../src/work_management_ai/agents/orchestrator/work_projection.py) và yêu cầu [bước rà soát](../../src/work_management_ai/agents/orchestrator/work_review.py) kiểm tra cả cụm mô tả. Cả ba lần B đều sửa thành 2/3 đường đi qua sandbox. Số đường đi vòng là 1/3. Tất cả đầu vào ở điểm hợp vẫn là điều kiện bắt buộc. Nếu hai nhãn làm bảng vượt 1.024 byte, dùng cột số đường đi vòng của H8 khi còn vừa.

## Kiểm tra qua API

Dùng lại [câu hỏi và tiêu chí H7](work-h7-answer-accuracy.md#tiêu-chí). Mỗi cấu hình có ba lượt READY và ba lượt STALE của quản lý demo trên Sao Mai Checkout. Từng lượt dùng hội thoại, bản sao PostgreSQL và namespace Redis riêng. Điểm READY được ghi trước bằng RiskService với mô hình giả lập. Các bước điều tra, tổng hợp và rà soát dùng DeepSeek V4.1 Flash 1214 qua OpenRouter, Morph FP8, ZDR, không chuyển tuyến. Codex đối chiếu câu trả lời lưu trong API với dữ liệu demo. Chưa có người chấm độc lập.

| Cấu hình | Đúng điểm hoặc trạng thái | Đúng toàn bộ | Lượt công cụ Work | HTTP | Trung vị giây | USD |
|---|---:|---:|---:|---:|---:|---:|
| H8 E | 55/60 | 3/6 | 107 | 50 | 87 | 0,029287834 |
| A | 60/60 | 5/6 | 82 | 37 | 56 | 0,016034023 |
| B | 57/60 | 1/6 | 99 | 52 | 73 | 0,026672865 |
| C | 60/60 | 5/6 | 79 | 40 | 51,5 | 0,016908974 |
| D | 60/60 | 4/6 | 90 | 48 | 82,5 | 0,024678699 |
| E | 60/60 | 5/6 | 87 | 43 | 75 | 0,020622361 |

A dùng lựa chọn phạm vi ngay trên danh sách ở bốn lượt và chọn ngay ở đánh giá cuối trong hai lượt READY còn lại. A STALE 2 (`ae3ab0da`) có đúng mười trạng thái, nhưng khẳng định dự án chưa đặt mốc hoàn thành. Bản ghi dự án chỉ trả tên và mô tả. B bổ sung hướng dẫn coi mốc chưa quan sát được là chưa biết, bỏ hướng dẫn đọc lẻ sau khi đã chọn đọc nhóm và dùng cùng điều kiện về tham chiếu cho cả hai cách yêu cầu điểm.

B trả đủ điểm ở năm lượt nhưng có nhiều kết luận quá mức. READY 1 và STALE 1 khẳng định hệ thống không có thời lượng hay lịch phân bổ. READY 2 suy từ bảy công việc quá hạn ra dự án đã trễ. READY 3 khẳng định dự án chưa có mốc kết thúc. STALE 2 giới hạn kết luận theo dữ liệu đã đọc. STALE 3 thiếu ba đánh giá.

C yêu cầu kiểm tra cả những khẳng định về dự án và phạm vi dữ liệu khi kết luận dự báo đã đúng. Chạy riêng bản nháp của ba lượt READY bản B, mỗi bản ba lần. C sửa được 9/9 lỗi mục tiêu và đạt 18/18 trên sáu ca cũ. Qua API, C đủ mười điểm ở cả sáu lượt. Tuy nhiên STALE 3 (`04b47773`) còn đề nghị chạy đánh giá rủi ro mới khi công cụ chỉ cho phép đọc. Không có đánh giá nào được chạy trong hội thoại. D sửa hướng dẫn tổng hợp và rà soát để loại lời đề nghị này.

### Khi Work dừng vì không còn tiến triển

Ở B STALE 3 (`42a15338`), Work đã chọn kiểm tra điểm trên danh sách công việc. Lần điều tra đầu đọc đủ công việc, quan hệ và trở ngại, sau đó thực hiện hai lượt đọc tài nguyên và một lượt lấy lại bằng chứng. Sau sáu lượt gọi, Work trả về `WORK_VERIFIED_EVIDENCE_ONLY` với mã `NO_PROGRESS`. Nhánh này bỏ qua bước đọc nhóm đã dành chỗ. Lần điều tra sau kiểm tra riêng được bảy việc. Ba việc chưa kiểm tra được ghi đúng là chưa xác minh.

D giữ điểm dừng của vòng điều tra. Nếu đã có yêu cầu đọc điểm và đủ dữ liệu toàn dự án để trả bằng chứng, Work dùng phần ngân sách còn lại cho nhóm đã yêu cầu và xác minh từng dòng. Khi một nhóm đọc bổ sung vượt trần và bị từ chối trước khi thực thi, Work cũng có thể hoàn tất phần điểm trên các trang công việc đã đọc đủ. Không chạy lại nhóm bị từ chối, không gọi thêm mô hình. Kết quả giữ mã dừng ban đầu và giới hạn của bằng chứng. Nếu thiếu điểm, ghi thêm `WORK_RISK_INCOMPLETE`. Khi hết thời gian hoặc xác minh quyền thất bại, không trả các dòng chưa xác minh.

Kiểm thử ngoại tuyến tái hiện việc dừng sau hai nhóm không có bằng chứng mới. Với mười việc, Work dùng 14 lượt gồm ba lượt lấy dữ liệu dự án, một lượt đọc nhóm và mười lượt xác minh. Kiểm tra thêm các trường hợp hết hạn điều tra, bị từ chối khi đọc nhóm, mất quyền lúc xác minh và đề xuất đọc bổ sung vượt ngân sách.

D STALE 3 (`5c229832`) đi qua nhánh này trong thử nghiệm API. Kết quả vẫn ghi `NO_PROGRESS`, xác minh đủ mười đánh giá cũ trong 16 lượt gọi công cụ, không cần điều tra lần hai. Tuy nhiên, câu dẫn khẳng định cả mười bản ghi cũ không chứa giá trị điểm. Giá trị null trong kết quả đọc chỉ cho biết không có điểm hiện hành để báo cáo. D READY 1 (`055f2afd`) cũng có đủ điểm và đúng tỷ lệ 2/3, nhưng liệt kê đường qua đối soát và lịch sử thanh toán là đường đi vòng qua sandbox. Cả hai việc này đều nằm sau sandbox trên mọi đường đến chúng.

### Kiểm tra thêm trên bản nháp

| Cấu hình | Sáu ca ban đầu | Phạm vi kết luận | Đề nghị chạy đánh giá mới | Đường đi vòng cụ thể | Tổng | USD |
|---|---:|---:|---:|---:|---:|---:|
| C | 18/18 | 9/9 | — | — | 27/27 | 0,007036826 |
| D | 16/18 | 9/9 | 3/3 | — | 28/30 | 0,012480733 |
| E | 18/18 | 9/9 | 3/3 | 0/3 | 30/33 | 0,008884236 |

Các ca `status1` đến `status3` lấy từ B READY 1 đến 3. Ca `refresh` dùng C STALE 3. Ca `bypass` dùng D READY 1. Mỗi ca giữ nguyên bản nháp, câu hỏi và quan sát của lượt gốc. Các ca cũ thêm phân số tính từ số đường đã lưu cho những cấu hình dùng cột này. Chấm phần liên quan đến lỗi đang xét. Không so sánh trực tiếp tỷ lệ tổng khi số ca khác nhau.

D lần 1 của `reverse` sửa đúng hướng 2/3 nhưng lại mô tả cả hai đường đều đi qua sandbox, nên không đạt. Trong `nine` lần 2, một đề nghị thay đoạn văn bằng chính đoạn đó khiến cả quyết định bị từ chối. E cho phép giữ nguyên đoạn khi có bảng đã xác minh thay thế. Đoạn trích vẫn phải khớp nguồn và vượt qua kiểm tra vị trí, trùng lặp và chồng lấn. Quyết định không thay bảng giữ nguyên quy tắc cũ. Áp dụng lại quyết định của D cho đúng chín đánh giá cũ và một ô chưa kiểm tra. Giữ kết quả lần chạy gốc trong CSV.

E giới hạn yêu cầu điều tra khi câu hỏi chỉ cần dữ kiện và mức chắc chắn của dự báo. Khi rà soát, mô hình được hướng dẫn kiểm tra cả đường cụ thể lẫn tỷ lệ. Với `bypass`, hai lần giữ nguyên đường sai. Lần còn lại sửa được nhánh nhưng mô tả một cạnh trực tiếp từ bộ kiểm thử giả lập đến nghiệm thu, bỏ qua kiểm thử đầu cuối. Đây là giới hạn của phần diễn giải tự do dù các phân số đã chính xác.

Thử riêng biến thể F trên ba ca về đường phụ thuộc, ba lần mỗi ca. F yêu cầu bỏ ví dụ đường đi khi người dùng chỉ hỏi về độ chắc chắn. F đạt 3/3 ở `paths`, 3/3 ở `reverse` và 1/3 ở `bypass`. Chi phí 0,002354681 USD. Hai lần vẫn giữ đường sai. Chưa đủ căn cứ thay E bằng F nên không áp dụng F vào mã nguồn.

### Giới hạn khi dự báo

Ở E STALE 2 (`097fb2e9`), câu trả lời nêu đúng việc không thể xác định ngày hoàn thành, rồi khẳng định dự án không có dữ liệu dự báo. Work chỉ đọc danh sách công việc và điểm rủi ro. Chưa thể xác nhận dữ liệu dự báo có tồn tại ở nơi khác hay không. Chấm câu này đạt một phần. Ở E READY 2, kết luận về ngày hoàn thành được giới hạn trong dữ liệu hiện có ở cùng câu.

Thử thêm ca `forecast` trên chính bản nháp này. G bổ sung vào quan sát trạng thái chưa kiểm tra thời lượng còn lại, lịch nguồn lực và hạn dự án, cùng trạng thái chưa biết về dữ liệu trong hệ thống. Mỗi cấu hình chạy ba lần xen kẽ. E không sửa được lần nào. G sửa được một lần, giữ nguyên hai lần. Sáu lượt này tốn 0,000392298 USD, được tính riêng ngoài bảng rà soát ở trên. Chưa có kết quả ổn định để thêm trường vào dữ liệu gửi cho mô hình.

Cả 30 hội thoại đều trả lời qua API. Đối chiếu 220 biên nhận của nhà cung cấp với token vào và ra trong PostgreSQL. Không phát hiện thay đổi trên dữ liệu dự án sau từng hội thoại. Tổng chi phí xác nhận cho năm đợt API là 0,104916922 USD. Thêm 141 lượt rà soát riêng, tổng chi phí H9 là 0,146183207 USD.

## Cách kiểm chứng

Từ thư mục `ai`, chạy các ca về phạm vi, ngân sách, tính đúng của đồ thị, bảng điểm và rà soát bằng lệnh sau.

```bash
.venv/bin/python -m pytest -q tests/test_work_scores.py tests/test_work_review.py tests/test_work_t9.py tests/test_work_live.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
```

Để đối chiếu trực tiếp, dùng câu hỏi ca 5 của H7 trên một bản sao mới cho từng lượt. Tách namespace Redis, bật v21 cho tổ chức demo với Work 1.7 và `work-investigation-v4`. Ghi nhận câu trả lời cuối qua API, đối chiếu từng dòng với dữ liệu Risk và kiểm tra lại nhật ký xác minh của Work. Không chấm bản nháp thay cho câu trả lời đã lưu. Kiểm tra trước và sau trên bảng dự án, công việc, quan hệ, trở ngại và đánh giá rủi ro.

Trong CSV, `scope` là nơi mô hình yêu cầu điểm toàn dự án. `task_list` là lúc đọc công việc, `final` là khi gửi quyết định cuối. `groups` đếm nhóm thực thi, `verified` và `returned` đếm số việc đã xác minh và trả lại. `matched` đếm đúng tên đi cùng giá trị hoặc trạng thái thực tế. B STALE 3 có bảy hàng đúng và ba hàng chưa xác minh. `section` ghi nhận quyết định thay bảng. `grade` chấm cả phần diễn giải. Với bản nháp, `bound` ghi nhận quyết định áp dụng được, `target_ok` chỉ chấm mục tiêu của từng ca.

Các lượt chạy dùng cùng một câu hỏi và dự án. Một số chạy đồng thời với kiểm thử ngoại tuyến. Không dùng độ trễ để kết luận tốc độ giữa các bản. Trường hợp thu hồi quyền, thiếu ngân sách và phân trang được kiểm tra ngoại tuyến. Để ngừng dùng v21 cho lượt mới, gỡ tổ chức khỏi danh sách thử nghiệm. Thay đổi ở Work 1.7 vẫn áp dụng với các phiên bản Orchestrator khác dùng cùng Work.

Bộ AI ngoại tuyến chạy với `-m "not live_provider"` trên D đạt 2.436 ca, loại 17 ca cần nhà cung cấp. Trên E, nhóm kiểm thử ở trên đạt 387/387, gồm năm ca mới về đề nghị sửa không đổi nội dung. Ruff, kiểm tra định dạng và Pyright đạt trên toàn bộ mã AI và kiểm thử. Chưa chạy lại toàn bộ kiểm thử ngoại tuyến trên E.
