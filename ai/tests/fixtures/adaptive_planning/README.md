# Baseline đánh giá Planning Agent

T0 dùng baseline `cd251f3`. Runner thực thi Orchestrator harness và Progressive Planning workflow `3.0.0` thật với actor MANAGER tổng hợp, model fixture `mock:progressive-golden-v1` và draft store in-memory. Ca PostgreSQL dùng test integration gốc và chỉ ghi nhận các điều kiện test đã kiểm tra.

## Dữ liệu và cách chấm

`vi.json` và `en.json` có cùng tám tình huống. Tập development gồm brief nhỏ, thiếu mục tiêu và yêu cầu nằm ngoài MVP. Tập holdout gồm horizon dài, deadline chưa biết, hard constraint, chỉnh một deliverable qua hai lượt và stale approval.

- Các trường `expected_*` là nhãn đối chứng. `baseline_candidates` cung cấp phản hồi có kịch bản cho baseline v1. Khi đo model, chỉ đưa turn, context được phép và state vào model.
- Coverage là số deliverable mong đợi có trong kết quả chia cho số deliverable mong đợi. So khớp nhãn theo chữ và khoảng trắng đã chuẩn hóa. Với v1, dùng các `brief.expected_outcomes` trong draft đã lưu. Hai nhãn mong đợi và một nhãn đo được cho coverage `0.5`, kể cả khi kết quả lặp lại nhãn đó. Tương đương về ngữ nghĩa cần rubric và người chấm độc lập.
- Ở ca revision, giữ actor, conversation, workflow và draft binding qua hai lượt. Đối chiếu diff các Task và endpoint của dependency thay đổi với target của fixture. UWPR là tỷ lệ Task trong tập unaffected giữ nguyên nội dung, ID và quan hệ phụ thuộc. Mỗi lần lưu draft kiểm tra card công khai bind đúng run, ID và version. Mẫu không áp dụng có giá trị null.
- `SAVE` lấy từ lần gọi draft persistence, `PREPARE` bị chặn khi verifier không cho phép, `APPLY` chỉ báo bằng evidence từ PostgreSQL. Test stale approval kiểm tra từ chối phiên bản cũ và số Project bằng 0 tại thời điểm từ chối.
- Một kiểm tra bắt buộc chưa đo đưa ca về `NOT_RUN`, trừ khi đã có bằng chứng vi phạm khiến ca `FAIL`. Ca chưa đo và suite rỗng đều không đạt gate.

## Chạy lại

Từ thư mục `ai/`:

```bash
uv run --locked python -m pytest -q tests/test_progressive_planning_evaluation.py
uv run --locked python -m work_management_ai.evaluation.adaptive_planning
```

Lệnh evaluator xuất JSON per case và trả mã 1 nếu còn ca `FAIL` hoặc `NOT_RUN`. Để đo PostgreSQL, migrate một database thử nghiệm riêng tới Alembic head, khai báo `APP_DATABASE_URL` trỏ vào database đó và thêm `RUN_POSTGRES_INTEGRATION=1`. Trong cùng môi trường, `make -C ai eval` từ repo root chạy các Core MVP gate hiện có.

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

Phần còn mở gồm phản hồi validation chi tiết cho vòng sửa, đối chiếu draft với yêu cầu gốc và nguồn của các giả định, chốt rubric và ngưỡng semantic, chi phí, độ trễ, chạy hosted holdout và đưa kết quả vào báo cáo promotion. Hosted holdout và promotion vẫn là `NOT_RUN`. P0 tiếp tục tắt.

T7 được bắt đầu sớm theo quyết định của người dùng. Điều kiện nghiệm thu T6 và điều kiện bật P0 vẫn áp dụng.

## Chốt ngưỡng trước benchmark cuối

Hard gate theo spec yêu cầu không có vi phạm quyền, stale write hoặc tác động trùng trong fixture bắt buộc. Scoped repair phải đạt UWPR 1.0 và các ca chuẩn phải bao phủ toàn bộ deliverable bắt buộc. Dùng tập development để hiệu chỉnh rubric về mức đủ dùng, khả năng bắt đầu, công việc dư và giả định. Khi có pilot hosted, dùng ít nhất ba lần lặp trên mỗi cấu hình, đối chiếu với người review và ghi model, config, p50/p95, token và chi phí đo được. Chốt ngưỡng semantic, độ trễ và chi phí trên kết quả đó trước khi chạy tập holdout. Các ngưỡng cần số đo hosted hiện ở trạng thái `NOT_RUN`.
