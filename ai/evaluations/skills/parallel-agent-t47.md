# T47 · Giữ ngữ cảnh giao việc và bằng chứng Risk khi rà soát câu trả lời

**Luna đạt 7/10, tăng một lượt so với [T46](parallel-agent-t46.md) và còn thiếu hai lượt để đạt mục tiêu 9/10. Terra giữ mức 10/10.** Cả 20 lượt đều có câu trả lời. Luna trả lời đúng một trong hai câu hỏi tiếp nối về trễ năm ngày, nhưng cả hai lần đều diễn giải sai việc ẩn điểm rủi ro cũ.

## Kết quả hai vòng

| Ca | Luna vòng 1 | Luna vòng 2 | Terra vòng 1 | Terra vòng 2 |
|---|---|---|---|---|
| 1 · So sánh tiến độ | Đạt | Đạt | Đạt | Đạt |
| 2 · Rủi ro sandbox | Một phần | Một phần | Đạt | Đạt |
| 3 · Rà soát Sao Mai Checkout | Đạt | Đạt | Đạt | Đạt |
| 4 · Trễ thêm 5 ngày | Không đạt | Đạt | Đạt | Đạt |
| 5 · Dự án không tìm thấy | Đạt | Đạt | Đạt | Đạt |

| Bản và model | Đạt / một phần / không đạt | Trung vị mỗi lượt | Yêu cầu model | Token vào / ra | Credit ước tính cho 10 lượt |
|---|---|---:|---:|---:|---:|
| T46 Luna | 6 / 2 / 2 | 110,836 s | 78 | 565.121 / 18.162 | 1,6398275 |
| T47 Luna | 7 / 2 / 1 | 74,353 s | 76 | 538.949 / 16.835 | 1,5578100 |
| T46 Terra | 10 / 0 / 0 | 73,753 s | 66 | 492.518 / 16.397 | 14,3625750 |
| T47 Terra | 10 / 0 / 0 | 65,428 s | 66 | 483.515 / 15.925 | 14,0785000 |

So với T46, Luna có thêm một lượt đạt ở ca 3 và một ở ca 4, mất một ở ca 2. Không ghi nhận lại `DELEGATION_CONTEXT_DENIED` hay lượt kết thúc với `MODEL_INVALID_OUTPUT`. Hai vòng trên cùng bộ câu hỏi chưa đủ để kết luận đã loại bỏ các lỗi này hoặc cải thiện ổn định tốc độ và chất lượng.

### Các quyết định chấm điểm

- **Ca 2, Luna `0a5cd2a8` và `937ba727`.** Cả hai lượt xác định được đánh giá đã cũ do bối cảnh thay đổi, nêu đủ sáu việc có thể chịu ảnh hưởng và đề xuất cách xử lý. Cả hai lại nói bản ghi không có điểm và giải thích. Bản ghi demo gần nhất có cả hai trường. [Chính sách Risk](../../../backend/app/modules/risk/domain/assessments.py) ẩn chúng khi trả về trạng thái `STALE`. Chỉ có thể kết luận chưa thấy điểm hiện hành. Terra phân biệt đúng ở cả hai vòng.
- **Ca 4, Luna `227da4d4`.** Lần tìm theo tên tiếng Anh trả `NOT_FOUND`. Tìm lại theo “sandbox” trong cùng dự án trả đúng một việc. Work đọc hết hai trang xuôi với 5 và 2 cạnh. Khi [kiểm tra toàn bộ nguồn](../../src/work_management_ai/agents/work_intelligence/tool_loop.py), [lần tìm trượt](../../src/work_management_ai/agents/work_intelligence/contracts.py) vẫn tạo lỗi. Bộ xác minh ghi `WORK_SOURCE_NOT_FOUND` và `WORK_SEARCH_TASKS`. Work dừng với `WORK_EVIDENCE_INCOMPLETE`. Câu trả lời nêu giới hạn nhưng thiếu danh sách việc bị ảnh hưởng.
- **Ca 4, Luna `672f41ef`.** Lượt đọc lại thu được 10 trong 11 quan hệ của dự án. Câu trả lời giới hạn kết luận trong phạm vi đã kiểm tra, xác định đúng callback trực tiếp và năm việc gián tiếp, giữ mức trễ năm ngày ở dạng giả định.
- **Ca 4, Terra `099cb8e1`.** Terra lưu ý dữ liệu chưa xác định ưu tiên số một. Đây là đề xuất ở lượt trước. Terra vẫn kiểm tra đúng việc sandbox, đọc lại 11 quan hệ, phân loại đúng cả sáu việc và nêu rõ giới hạn dự báo.

### Phương pháp

