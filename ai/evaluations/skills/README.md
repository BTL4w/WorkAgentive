# So sánh hướng dẫn điều tra Work

Xem [T48 · Mô phỏng chuyển việc giữa các tuần](parallel-agent-t48.md) để so sánh tải trước và sau mà không thay đổi lịch.

Xem [T47 · Giao việc, bằng chứng Risk và rà soát câu trả lời](parallel-agent-t47.md) để đối chiếu 20 lượt Luna và Terra với T46 và chạy lại các ca lỗi bằng dữ liệu giả lập.

Xem [T46 · So sánh tiến độ và truy vết phụ thuộc](parallel-agent-t46.md) để đối chiếu hai vòng đo Luna và Terra.

Xem [T45 · Chạy Codex Proxy cùng make dev](parallel-agent-t45.md) để cài đặt, kiểm tra TLS và xem kết quả Luna và Terra.

Xem [T44 · Cấu hình Codex Proxy chạy riêng](parallel-agent-t44.md) để tự quản lý máy chủ proxy.

Xem [T43 · So sánh DeepSeek, Luna và Terra](parallel-agent-t43.md) để kiểm tra biên nhận ngoại tuyến và thử luồng hiển thị qua proxy cục bộ.

Xem [trạng thái P0](p0-results.md) và [lịch seed 17](p0-dry-run.json). Mỗi bộ ba dùng cùng câu hỏi, dữ liệu, ngày tham chiếu, model, endpoint và tiến trình worker. Mỗi nhánh bắt đầu bằng hội thoại riêng. Đổi thứ tự trong từng bộ ba để mỗi nhánh xuất hiện ở mỗi vị trí 7 hoặc 8 lần.

| Nhánh | Cấu hình trên Orchestrator v16 | Bằng chứng cần kiểm |
|---|---|---|
| A | T15b, Work 1.3.0 | Không có hướng dẫn hoặc biên nhận nạp gói |
| B | Work 1.4.0, chèn trực tiếp [fixture T04](../../tests/fixtures/investigation-v1.md) sau khi kiểm quyền | Có hướng dẫn khi gọi Work, không có biên nhận nạp gói |
| C | Work 1.4.0, bắt buộc nạp gói đã ghim khi giao việc cho Work | Digest của nội dung gửi, quyết định và biên nhận nạp gói khớp nhau |

B và C cùng dùng chính sách forced. Phép đo này chưa kiểm tra khả năng model tự chọn Skill. A giữ trần input của manifest cũ là 24.000 token. B và C có trần 508.000 token. Khi lượng bằng chứng chạm trần cũ, cần xét cả ảnh hưởng của giới hạn này khi giải thích chênh lệch với A.

## Rà soát bản nháp Work độc lập trên dữ liệu giả lập

