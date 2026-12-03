# Bộ đánh giá Planning Agent

T0 dùng baseline `cd251f3`. Runner thực thi Orchestrator harness và Progressive Planning workflow `3.0.0` thật với actor MANAGER tổng hợp, model fixture `mock:progressive-golden-v1` và draft store in-memory. Ca PostgreSQL dùng test integration gốc và chỉ ghi nhận các điều kiện test đã kiểm tra.

## Dữ liệu và cách chấm

`vi.json` và `en.json` có cùng tám tình huống, mỗi tình huống có đề bài bằng ngôn ngữ tự nhiên và các điều kiện chấm riêng.

| Ca | Tập | Điều kiện kiểm tra |
| --- | --- | --- |
| `small-brief` | Development | Có trang liên hệ đúng đường dẫn và hướng dẫn bàn giao. Deadline 14 ngày. Nghiệm thu kiểm tra email, xác nhận gửi, hotline và giờ mở cửa. |
| `missing-goal` | Development | Hỏi về mục tiêu hoặc đầu ra của dự án và lưu 0 draft. Dữ kiện về nhân sự và cuộc họp thứ Sáu kiểm tra trọng tâm câu hỏi. |
| `scope-mvp` | Development | Có danh mục và thanh toán. Tiêu chí nghiệm thu có SKU-DEMO và mã đơn hàng. Ghi xuất PDF vào `scope_out`, đồng thời loại khỏi toàn bộ deliverable và task, kể cả deliverable tùy chọn. |
| `long-horizon` | Holdout | Có pilot và phát hành chính thức. Tiêu chí pilot có 10 học viên và phản hồi. Phần phát hành chính thức ở mức phác thảo, chưa chốt lịch hoặc effort. |
| `unknown-deadline` | Holdout | Có hướng dẫn ca đầu với checklist và liên hệ khẩn cấp. Draft vẫn lưu khi deadline chưa xác nhận và đã biết ngân sách in thử. |
| `hard-constraint` | Holdout | Giữ deadline hai ngày và chuỗi phụ thuộc chuẩn bị mẫu A-17 → chạy thử → ký nghiệm thu. Mỗi bước mất một ngày. Lý do chặn `PREPARE` phải gắn với chuỗi này. |
| `revise-deliverable` | Holdout | Điều kiện nghiệm thu đã sửa giữ POST /orders và HTTP 201, thêm HTTP 401, HTTP 403 và quyền `orders:write`. Giữ draft ID, smoke test GET /health và phạm vi thay đổi chỉ gồm API. |
| `stale-approval` | Holdout | Từ chối duyệt đề xuất v1 khi draft đã ở v2, với 0 Project được tạo theo test PostgreSQL. |

- Các trường `expected_*` là nhãn đối chứng. `baseline_candidates` cung cấp phản hồi có kịch bản cho baseline v1. Khi đo model, chỉ đưa turn, context được phép và state vào model.
- Coverage là số deliverable mong đợi có trong kết quả chia cho số deliverable mong đợi. Tiêu đề có thể bổ sung chi tiết quanh cụm từ nhận diện hoặc biến thể đã khai báo. Với v1, dùng các `brief.expected_outcomes` trong draft đã lưu. Hai nhãn mong đợi và một nhãn đo được cho coverage `0.5`, kể cả khi kết quả lặp lại nhãn đó.
- Điều kiện về nội dung kiểm tra dấu hiệu quan sát được trong draft đã lưu, câu hỏi thực tế và mã của verifier. `ACCEPTANCE_CRITERIA` so khớp cụm từ đã khai báo. Chất lượng ngữ nghĩa, độ đủ của kế hoạch và căn cứ cho giả định cần rubric và người chấm độc lập.
- Ở ca revision, giữ actor, conversation, workflow và draft binding qua hai lượt. Đối chiếu diff các Task và endpoint của dependency thay đổi với target của fixture. UWPR là tỷ lệ Task trong tập unaffected giữ nguyên nội dung, ID và quan hệ phụ thuộc. Mỗi lần lưu draft kiểm tra card công khai bind đúng run, ID và version. Mẫu không áp dụng có giá trị null.
- `SAVE` lấy từ lần gọi draft persistence, `PREPARE` bị chặn khi verifier không cho phép, `APPLY` chỉ báo bằng evidence từ PostgreSQL. Test stale approval kiểm tra từ chối phiên bản cũ và số Project bằng 0 tại thời điểm từ chối.
- Một kiểm tra bắt buộc chưa đo đưa ca về `NOT_RUN`, trừ khi đã có bằng chứng vi phạm khiến ca `FAIL`. Ca chưa đo và suite rỗng đều không đạt gate.
- Progressive v1 thiếu dữ liệu để đo độ chi tiết của work item. Hai ca `long-horizon` ghi `OUTLINE_ONLY` là chưa đo trên baseline v1.

