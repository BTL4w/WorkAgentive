# Sao Mai Checkout · T0 · Đối chứng HISTORY_LIMIT

Ngày 21/12/2026, checkout chính `main` tại `44e39cc`. Orchestrator 2.0.0,
prompt `orchestrator-tool-loop.v16`, Work 1.5.0, Risk 1.2.0.

**Ca 5 và cả hai biến thể ca 8 dừng trước khi gửi request tổng hợp.**
Worker đã có các nguồn cần kiểm tra trong lịch sử của lượt hiện tại.
Sau khi rút gọn kết quả tìm dự án, lịch sử vẫn lớn hơn phần ngân sách
còn lại. T0 giữ nguyên hành vi này để làm mốc so sánh cho bản sửa.

## Kết quả trên worker thử nghiệm

Mỗi ca mở hội thoại mới, không có lượt cũ hoặc yêu cầu sửa đầu ra.
Worker dùng PostgreSQL riêng, chế độ tool loop và investigation, vai trò
manager, tiếng Việt, tắt Retrieve. Gateway và backend tìm dự án, Work,
Risk dùng dữ liệu tổng hợp có kiểu. Worker thực hiện kiểm tra phạm vi,
ghi nhật ký, công bố kết quả và đọc lại qua `get_conversation`.
Ca 5 và 8 lưu `HISTORY_LIMIT` với mã run `ORCHESTRATOR_MANUAL_FALLBACK`.
Hai đối chứng lưu đúng một câu trả lời sau khi request cuối nhận được
kết quả Work. Stub không đánh giá chất lượng câu trả lời của model hay
việc specialist chọn công cụ.

Các cột dung lượng tính bằng byte UTF-8 của biểu diễn gửi model.
Cột cuối đếm request Orchestrator thực sự gửi cho gateway, gồm cả
request tổng hợp nếu có. Ref gộp payload và evidence trước rút gọn.

| Ca | Work | Risk riêng | Item / ref | Ban đầu | Lần thử cuối | Trần hiệu lực | Dư / thiếu | Request |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Work 23 | 18.798 | — | 5 / 29 | 23.947 | 23.947 | 26.013 | +2.066 | 3 |
| Work 23 UTF-8 | 20.598 | — | 5 / 29 | 25.747 | 25.747 | 26.013 | +266 | 3 |
| 5 · ba điểm trong Work | 27.642 | — | 5 / 30 | 31.995 | 30.486 | 26.013 | −4.473 | 2 |
| 8 · Work 23 + Risk | 18.798 | 10.594 | 7 / 32 | 35.682 | 34.173 | 26.014 | −8.159 | 3 |
| 8 · Work 24 + Risk | 19.253 | 10.594 | 7 / 33 | 36.137 | 34.628 | 26.014 | −8.614 | 3 |

Trong nhánh không dùng bộ đếm token, runner sử dụng giá trị
`input_tokens` 48.000 làm ngân sách byte bảo thủ. Schema chiếm 7.472,
phần dự phòng cố định 512 và prompt dự trù 14.003 byte (14.002 ở ca 8).
Ví dụ ca 5 còn 48.000 − 7.472 − 512 − 14.003 = 26.013 byte.
Phép đo không cho biết số token thực tế của provider. Các ca đều dưới
trần riêng 48 item, 64 ref và 48.000 byte lịch sử. Mỗi lần thất bại,
rút gọn tìm dự án tiết kiệm 1.509 byte. Work trả
`WORK_INVESTIGATION_VERIFIED`, ngoài phạm vi rút gọn của
`WorkEvidenceProjection.reduce` ở phiên bản này.

Runner độc lập có danh sách specialist ngắn hơn và schema khác.
Prompt dự trù 13.158 hoặc 13.157 byte, schema 6.717 byte, còn 27.613
hoặc 27.614 byte. Cả năm kết quả khớp worker dù có thêm 1.600 byte.

## Đối chiếu nhật ký UI

Đọc lại các sự kiện đã lưu và dựng biểu diễn model bằng code tại mốc
đối chứng. Chỉ số sau rút gọn dưới đây được tính lại bằng cách thay cặp
tìm dự án bằng quan sát rút gọn. Không suy ra trần chính xác của từng
request live từ cấu hình worker thử nghiệm.