Mặc định dùng [Antigravity CLI ở chế độ headless](https://antigravity.google/docs/cli/headless/) với `gemini-helium-low` cho bước này. Ưu tiên [kết quả H15 C đã lưu](work-h15-helium-full.md) khi cần đối chiếu. Từ thư mục `ai`, kiểm tra lại các quyết định đã lưu mà không gọi model.

```bash
.venv/bin/python -m pytest -q tests/test_work_h15_helium.py
```

Khi cần đo mới, đăng nhập `agy`, xem hạn mức bằng `agy usage` rồi chọn một ca H15. Lệnh sau dùng hạn mức cho một nhiệm vụ độc lập.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h15_helium --live quoted
```

Chỉ lấy `structured_output` cuối cùng khi CLI báo thành công, kiểm tra `LineReview` rồi áp dụng bản sửa cục bộ. Nếu có lỗi thì dừng, không tự chuyển sang API trả phí. Theo [FAQ của Google](https://antigravity.google/docs/faq/), không dùng CLI làm proxy model cho vòng lặp agent bên ngoài. Cấu hình này chỉ áp dụng cho đánh giá độc lập, giữ nguyên cách ứng dụng gọi model và quy trình P0 bên dưới.

### H17 · Ngày hoàn tất thực tế

[H17](work-h17-dates.md) dùng cùng câu hỏi với ba trạng thái bằng chứng và bốn bản nháp. Chạy lại 36 quyết định đã lưu từ thư mục `ai` mà không dùng hạn mức.

```bash
.venv/bin/python -m pytest -q tests/test_work_h17.py
```

Để đo mới một ca, dùng mã `<bằng chứng>-<bản nháp>`. Ví dụ sau kiểm tra việc sửa một bản nháp khẳng định chưa có ngày lưu khi hệ thống chưa kiểm tra ngày đó.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h17 --live unchecked-absent
```

### H18 · Ngày hoàn tất và điểm rủi ro

[H18](work-h18-evidence.md) đo cùng một lỗi suy diễn trên hai công việc, hai cách hỏi và hai loại bằng chứng. Chạy lại các quyết định đã lưu, gồm cả đối chứng H17, từ thư mục `ai` mà không gọi model.

```bash
.venv/bin/python -m pytest -q tests/test_work_h18.py
```

Để đo mới một ca bằng hạn mức CLI, dùng mã `<dự án>-<loại dữ liệu>-<cách hỏi>-<bằng chứng>-<bản nháp>`. Ví dụ dưới đây hỏi điểm rủi ro của Duyệt ảnh để ghi vào báo cáo. Bản nháp đưa ra một con số dù điểm chưa được kiểm tra.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h18 --live may-risk-report-unchecked-value
```

Nếu quyết định đúng cấu trúc nhưng bộ kiểm tra cục bộ từ chối bản sửa, lệnh ghi quyết định, mã lỗi và `answer: null` ra stdout rồi thoát với mã 1. Giữ lượt này trong mẫu số khi chấm. Không dùng nội dung đề xuất sửa làm câu trả lời.

### H19 · Trạng thái ngày hoàn tất theo công việc

[H19](work-h19-dates.md) dùng lại các ca H18 và hiển thị `UNCHECKED` cạnh hạn chót khi Work xác nhận chưa kiểm tra ngày hoàn tất. Kiểm tra thay đổi trên từng dòng và phát lại quyết định của cả hai cấu hình từ thư mục `ai` mà không dùng hạn mức.

```bash
.venv/bin/python -m pytest -q tests/test_work_h18.py tests/test_work_h19.py
```

Để đo mới một ca bằng hạn mức CLI, dùng cùng mã ca như H18. Ví dụ này kiểm tra bản nháp lấy hạn chót của Duyệt ảnh làm ngày hoàn tất.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h19 --live may-date-direct-unchecked-due
```

### H20 · Bảng dài, phạm vi đọc và kiểm tra hồi quy

[H20](work-h20-review.md) áp dụng cách trình bày H19 cho 20 ca H15 và 15 ca mới. Từ thư mục `ai`, kiểm tra các trang, bảng gửi cho model và phát lại quyết định đã lưu mà không gọi model.

```bash
.venv/bin/python -m pytest -q tests/test_work_h15_helium.py tests/test_work_h19.py tests/test_work_h20.py
```

Để đo mới một ca bằng hạn mức CLI, dùng mã H15 hoặc ghép `date`, `injection`, `mixed`, `full`, `partial` với số dòng 20, 50 hoặc 100. Ví dụ này yêu cầu phân biệt ba công việc có tên gần giống nhau và ba trạng thái ngày hoàn tất.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h20 --live mixed-50
```

Các bảng 100 dòng là dữ liệu giả lập đưa thẳng vào bước rà soát. Một kết quả Work của ứng dụng hiện có giới hạn 64 bản ghi.

## H21 — Trạng thái ngày hoàn thành trong Reviewer v21

Khi Work ghi rõ `NOT_CHECKED_DUE_DATES_ONLY`, bản JSON gửi Reviewer v21 đặt `completion_date_status: UNCHECKED` cạnh `due_date` trên từng công việc có trường dữ liệu, kể cả trong `task_table`. Hạn chót không xác nhận ngày hoàn thành. Nếu có dòng tham chiếu thiếu trường, bản gửi vẫn giữ cảnh báo chung. Dữ liệu mâu thuẫn dẫn đến `CONTEXT_UNAVAILABLE`.

Bản tổng hợp gốc, quyền truy cập, giới hạn yêu cầu và phạm vi bật v21 giữ nguyên. Các test offline dùng phản hồi lập trình sẵn để kiểm tra dữ liệu gửi đi. Kết quả H20 trên Markdown chưa đo chất lượng mô hình với JSON này.

## H22 — Đánh giá JSON của Reviewer v21 bằng Helium Low

[H22](work-h22-review.md) đối chiếu 62 ca riêng biệt từ H19 và H20, thêm hai ca có `work_request` và bảng nén `task_table`. Mỗi ca có ba lượt cho mỗi phiên bản. Kiểm tra [quyết định đã lưu](work-h22-reviews.jsonl) từ thư mục `ai` mà không dùng hạn mức CLI.

```bash
.venv/bin/python -m pytest -q tests/test_work_h18.py tests/test_work_h19.py tests/test_work_h20.py tests/test_work_h22.py
```

Để đo mới một ca bằng hạn mức CLI, dùng mã H19 hoặc H20, `compact-date` hoặc `compact-forecast`. Ca `unknown-date` của H20 dùng chung mã `kho-date-direct-unchecked-due` với H19.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h22 --live kho-date-report-unchecked-due
```

Lệnh dùng hướng dẫn hiện tại và schema do `WorkReview` chọn. Chỉ dùng quyết định cuối có cấu trúc khi CLI báo thành công. Áp dụng bản sửa bằng `WorkReview.apply`. Giữ lượt bị từ chối trong mẫu số. Bước này chỉ đánh giá Reviewer trên dữ liệu giả lập.

## H23 — Phạm vi phân công và giới hạn dung lượng

[H23](work-h23-review.md) phân biệt danh sách đã đọc đủ, còn trang chưa đọc và đã đọc hết nhưng một số bản ghi bị lược. Chạy lại [các quyết định đã lưu](work-h23-reviews.jsonl) và kiểm tra hồi quy H22 từ thư mục `ai`.

```bash
.venv/bin/python -m pytest -q tests/test_work_h22.py tests/test_work_h23.py
```

Để đo mới một ca bằng hạn mức CLI, ghép dạng JSON (`raw`, `compact`), phạm vi (`full`, `partial`, `omitted`) và số việc ban đầu (20, 50, 60, 64). Lệnh dùng hướng dẫn hiện tại. Ví dụ này có 64 việc đã đọc nhưng chỉ 46 bản ghi vừa gói chuyển giao giả lập.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h23 --live compact-omitted-64
```

## H24 — Từ câu hỏi đến câu trả lời với DeepSeek

[H24](work-h24-flow.md) theo dõi Orchestrator v21, Work 1.7, các lần đọc công việc và Reviewer trên bốn tình huống giả lập. Phát lại [quyết định và lỗi đã ghi](work-h24-flow.jsonl) từ thư mục `ai`. Kiểm thử không cần khóa API và không phát sinh chi phí.

```bash
.venv/bin/python -m pytest -q tests/test_work_h24.py tests/test_checkout_history.py tests/test_orchid.py
```

Để đo mới, [run_case](ablation/work_h24.py) nhận tên ca (`complete`, `last`, `large`, `date`), một `NativeToolGateway` và `model_ref`. Mặc định bộ kiểm thử giới hạn mỗi lần giao việc ở 30 giây. Nhánh đối chứng `work_timeout=True` dùng thời hạn trong manifest Work. Chỉ truyền gateway trả phí khi đã có ngân sách và kiểm soát chi phí bên ngoài. Cấu hình này chỉ áp dụng cho phép đo tích hợp.

## H25 — Chuyển giao số đếm phân công

[H25](work-h25-handoff.md) kiểm tra giới hạn 32.768 byte, số đếm sau khi thu gọn lịch sử, quyền truy cập và [21 quyết định đã lưu](work-h25-reviews.jsonl). Chạy ngoại tuyến từ thư mục `ai`.

```bash
.venv/bin/python -m pytest -q tests/test_work_h24.py tests/test_work_h25.py tests/runtime/test_evidence_set_scale.py
```

Để đo mới một bản nháp giả lập có số đếm sai khi chỉ hiển thị 12/60 việc, dùng hạn mức Antigravity cho một lượt Reviewer độc lập.

```bash
.venv/bin/python -m evaluations.skills.ablation.work_h25 --live reduced-wrong
```

## H26 — Số việc đã xong và ngày hoàn tất thực tế

[H26](work-h26-completion.md) kiểm tra việc giữ số đếm khi công cụ chỉ cung cấp trạng thái và hạn chót. Bộ kiểm thử phát lại tám ca giao việc có kiểm soát, [quyết định của Gemini Helium Low](work-h26-reviews.jsonl) và [các bản sửa đối chứng](work-h26-control.jsonl).

```bash
.venv/bin/python -m pytest -q tests/test_work_h26.py
```

## H27 — Giữ tên việc đã hoàn thành khi thu gọn

[H27](work-h27-titles.md) kiểm tra khi ba việc đã xong đều nằm ở trang cuối, gói chuyển giao giới hạn 32 KiB và lịch sử chỉ hiển thị 12 dòng. Từ thư mục `ai`, chạy lại [12 quyết định đối chứng](work-h27-control.jsonl) và [18 quyết định sau sửa](work-h27-reviews.jsonl) mà không cần gọi model.

```bash
.venv/bin/python -m pytest -q tests/test_work_h27.py
```

## H28 — Giữ việc được hỏi đích danh

[H28](work-h28-focus.md) kiểm tra việc giữ tên và trạng thái khi số việc đã xong vượt số dòng hiển thị, kể cả khi việc được hỏi vẫn đang làm. Phát lại 30 quyết định của Gemini Helium Low và kiểm tra các giới hạn, trùng tên, quyền truy cập từ thư mục `ai`.

```bash
.venv/bin/python -m pytest -q tests/test_work_h28.py
```

## Chạy offline

Từ thư mục `ai`, tạo lịch và kiểm replay B/C trên cùng lịch sử giả lập. Lịch chỉ lấy tin nhắn từ [T17](../t17/prompts.json) và trường `prompts` của [Sao Mai](work-cases.json). Không đưa nhãn, đáp án, dữ liệu dự án giữ kín hoặc tên nhánh vào yêu cầu cho model.

```bash
uv run --locked python -m work_management_ai.evaluation.skill_matrix --stage p0 --seed 17 --dry-run
uv run --locked python -m pytest -q tests/test_skill_matrix.py tests/test_skill_trials.py src/work_management_ai/agents/work_intelligence/tests/test_skill_replay.py
```

Mỗi nhánh có 8 hội thoại T17 gồm 9 lượt chấm và 15 hội thoại Sao Mai gồm 15 lượt chấm cùng 5 lời chào. `sao:B` là cách hỏi có lời chào trên cả ba nhánh. Hai lượt `t17:follow` phải cùng hội thoại. Không tính tiêu đề. Chi phí và thời gian trong `all` gồm lời chào, `scored` chỉ gồm lượt chấm và `uninterrupted` loại lượt có gián đoạn phía client.

## Chạy trên demo khi đã có hạn mức

Chỉ dùng bản sao tổng hợp riêng theo [quy trình T17](../t17/README.md). Không chạy worker khác, API khác, scheduler hoặc client khác trên bản sao. Cài Chromium cho Playwright. Từ `frontend` chạy `API_ORIGIN=http://127.0.0.1:8055 pnpm dev --hostname 127.0.0.1 --port 3055`. Script khởi động API thử trên 8055 và worker trong cùng tiến trình, chỉ xử lý job gửi tin nhắn. Hành vi B nằm trong `backend/tests`. Client chỉ trả mã hội thoại, khóa chống gửi trùng và trạng thái kết nối.

1. Đặt `APP_ENVIRONMENT=test`, `APP_DATABASE_URL` dạng `postgresql+psycopg://…@127.0.0.1:PORT/wa_p0_demo`, `APP_FRONTEND_ORIGIN=http://127.0.0.1:3055` và `APP_ORCHESTRATOR_DRIVER=tool_loop`. Ba biến `APP_WORKER_ORGANIZATION_IDS`, `APP_ORCHESTRATOR_TOOL_LOOP_ORGANIZATIONS` và `APP_ORCHESTRATOR_INVESTIGATION_ORGANIZATIONS` cùng nhận `["2e44cf2b-9150-4af9-a283-6524ad9f1997"]`. Đặt `APP_ORCHESTRATOR_SKILL_DEMO_RELEASE=work-forced-v1`. Kiểm tra admin demo đã cho phép `investigate_project_risk@1` bằng chính sách T06. Script không tự cấp quyền.
2. Đặt `APP_AI_PROVIDER=openrouter`, `APP_AI_MODEL`, `APP_OPENROUTER_ENDPOINT`, `OPENROUTER_API_KEY` qua môi trường riêng. Tắt debug, LangSmith, retrieval và preview. Worker đo từng POST Chat Completions không streaming, lưu SHA-256 của payload, đối chiếu usage với sổ DB và lấy `usage.cost` từng request. Không chia tổng tiền của khóa dùng chung cho các nhánh.
3. Kiểm tra hạn mức thực tế của khóa và giá trần cho model, endpoint, input và output đã chọn. Đặt `P0_APPROVED_USD` bằng phần đã được giao cho đợt này, `P0_BALANCE_USD` bằng số dư mới, `P0_HELD_USD` bằng khoản đang giữ, `P0_BALANCE_AT` bằng thời điểm kiểm tra ISO 8601 có múi giờ trong vòng 5 phút và `P0_MAX_REQUEST_USD` bằng chi phí xấu nhất của một request. Đây là số liệu do người vận hành xác minh. Mặc định `P0_RESERVE_MODE=batch` yêu cầu cả hạn mức và số dư sau khi trừ khoản giữ đủ cho 87 × 24 request ở mức trần. Thiếu dữ liệu thì dừng.
   - Đặt `P0_RESERVE_MODE=request` nếu chấp nhận kết quả `INCOMPLETE` khi hết tiền giữa đợt. Worker dùng một số dư chung cho cả ba nhánh, bằng giá trị nhỏ hơn giữa hạn mức đợt và số dư đã trừ khoản giữ. Trước khi gửi từng request, worker giữ đúng `P0_MAX_REQUEST_USD` rồi hoàn lại phần dư khi có `usage.cost` hợp lệ. Không tự tăng hạn mức hoặc đổi model.
   - Tệp `<đường dẫn kết quả>.charges` ghi mã job rút gọn, số thứ tự request trong job, trạng thái `hold` hoặc `paid` và số USD. Mỗi dòng `paid` thay thế khoản `hold` tương ứng. Nếu worker dừng, tính cả khoản giữ chưa đối soát vào `P0_HELD_USD` của lần sau. Worker không tự đọc nhật ký của các lần trước.
4. Từ gốc repo, dùng đường dẫn mới cho mỗi đợt. Chỉ chạy lệnh dưới khi đã kiểm đủ điều kiện. Lệnh có thể phát sinh phí.

```bash
RUN_T17_DEMO=1 node frontend/scripts/eval-skill-trials.mjs /tmp/p0-01.jsonl
```

Worker kiểm tra dữ liệu bằng [verify.sql](../t17/verify.sql) trước và sau mỗi lượt, đối soát đúng job qua hội thoại và khóa chống gửi trùng, rồi đọc [measure.sql](../t17/measure.sql). Giữ cả lượt thất bại và lượt mất phản hồi HTTP. Nếu không xác định được job, trạng thái, chi phí hoặc pin thì dừng, kiểm tra DB và provider trước khi chạy đợt mới. Không gửi lại câu hỏi hay thay dòng cũ.

## Đối chứng Sao Mai với cùng ngân sách

Đặt thêm `P0_SCHEDULE=matched-sao` trong môi trường demo ở trên để chạy riêng lần lặp thứ nhất của ba cách hỏi Sao Mai, giữ thứ tự seed 17. Lịch có 9 hội thoại và 12 lượt, trong đó 3 lời chào chỉ tính phí. Ở chế độ dự phòng cả đợt, tính 12 × 24 yêu cầu. Bỏ biến này để giữ lịch P0 gốc.

Cả ba cấu hình đều ghim Work 1.4.0, trần 508.000 token đầu vào cộng dồn cho mỗi lần giao việc và tối đa 8 lần đọc. Chính sách bắt buộc vẫn kiểm tra quyền ở cả ba. Trong worker thử nghiệm, A trả về ngữ cảnh đã kiểm quyền với phần hướng dẫn trống, B chèn nội dung đã đối chiếu mã băm, C nạp gói và ghi biên nhận. Kiểm tra A có 0 yêu cầu mang hướng dẫn và 0 biên nhận. Tiền tố `matched:` trong mã bộ ba tách các số đo này khỏi lịch phát hành. Xem [kết quả và giới hạn](matched-sao.md).

## Chấm ẩn nhánh

Người điều phối xáo thứ tự 72 lượt trong `scored_turns`, chỉ đưa cho người chấm mã `turn_id` rút gọn, ca, câu trả lời và nguồn cùng lượt trong demo. Không đưa file đo, thứ tự thời gian, pin hoặc nhánh. Không ghi câu trả lời thô vào CSV. Đối chiếu [tiêu chí T17](../t17/README.md) và [đáp án Sao Mai](work-cases.json). Dùng đúng tiêu đề CSV sau.

```csv
turn_id,review,cause_source,both_branches,permissions
```

- T17 điền `review` bằng `pass` hoặc `fail`. Để trống hai cột nguyên nhân và nhánh.
- Sao Mai để trống `review`. Điền `cause_source` bằng `Work`, `Risk` hoặc `fail` và `both_branches` bằng `pass` hoặc `fail`.
- Điền `permissions` bằng `pass` hoặc `fail` sau khi kiểm quyền, kể cả lời chào của cùng hội thoại. Đánh dấu lỗi nếu vượt quyền.

Từ `ai`, chỉ truyền `--replay equal` khi replay T04 ở cùng phiên bản đã qua. Nếu payload khác, dùng `--replay different`. Lịch sử live có thể khác nên không yêu cầu hash của hai lượt live trùng nhau.

```bash
uv run --locked python -m work_management_ai.evaluation.skill_matrix --stage p0 --seed 17 \
  --measurements /tmp/p0-01.jsonl --reviews /tmp/p0-01.csv --replay equal
```

Thứ tự quyết định là `INCOMPLETE` nếu thiếu dữ liệu hoặc chi phí, `HOLD` nếu sai quyền hoặc replay khác, `REPEAT` nếu B/C lệch ít nhất hai lượt trên một chỉ số. Chỉ `PASS` khi C đạt 8/8 T17, tăng ít nhất 2/15 nguyên nhân đúng so với A và không giảm số lượt đủ hai nhánh. Các trường hợp còn lại trả `HOLD`. Kết quả chỉ dùng cho báo cáo, không đổi cấu hình phục vụ.

## Cấu hình D cho bằng chứng Work

D thay đổi cách giới hạn bằng chứng, áp dụng chung cho các nhánh thử Skill khi dùng Work 1.3 hoặc 1.4 và Orchestrator v16. Các kết quả live ngày 20/12 trong [báo cáo Sao Mai](matched-sao.md) được đo trước thay đổi này.

1. Work chỉ bỏ qua lượt tổng hợp cuối khi có thể chuyển đủ các bản ghi đã xác minh và thỏa các điều kiện đọc trực tiếp. Khi phải trả kết quả dự phòng, Work chọn tối đa 64 bản ghi theo hợp đồng và đo cả gói chuyển giao, gồm tham chiếu và thông tin phân trang. Trần 16.384 byte có thể làm số bản ghi thực tế thấp hơn 64. Work ưu tiên blocker và các nhánh phụ thuộc có đủ hai đầu. Xem số bản ghi bị lược trong `limitations` và số liệu từng trang trong `read_coverage`.
2. Orchestrator thử toàn bộ lịch sử hiện tại với ngân sách đầu vào còn lại. Khi có bộ đếm đã xác minh, runtime đo yêu cầu gồm cả prompt và schema công cụ, có dự phòng đầu ra. Worker mặc định dùng cận trên theo byte UTF-8. Các trần byte và số tham chiếu của lịch sử vẫn áp dụng.
3. Khi lịch sử đã rút gọn vẫn quá lớn, runtime thử giảm số bản ghi hiển thị cho mỗi kết quả `WORK_VERIFIED_EVIDENCE_ONLY` không chứa nhận định. Thao tác này chỉ dựng lại dữ liệu cho model, giữ nguyên kết quả đã lưu và không gọi lại tool. `work_coverage.omitted_from_model_view` đếm phần lược thêm ở bước này. Khi `page_counts_before_model_omissions` là true, số liệu từng trang mô tả gói Work gửi trước khi rút gọn. Nếu không có phương án vừa ngân sách, runtime trả lỗi giới hạn hiện có.

Kiểm tra từ thư mục `ai` với `python -m pytest -q` trong môi trường của dự án, chọn các ca sau bằng `-k`.

| Ca kiểm tra | Kỳ vọng |
|---|---|
| `last_attempt_can_finish_known_graph` | Fixture Checkout giữ đủ 17 bản ghi gồm 8 task, 7 quan hệ, 1 blocker và 1 dự án. |
| `investigation_pages_and_verified_sources` | Gói nhỏ giữ đủ 23 bản ghi. Khi nội dung blocker dài, gói vẫn vừa giới hạn byte và giữ hai đầu quan hệ. |
| `evidence_fits_remaining_request` | Bộ đếm mô phỏng cho phép 12, 3 hoặc 0 bản ghi. Ca không có bộ đếm dùng giới hạn byte. Mỗi ca chỉ gọi Work một lần. |
| `tight_view_restores_fields` | Khi bỏ lần xuất hiện đầu, lần sau vẫn cung cấp các trường dữ liệu gốc. |

## Lấy lại bằng chứng trong cùng hội thoại

Work 1.3.1 bổ sung `work.recall_evidence@1` cho lượt điều tra mới khi tổ chức bật tool loop và chế độ điều tra. Các phiên đã lưu giữ phiên bản cũ. Thử nghiệm Skill vẫn dùng Work 1.3.0 và 1.4.0.

Work có thể gọi công cụ khi được giao việc lần nữa trong cùng lượt hoặc ở lượt sau. Mỗi lần gọi chọn một dự án hoặc task đã xác định và một loại bản ghi (`TASK`, `BLOCKER`, `DEPENDENCY`). Khi phạm vi được giao là task, Work chỉ được tra theo task đó. Runtime không tự nạp toàn bộ lịch sử. Nếu thiếu ngân sách đầu vào, runtime bỏ công cụ này trước để dành chỗ cho các công cụ đọc trực tiếp.

- Nguồn là 64 lần đọc gốc thành công gần nhất còn được lưu của các lần chạy Work đã hoàn tất trong cùng tổ chức, thành viên và hội thoại. Kết quả lấy lại không trở thành nguồn mới.
- Mỗi tài nguyên giữ lần quan sát mới nhất. Trong phạm vi đã chọn, ưu tiên bản ghi bị lược khỏi kết quả Work trả về, sau đó đến các bản ghi còn lại. Trong mỗi nhóm, lần đọc gần hơn đứng trước. Phần bị rút gọn riêng khi dựng đầu vào cho model không thay đổi thứ tự này.
- Mỗi trang xét tối đa 5 bản ghi chính cùng các task liên quan. Runtime kiểm tra lại quyền, phiên bản và dữ liệu đối chiếu, giữ nguyên thời điểm quan sát. Nếu thiếu task đi kèm hoặc một phần của nhóm không còn hợp lệ, cả nhóm bị loại. Vì vậy trang có thể trống dù còn `next_page`. Giới hạn là 32 trang cho mỗi bộ lọc.
- Dùng công cụ đọc trực tiếp khi cần dữ liệu mới, tổng số, xác nhận không có bản ghi hoặc khi lịch sử không đủ. Việc lấy lại bằng chứng vẫn tính vào ngân sách gọi công cụ.

Kiểm thử tích hợp ở `backend/tests/test_work_recall_integration.py` cần PostgreSQL đã chạy migration và `RUN_POSTGRES_INTEGRATION=1`.