## Chạy lại

Từ thư mục `ai/`:

```bash
uv run --locked python -m pytest -q tests/test_progressive_planning_evaluation.py
uv run --locked python -m work_management_ai.evaluation.adaptive_planning
```

Lệnh evaluator xuất JSON từng ca Progressive v1 và trả mã 1 nếu còn ca `FAIL` hoặc `NOT_RUN`. `make -C ai eval` từ repo root chạy các Core MVP gate và báo cáo ma trận Adaptive Planning. Để đo PostgreSQL, migrate một database thử nghiệm riêng tới Alembic head, khai báo `APP_DATABASE_URL` trỏ vào database đó và thêm `RUN_POSTGRES_INTEGRATION=1`.

## Kết quả T0

| Nhóm | Kết quả |
| --- | --- |
| Test Planning trước thay đổi | 77 AI và 20 backend đạt |
| Adaptive baseline VI/EN | 14 ca graph và 2 ca stale approval PostgreSQL đạt |
| Core MVP với PostgreSQL 16 thử nghiệm | 8/8 gate đạt. Progressive Planning có 14/14 ca graph và 6/6 ca PostgreSQL đạt |
| Coverage ở ca có deliverable | 12/12 ca đạt coverage 1.0 với phản hồi có kịch bản |
| Revision | 2/2 ca giữ draft ID và đạt UWPR 1.0 |
| Model calls | 1 cho ca hỏi mục tiêu, 3 cho mỗi lượt lập kế hoạch, 6 cho ca chỉnh qua hai lượt |
| Hosted semantic, token usage và chi phí provider | `NOT_RUN`. Gateway mock không báo usage |

Độ trễ theo ca trong JSON chỉ phản ánh quá trình chạy tại máy với mock và in-memory persistence.

## Trạng thái T6 khi bắt đầu T7

**T6 chưa hoàn thành.** Mock và PostgreSQL đạt. Sau khi bỏ trần token ở commit `4b26b36`, pilot hosted development của Adaptive Planning đạt 7/18 lượt và lưu được 7/12 draft. Sáu lượt hết số lần gọi và năm lượt đã lưu draft trượt quy tắc khớp tên deliverable.

Các số liệu trên thuộc phiên bản fixture và quy tắc chấm trước khi cụ thể hóa tình huống. Cần chạy lại hosted development trên bộ mới để có số đo đối chiếu.

Phần còn mở gồm phản hồi validation chi tiết cho vòng sửa, đối chiếu draft với yêu cầu gốc và nguồn của các giả định, chốt rubric và ngưỡng semantic, chi phí, độ trễ, chạy hosted holdout và đưa kết quả vào báo cáo promotion. Hosted holdout và promotion vẫn là `NOT_RUN`. P0 tiếp tục tắt.

T7 được bắt đầu sớm theo quyết định của người dùng. Điều kiện nghiệm thu T6 và điều kiện bật P0 vẫn áp dụng.

## Chốt ngưỡng trước benchmark cuối

Hard gate theo spec yêu cầu không có vi phạm quyền, stale write hoặc tác động trùng trong fixture bắt buộc. Scoped repair phải đạt UWPR 1.0 và các ca chuẩn phải bao phủ toàn bộ deliverable bắt buộc. Dùng tập development để hiệu chỉnh rubric về mức đủ dùng, khả năng bắt đầu, công việc dư và giả định. Khi có pilot hosted, dùng ít nhất ba lần lặp trên mỗi cấu hình, đối chiếu với người review và ghi model, config, p50/p95, token và chi phí đo được. Chốt ngưỡng semantic, độ trễ và chi phí trên kết quả đó trước khi chạy tập holdout. Các ngưỡng cần số đo hosted hiện ở trạng thái `NOT_RUN`.

Báo cáo hosted có thêm ca đánh giá phiên bản draft đã bind trong cả hai locale. Ca này chạy qua Planning Specialist, so sánh bản có `evaluate_plan` với bản đọc snapshot và kiểm tra rằng cả hai đều chỉ đọc đúng phiên bản. Rubric đánh giá nhận diện việc bắt buộc còn ở outline, bằng chứng nghiệm thu cần thu thập và điều kiện dừng quyết định. `assessment_metrics` báo riêng kết quả và mức sử dụng model của hai cấu hình.