| Ca và mã lượt | Work | Risk riêng | Lịch sử ban đầu | Sau rút gọn | Kết quả UI |
|---|---:|---:|---:|---:|---|
| 1 · `252d7356` | 18.803 | — | 22.713 | — | Có câu trả lời |
| 4 · `51779254` | 18.794 | — | 23.069 | — | Có câu trả lời |
| 6 · `9c0e5a31` | 19.252 | — | 23.836 | — | Có câu trả lời |
| 5 · `2c7bb600` | 27.887 | — | 32.287 | 30.792 | HISTORY_LIMIT |
| 8 · `a02377ce` | 18.794 | 10.481 | 35.539 | 34.044 | HISTORY_LIMIT |
| 8 · `4807ad88` | 19.252 | 10.481 | 36.176 | 34.681 | HISTORY_LIMIT |
| 8 · `4e2be74a` | 19.252 | 10.481 | 35.447 | 33.952 | HISTORY_LIMIT |

Fixture dùng đồ thị tổng hợp trong `evaluations/skills/ablation/work_live.py`,
10 việc và 11 cạnh vào ngày 21/12. Ca 5 có ba nguồn RISK_CONTEXT riêng
ở trạng thái READY, cùng điểm 72 cho sandbox, callback và kiểm thử đầu cuối.
Lần đọc Risk bị từ chối ở lượt khác thuộc phạm vi kiểm thử riêng.
Ca 8 có hai blocker, tùy chọn thêm một bản ghi dự án và kết quả Risk
`STORED_RATIONALE_FALLBACK` lặp lại bằng chứng trong phần giải thích.
Đối chứng UTF-8 đổi 90 ký tự một byte trong mỗi mô tả việc thành 90 ký tự
ba byte, tăng tổng cộng 1.800 byte và giữ nguyên số dòng.

## Chạy lại

Chạy từ gốc repo. Cấu hình `APP_DATABASE_URL` trỏ tới PostgreSQL thử riêng
đã chạy migration trước khi chạy nhóm backend. Tùy chọn `-s` in các số đo.

```bash
(cd ai && uv run --locked python -m pytest -qs tests/test_checkout_history.py)
(cd backend && RUN_POSTGRES_INTEGRATION=1 uv run --locked python -m pytest -qs \
  tests/test_orchestrator_tool_loop_worker_integration.py -k checkout_history)
```

Khi sửa phần tổng hợp, đổi kỳ vọng của các ca đang dừng để kiểm tra
bằng chứng trong request cuối và kết quả đã công bố. Giữ nguyên dữ liệu
đối chứng và các giới hạn khi so sánh.

## T1 · Chẩn đoán lần kiểm tra cuối

Đọc `agent_runs.usage.history_projection` của Orchestrator gốc theo tổ chức
và mã lượt. Khóa của bản ghi là ID root đã có của lượt. Worker chỉ cập nhật
root đang chạy. Kết quả công khai, journal và checkpoint không chứa trường
chẩn đoán. Lượt cũ có thể thiếu trường này. Khi đọc lại kết quả đã công bố,
worker giữ nguyên số đo cũ và không chạy lại model để tạo số đo mới.

| Trường | Cách đọc |
|---|---|
| `stage`, `status` | `scan` kiểm tra số event, `validate` kiểm tra dữ liệu, `current` là lượt hiện tại, `prior` là kiểm tra lịch sử trước, `dispatch` là lần kiểm tra token ngay trước khi gọi model. Status mô tả bước dựng request. |
| `records`, `limits` | Số event trước lọc và giới hạn lần lượt cho event, item, reference, byte. |
| `current`, `prior` | Số item, payload ref, evidence ref và byte của ứng viên đã chọn hoặc lần thử cuối bị từ chối. Cộng hai loại ref khi đối chiếu với `max_references`. Ở bước `preflight`, chỉ có cận dưới trước khi đọc thêm nguồn. |
| `reasons` | Tất cả điều kiện đã đo và vượt trần. Hai điều kiện cùng vượt vẫn được ghi riêng. Khi cấu trúc đã vượt trần, runtime bỏ qua bộ đếm token. |
| `compacted_calls`, `omitted_evidence`, `omitted_prior_turns`, `prior_gaps` | Số lần gọi đã rút gọn, số nguồn và lượt trước bị lược cùng mã nguyên nhân. Lượt hiện tại vẫn có thể `READY`. |
| `method=byte_bound` | `budget_bytes` trừ `prompt_bytes`, `schema_bytes`, `repair_bytes` và `framing_bytes` cho ra `input_limit_bytes` (tối thiểu 0). `effective_limit_bytes` còn chịu trần byte riêng của lịch sử. |
| `method=token_counter` | `capacity` ghi số token đầu vào, trần request, ngân sách run nếu có và trần hiệu lực. `dispatch` lưu phép đo lại trước khi gọi model. `run_tokens` vượt riêng dẫn đến `BUDGET_EXHAUSTED`. Nếu cả trần request và run đều vượt, mã công khai vẫn là `HISTORY_LIMIT`. |
| `work_bytes`, `risk_bytes` | Byte các kết quả ủy quyền trong phần lịch sử hiện tại sau rút gọn. Điểm Risk nằm trong Work được tính một lần vào Work. |