Ngày 01/01/2027, chạy [năm ca theo tiêu chí T46](parallel-agent-t46.md#phương-pháp) hai lần cho mỗi model. Chấm thủ công câu trả lời công bố theo dữ liệu demo, chỉ tính đạt hoàn toàn vào tỷ lệ. Ca 4 tiếp tục hội thoại của ca 3. Thứ tự của Luna là 12345 và 34215, của Terra là 23415 và 13425.

Dùng API ASGI và worker thật trên mã T47 sau commit `44bff9d`, Orchestrator v24, Work 1.7.0 và [Codex Proxy](parallel-agent-t45.md) với UUID riêng cho từng yêu cầu, mức suy luận low. Mỗi tổ hợp vòng và model dùng bản sao PostgreSQL và namespace Redis riêng. Dấu vân tay của dự án, công việc, quan hệ phụ thuộc, trở ngại và đánh giá rủi ro khớp nhau trên bốn bản sao và giữ nguyên sau từng lượt.

[20 biên nhận](parallel-agent-t47.jsonl) ghi nhận 142 phản hồi HTTP 200, khớp toàn bộ token đã quyết toán, không còn khoản giữ mở. Loại yêu cầu kiểm tra kết nối trước khi đo. Credit ước tính theo [T43](parallel-agent-t43.md), proxy không báo số tiền thực trừ. Thời gian tính đến khi worker hoàn tất, gồm cả chờ. Tổng thời gian chờ gửi của Luna và Terra lần lượt là 67,158 và 63,168 giây. Các yêu cầu có thể chồng lấn. T47 cho phép tối đa ba yêu cầu đồng thời ngay từ đầu, T46 có giai đoạn giới hạn hai.

## Phạm vi

[T46](parallel-agent-t46.md) ghi nhận ba lỗi của Luna ở ca Sandbox và câu hỏi tiếp theo về Sao Mai Checkout. [Biên nhận](parallel-agent-t46.jsonl) đã lược bỏ tham số giao việc, kết quả chi tiết của từng lượt đọc và nội dung quyết định bị từ chối. T47 tái hiện các đường lỗi bằng dữ liệu giả lập. Chưa đủ bằng chứng để quy từng lượt cũ về một nguyên nhân cụ thể.

| Lượt T46 | Lỗi tái hiện trước khi sửa | Kết quả kiểm thử sau khi sửa |
|---|---|---|
| `131c6402` | Work từ chối cả nhóm khi một tham chiếu thuộc lượt trước và một tham chiếu vừa được khám phá. | Kiểm tra lại cả nhóm trước khi giao việc, giữ nguyên cả hai thứ tự. Từ chối ID tài nguyên, ID lạ và quyền đã bị thu hồi. |
| `2cfae6e4` | Khi model hết thời gian hoặc hai lần gọi sai cấu trúc, một dòng Risk khiến Work bỏ cả đồ thị. Khi chỉ đủ chỗ cho 22 dòng, bộ rút gọn có thể bỏ Risk. | Với đủ chỗ, Orchestrator nhận 11 cạnh, một việc trực tiếp, năm việc gián tiếp và trạng thái `STALE` kèm giới hạn, không có điểm cũ. Khi thu gọn, giữ Risk với việc tương ứng và báo phần thiếu. |
| `4d693dcc` | JSON lỗi hoặc sai trường kết thúc rà soát ngay. Khi trích dẫn sai, hướng dẫn yêu cầu dùng hàm không có trên Codex Proxy. Hai nhãn lỗi cho cùng một thay đổi có thể bị coi là chồng lấn. | Qua SDK với HTTP giả lập, ba ca JSON hỏng, sai trường và trích dẫn sai đều nhận được quyết định hợp lệ ở lần sửa duy nhất. Hai sửa đổi trùng nguồn, trích dẫn và nội dung chỉ áp dụng một lần. |

## Giới hạn và kiểm soát

- [Giao việc](../../src/work_management_ai/runtime/delegation.py) chỉ ghép các tham chiếu được phép của Work. Lịch sử vẫn chỉ cung cấp mục tiêu đọc có phiên bản, xác định duy nhất từ lượt gần nhất. Chính sách của Risk, các thao tác ghi và bộ bằng chứng giữ nguyên.
- [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) chỉ phục hồi đồ thị kèm Risk khi có yêu cầu phân tích đường đi, các lượt đọc đã kết thúc và từng đánh giá gắn với công việc đúng phiên bản. Xác minh lại bằng dấu vân tay trong thời gian và ngân sách còn lại. Dấu vân tay thay đổi làm dừng công bố. Lượt đọc bị từ chối không được tự động gọi lại. Kết quả dự phòng ghi `WORK_RISK_INCOMPLETE` nếu còn thiếu đánh giá đã yêu cầu.
- [Rà soát](../../src/work_management_ai/agents/orchestrator/runner.py) dùng lại bản nháp, bằng chứng và lược đồ ban đầu. Lần sửa dùng ngân sách hiện có, không mở lại công cụ nghiệp vụ. Phản hồi lỗi lược đồ chỉ chứa đường dẫn trường và mã quy tắc. Nguồn lạ, sửa đổi mâu thuẫn, quyết định vẫn sai hoặc bản sửa không thay đổi sau lỗi chỉnh sửa đều bị chặn. [Bộ phát lại T42](ablation/parallel_t42.py) giữ nguyên câu hướng dẫn lịch sử để đối chiếu mã băm.

## Kiểm tra ngoại tuyến

Chạy trong thư mục `ai`. Các ca Codex Proxy thay đường truyền HTTP bằng phản hồi cục bộ.

```bash
uv run --locked pytest -q -m "not live_provider" \
  tests/runtime/test_delegate_agent_v2.py tests/runtime/test_evidence_sets.py \
  tests/test_work_live.py tests/test_parallel_t{4,28,34,36,42,46}.py \
  tests/test_work_review.py tests/test_openai_tool_gateway.py tests/test_codex_proxy.py \
  src/work_management_ai/agents/orchestrator/tests/ src/work_management_ai/agents/work_intelligence/tests/
make lint format-check typecheck
make test
```

Trước khi bổ sung biên nhận T47, 1.012 ca tập trung và 1.994 ca còn lại đều đạt. Tổng 3.006 ca khớp danh sách thu thập của pytest. Loại 17 ca có nhãn `live_provider`. Ruff, kiểm tra định dạng và Pyright đều qua. Không chạy lại các cổng đánh giá Core MVP dùng PostgreSQL trong T47.

Sau khi đo, chạy `uv run --locked pytest -q tests/test_parallel_t46.py` để kiểm tra riêng 48 biên nhận T46 và 20 biên nhận T47. Hai ca kiểm tra cấu trúc thí nghiệm, hội thoại tiếp nối, trạng thái công bố và số liệu sử dụng. Điểm nội dung được chấm thủ công.