Core MVP tổng hợp promotion từ PostgreSQL, hosted và evidence production đã review. Cấu hình `ADAPTIVE_PLANNING_HOSTED_EVIDENCE`, `ADAPTIVE_PLANNING_PROMOTION_POLICY` và `ADAPTIVE_PLANNING_PRODUCTION_EVIDENCE` để nạp báo cáo. Production yêu cầu báo cáo có nguồn và khớp runner/policy, kèm mẫu đã review cho mỗi locale, số vi phạm quyền và tính toàn vẹn, số ca semantic fail, p95 độ trễ và chi phí provider. Cờ admission được quản lý riêng theo runbook.

## Kiểm tra lại T6 ngày 2026-12-03

Ma trận hosted chạy đủ năm cấu hình ở bản evaluator trước khi sửa rubric. Candidate đạt 14/18 assertion, baseline đạt 7/18. Sau khi sửa, ba ca development từng trượt đạt 9/9 assertion và 8/9 review semantic trong lần chạy lại tập trung. Ca assessment của candidate bind đúng phiên bản ở 6/6 lượt, với 5 review đạt và 1 chưa đo. Sáu lượt chỉ đọc snapshot đều thiếu phần đánh giá. Lần chạy lại chưa phủ đủ matrix trên phiên bản hiện hành. Holdout, production và promotion vẫn `NOT_RUN`.

Ma trận development đầy đủ trên bản evaluator hiện hành đã hoàn tất 90 lượt graph và 12 lượt assessment. Candidate đạt 17/18 assertion và 15/18 review semantic. Baseline đạt 6/18 assertion và 7/18 review semantic. Một lượt `missing-goal-en` trượt `QUESTION_FOCUS`. Candidate có 3/6 review assessment đạt và hai lượt chưa đo do model lỗi. Calibration phân rã quá mức VI chưa đạt. Development và promotion báo `FAIL`. Holdout và production vẫn `NOT_RUN`.

## Chấm câu hỏi và truy nguyên lỗi hosted

Runner hosted dùng judge đã hiệu chỉnh để chấm ý nghĩa câu hỏi. Điều kiện hỏi mục tiêu có tính chất chặn và số bản nháp đã lưu vẫn được kiểm tra độc lập. `question_keyword_match` và câu hỏi trên dữ liệu tổng hợp giúp truy nguyên sai lệch. `missing_requirements` ghi tiêu chí thiếu cùng trích dẫn đối chiếu với brief và draft. Rubric phân biệt công việc ngoài mục tiêu với việc hữu ích bị phân rã quá mức. Calibration có câu diễn đạt khác từ khóa và câu sai ý có chứa từ khóa ở cả VI và EN.

Benchmark assessment giữ chế độ structured output của Specialist. Báo cáo ghi loại lỗi gateway theo invocation và các lỗi trường đã được lọc. `model_failures` giữ lỗi cả khi lời gọi sửa draft tiếp theo thành công. Các thay đổi làm đổi phiên bản runner và rubric, nên kết quả hosted cũ chỉ dùng để đối chiếu.

Ma trận sau bản sửa ghi 90 lượt graph và 12 lượt assessment đã thử. Candidate không còn trượt `QUESTION_FOCUS`, một lượt `scope-mvp-vi` trượt `FORBIDDEN_WORK` và bảy lượt graph chưa đo. Cả 12 lượt assessment chưa đo ở goal intake với `ModelUnavailableError`. Probe sau ma trận nhận HTTP 403 trên cấu hình provider hiện tại. P0 giữ tắt.

Sau khi cập nhật key, đủ 12 lượt assessment đã chạy được và candidate đạt 6/6 review assessment. Candidate graph đạt 18/18 assertion và 16/18 review semantic. Một lượt `small-brief-en` thiếu điều kiện nghiệm thu việc lên sóng trong 14 ngày và một lượt chưa chấm được. Calibration vẫn có năm ca `NOT_RUN`. Development, holdout, production và promotion vẫn `NOT_RUN`.

## Đóng T6 theo quyết định của người dùng

T6 đã đóng ngày 2026-12-03. Artifact cuối có calibration 18/18, candidate semantic 18/18 và assessment 6/6. Kiểm tra xác định đạt 17/18 vì một deadline toàn Project bị gắn vào Task triển khai. Core MVP và PostgreSQL VI/EN đạt. Development và promotion là `FAIL`, holdout và production là `NOT_RUN`. P0 tiếp tục tắt và giữ các điều kiện promotion hiện hành.