Trường chưa đo được bỏ trống. Bản ghi chỉ chứa số, cờ và nhãn định sẵn.
Không cần xem nội dung hội thoại để xác định nguyên nhân.

Trong cả ba fixture lỗi, `current.reasons` chỉ có `input_bytes`. Với
Work 24 + Risk, worker đã quét 16 event. Sau khi rút gọn một lần tìm dự án,
còn 6 item, 5 payload ref và 26 evidence ref. Lịch sử 34.628 byte vượt
trần hiệu lực 26.014 byte. Chưa có phép đo token provider cho lượt này.

Trước T1, nếu worker bị ngắt ngay trước khi ghi thông báo lỗi, khoảng thực
thi đã đóng khiến lần nhận lại job trả `BUDGET_EXHAUSTED`. Với lỗi dựng
lịch sử, worker nay đóng khoảng thực thi cùng giao dịch ghi root, tin nhắn
và trạng thái lượt. Test ngắt trước commit xác minh giao dịch rollback rồi
worker mới dựng lại từ các sự kiện đã ghi trong thời gian còn hiệu lực.
Test ngắt sau commit xác minh lần nhận lại job giữ nguyên kết quả. Cả hai
đối chiếu fingerprint và số lần gọi gateway. Quy tắc hết hạn, kiểm tra
quyền và ngân sách của run vẫn áp dụng.

## T2 · Đo request trên worker

Dùng cùng fixture và PostgreSQL như T1. Đặt `APP_AI_DEEPSEEK_ASSETS` tới
thư mục chứa hai tệp [đúng bản T10](../t17/T10.md) rồi chạy lại
`test_checkout_history_publication`. Ba trường hợp đo token được bỏ qua
nếu không tìm thấy tokenizer. SDK dựng request thật. Test chặn HTTP, đếm lại
model, messages và tools trên payload và trả usage giả lập bằng số đếm đó.

| Fixture | Chặn theo byte | Token đầu vào ở lần tổng hợp trong một lần chạy | Số request gồm tổng hợp |
|---|---|---:|---:|
| Ca 5, ba điểm Risk | HISTORY_LIMIT | 17.065 | 3 |
| Ca 8, Work 23 + Risk | HISTORY_LIMIT | 18.394 | 4 |
| Ca 8, Work 24 + Risk | HISTORY_LIMIT | 18.537 | 4 |

Cả ba lượt đo đều xuất bản câu trả lời giả lập và giữ nguyên bằng chứng.
Số token có thể thay đổi theo ID sinh trong test. Kiểm tra so sánh số đo
trước khi gửi với payload của chính lượt đó. Chưa đánh giá chất lượng trả lời
hoặc độ lệch token trên provider thật trong đợt này.

Trần lịch sử 48.000 byte vẫn áp dụng. Trần đầu vào là giá trị nhỏ nhất giữa
48.000 token, ngân sách đầu vào còn lại nếu có và cửa sổ trừ 8.192 token
dự phòng output cùng 512 token sai số. Nếu mất usage, đổi model hoặc lệch
quá 512 token, các request tiếp theo trong lần thực thi trở về cách tính
theo byte. Mỗi lần thực thi có trạng thái bộ đếm riêng.

## T2.1 · Chọn bộ đếm tại Model Gateway

Backend kiểm tra phạm vi v16 và đối chiếu provider, model đã ghim với
cấu hình của worker. `ChatCompletionsToolGateway.request_budget` kiểm tra
tuyến thực tế, cửa sổ và tệp tokenizer trước khi cấp bộ đếm riêng cho
lần thực thi. Bộ đếm kiểm tra lại định dạng từng request trước khi đo.
Thông số đã kiểm chuẩn nằm trong `model_gateway/deepseek_counter.py`.
Khi thêm tuyến mới, cần kiểm chuẩn payload và sai số tại gateway.
Chỉ thêm kích thước cửa sổ trong cấu hình vẫn dùng giới hạn byte.

Bài thử [lịch sử dài S3](../t17/long_history.py) dùng cùng phương thức
của gateway cho nhánh đo token. Cả hai nhánh dùng manifest v2 đóng gói
với policy `native_tool_calling`. Manifest mặc định của bộ thử dùng
`primary_orchestrator`, nằm ngoài phạm vi kiểm chuẩn. Trong lần chạy
offline T2.1, nhánh byte giữ 6 message và mất mã ở đầu hội thoại.
Nhánh token giữ 8 message, gồm cả mã đó. Số token lần lượt là 12.189
và 18.354. Thay đổi manifest ảnh hưởng kích thước prompt, nên chỉ so
sánh hai nhánh trong cùng lần chạy.

## T3 · Thu gọn khi tổng hợp Work và Risk

Đo trên bản sửa từ `3aab804`, cùng cấu hình v16 và dữ liệu T0, ngày
21/12/2026 theo giờ Việt Nam. Chạy lại bằng các lệnh ở trên. Bảng ghi
byte UTF-8 trên worker PostgreSQL dùng gateway giả lập theo giới hạn byte.
Cột T0 và T3 đo lịch sử sau lần thử cuối của từng phiên bản.

| Ca | Lịch sử T0 | Lịch sử T3 | Trần | Dư | Số dòng bằng chứng bị lược | Request T3 |
|---|---:|---:|---:|---:|---:|---:|
| Work 23 | 23.947 | 23.947 | 26.013 | 2.066 | 0 | 3 |
| Work 23 UTF-8 | 25.747 | 25.747 | 26.013 | 266 | 0 | 3 |
| 5 · ba điểm Risk | 30.486 | 24.118 | 26.013 | 1.895 | 0 | 3 |
| 8 · Work 23 + Risk | 34.173 | 24.426 | 26.014 | 1.588 | 0 | 4 |
| 8 · Work 24 + Risk | 34.628 | 24.774 | 26.014 | 1.240 | 0 | 4 |

Trước T3, bộ chọn dòng chỉ áp dụng cho `WORK_VERIFIED_EVIDENCE_ONLY`
với câu hỏi dạng `EVIDENCE`. Cả ba ca lỗi trả `WORK_INVESTIGATION_VERIFIED`.
Ở T3, sau khi thu gọn lượt tìm dự án mà vẫn vượt trần, runtime thử giữ
tất cả bản ghi. Work dùng chung mốc quan sát khi trùng hoàn toàn, bỏ ID
có thể dựng lại và một số bảng tính sẵn từ cạnh trực tiếp. Mỗi cạnh giữ
ID của cả hai đầu. Ca 5 giảm riêng phần Work từ 27.642 xuống 21.274 byte.
Ở ca 8, Work 23 giảm từ 18.798 xuống 12.552 byte. Risk giảm từ 10.594
xuống 7.093 byte nhờ loại bản sao reference và phần diễn giải trùng khớp
với quan sát, giới hạn và đề xuất gốc. Nếu nội dung diễn giải khác hoặc
có assertion, giữ nguyên diễn giải. Các số đo này phụ thuộc mức độ trùng
lặp của dữ liệu thử.

Nếu vẫn vượt trần, runtime chỉ xét lược dòng trong dữ liệu đã xác minh,
không có claim và có reference khớp từng dòng. Giữ các đích đã ghim,
blocker cùng việc, điểm Risk cùng phiên bản việc và các đầu mút của cạnh
được giữ. Khi có dòng bị lược, `work_coverage.scope` là `PARTIAL`.
Số việc chỉ tính trên phần hiện ra. Bộ lọc và con trỏ trang vẫn còn.
Vì không có ánh xạ từ dòng về từng trang, bỏ các bộ đếm trang dễ gây
hiểu nhầm và phần tổng hợp đường đi. Work có thể dùng lại
`work.recall_evidence` khi được giao đúng phạm vi và còn quyền, ngân sách.
Quá trình thử mức thu gọn chỉ dùng dữ liệu đã nạp. Kiểm tra lại quyền
vẫn bao gồm cả reference bị lược.

Hai đối chứng thêm 3.900 ký tự ba byte vào yêu cầu giữ nguyên trần.
Ca 5 còn 27.996 byte, ca 8 với Work 24 còn 28.114 byte. Cả hai dừng
ở `input_bytes`, giữ `HISTORY_LIMIT` qua lần nhận lại job và không gửi
request tổng hợp. Giao diện gợi ý chọn một mốc hoặc nhóm công việc.
Ba ca đo token dùng SDK với HTTP giả lập vẫn giữ đủ nguồn. Chưa đo chất
lượng báo cáo, chi phí hay độ trễ với model live.
