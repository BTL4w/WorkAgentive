# Kế hoạch triển khai ngân sách ngữ cảnh động cho Orchestrator

25/12/2026 · Đề xuất triển khai trên `main` · Mốc mã nguồn `6710638` · Đã thực hiện [A](dynamic-context-baseline.md), [B](dynamic-context-calibration.md) và [D](dynamic-context-projection.md). 1214 chỉ đo quan sát. [Phục hồi F](dynamic-context-recovery.md) đã kiểm thử trong môi trường cách ly, mặc định tắt.

**Mục tiêu** là để Orchestrator tự quyết định khi nào đã đủ căn cứ, khi nào cần đọc sâu, giao chuyên gia, hỏi lại hoặc trả lời có giới hạn. Runtime tính dung lượng thực tế của từng request, bảo vệ nguồn và thực thi ngân sách. Bắt đầu với báo cáo Work + Risk vì đã có hai lượt mất bằng chứng có thể tái hiện. Cơ chế tính dung lượng dùng chung, cách diễn giải dữ liệu thuộc từng chuyên gia.

**Việc đầu tiên** là đo hai lần chiếu cuối trên cùng dữ liệu với và không có bộ đếm token đáng tin cậy. Nếu bản đầy đủ vừa, gửi nguyên bản. Chỉ tối ưu biểu diễn hoặc thêm khả năng đọc lại khi đối chứng cho thấy còn thiếu dữ liệu. Giữ v17 trong nhóm thử nghiệm cho đến khi kiểm tra lại câu trả lời live.

**Phạm vi triển khai đầu tiên** · Làm A trước, sau đó kiểm tra B + C và D độc lập. Nếu đo token chính xác giữ đủ dữ liệu, bỏ qua nén cho request đó. Nếu tuyến chưa thể hiệu chuẩn, dùng kết quả D trên cận an toàn. Chỉ mở E khi cả hai cách vẫn để lại khoảng trống quan trọng. Kiểm tra khôi phục và quay lui ở F áp dụng cho mọi nhánh được chọn.

## 1. Bằng chứng và nguyên nhân cần phân biệt

Đối chiếu [báo cáo](work-t9-release.md), [số liệu theo lượt](work-t9-runs.csv) và [đối chứng token trước đây](work-1.5-sao-mai-history-baseline.md). Đơn vị trong bảng là byte của lịch sử lượt hiện tại ở bước tổng hợp cuối.

| Lượt v17 | Trước thu gọn | Sau thu gọn ban đầu | Báo cáo live ban đầu | Phát lại riêng Work sau `6710638` |
|---|---:|---:|---|---|
| `993927fc` | 36.777 | 24.492 | Đếm 6/10 việc, mất mốc triển khai | Đủ 10 việc, còn 0/11 cạnh |
| `d11ed4c7` | 35.391 | 24.351 | Đếm 7/10 việc, lấy 18/12 làm mốc cuối | Đủ 10 việc, còn 3/11 cạnh |

Cả hai dùng `byte_bound`. Nhật ký chẩn đoán hai lượt ghi 48.000 − 15.205 byte prompt − 7.710 byte schema − 512 byte khung = **24.573 byte**. Hai lịch sử gốc đều nhỏ hơn 48.000 byte. Tăng riêng `HistoryLimits.max_bytes` vẫn để nguyên nút thắt này. Cần đo request đầy đủ để biết có vừa theo token. Số token cộng dồn trong CSV không trả lời được câu hỏi đó. Hai lượt phát lại riêng Work chưa xác nhận chất lượng câu trả lời mới.

| Điểm trong mã | Hành vi hiện tại và hệ quả |
|---|---|
| [DriverAdmission](../../../backend/app/modules/assistant/adapters/tool_loop_runtime.py), [gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py), [bộ đếm](../../src/work_management_ai/model_gateway/deepseek_counter.py) | Gateway chỉ cấp bộ đếm cho tuyến 1017 đã hiệu chuẩn với endpoint, cấu hình suy luận, tài nguyên và dạng request phù hợp. Hỗ trợ gọi 1214 qua OpenRouter tự chọn endpoint chưa đồng nghĩa với đo được token cho tuyến đó. |
| [Runner](../../src/work_management_ai/agents/orchestrator/runner.py), [RequestBudget](../../src/work_management_ai/runtime/request_budget.py) | Đã có đo lúc dựng và ngay trước gửi, theo dõi lệch usage, tính phần dành cho output và số dư. Khi thiếu bộ đếm, runner dùng giá trị giới hạn token làm cận byte bảo thủ rồi trừ chi phí cố định của request. |
| [Session history](../../src/work_management_ai/runtime/session_history.py), [ToolLoopLimits](../../src/work_management_ai/runtime/tool_loop_contracts.py) | Kiểm tra byte, số mục và tham chiếu diễn ra trước callback đo token. Trần 48.000 byte độc lập với trần 48.000 token của hợp đồng hiện tại. Trần quét journal và kích thước payload còn có nhiệm vụ bảo vệ tài nguyên. |
| [Work projection](../../src/work_management_ai/agents/orchestrator/work_projection.py), [kho bằng chứng](../../src/work_management_ai/runtime/evidence_sets.py) | v17 ưu tiên giữ việc khi phải bỏ dòng. Store có ba mức SUMMARY, COMPACT, DETAIL và kiểm tra lại nguồn. Model thấy mã tập và thống kê khi đủ điều kiện. Hai mức có dữ liệu hiện là API nội bộ. |
| [Ngân sách run](../../src/work_management_ai/runtime/run_budget.py), [PostgreSQLRunBudget](../../../backend/app/modules/assistant/adapters/session_usage.py), [chính sách](../../../backend/app/modules/assistant/domain/session_usage.py) | Adapter trả `input_tokens_limited=False`. Có ghi usage và giới hạn số lần gọi, bàn giao, thời gian. Chưa có căn cứ coi 48.000 là tổng token của run hay coi trần USD của thử nghiệm là chính sách production. |

## 2. Quyền quyết định trong mỗi lượt

| Khi trạng thái thay đổi | Orchestrator được chọn | Runtime bắt buộc kiểm tra |
|---|---|---|
| Đã đủ nguồn cho yêu cầu hiện tại | Trả lời ngay, kể cả khi dữ liệu khác còn thiếu | Đích, phiên bản nguồn, quyền công bố và phạm vi số liệu |
| Cần quan hệ đã đọc nhưng bị lược | Chọn phần cần xem lại, chẳng hạn các cạnh dẫn đến một việc | Tập thuộc đúng run, mã tham chiếu hợp lệ, còn quyền và còn ngân sách |
| Nguồn chưa đọc, thiếu trang hoặc đã cũ | Yêu cầu Work xác minh phần thiếu. Chọn Risk nếu cần giải thích đánh giá đã xác minh | Phân biệt đọc mới và đọc lại. Kiểm tra quyền hiện tại, ràng buộc specialist và lần đọc trùng |
| Nhiều đích đều hợp lệ và lựa chọn làm đổi kết luận | Hỏi người dùng đúng thông tin phân biệt | Thiếu dung lượng hoặc lỗi hạ tầng không phải lý do để yêu cầu người dùng nhập lại |
| Thiếu nguồn thiết yếu và hết cơ hội đọc | Nêu phần có căn cứ và điều chưa thể kết luận khi được phép | Từ chối dữ liệu bị thu hồi. Dùng trạng thái dừng hiện có nếu không thể xuất bản an toàn |

Đây là các lựa chọn, không có thứ tự gọi bắt buộc. Sau mỗi kết quả, dựng lại khả năng đang được phép và phần bằng chứng còn thiếu. Model chỉ thấy thông tin cần cho quyết định tiếp theo. Không dùng từ khóa, regex, tên dự án, số việc, mốc ngày, chuỗi tool hay ngưỡng phần trăm trong prompt để chọn nhánh. Không thêm agent quản lý context, vòng lập kế hoạch hoặc lượt LLM phụ mặc định.

**Điểm nối với vòng lặp** · Trong `runner.py`, dùng `prepare_step` để xác định dữ liệu và công cụ hợp lệ, `observe_result` để cập nhật những gì vừa xác minh, `verify_final` để kiểm tra trước khi xuất bản. Khi có khoảng trống, cho model thấy phạm vi đã đọc, loại bằng chứng bị lược, trạng thái còn trang, mã tập hợp lệ và khả năng đọc thêm. Tái sử dụng `work_coverage` và `evidence_set_summary`. Runtime kiểm tra ràng buộc có cấu trúc. Độ đúng của kết luận viết bằng văn bản cần được đánh giá riêng trên câu trả lời và nguồn.

Ví dụ cùng một tập dữ liệu, câu hỏi về hạn của một việc có thể trả lời từ dòng đã thấy. Câu hỏi về mọi đường dẫn đến nghiệm thu cần xác minh phạm vi cạnh và các trang còn thiếu. Việc chọn bằng chứng phụ thuộc mục tiêu. Việc xác nhận một cạnh có tồn tại phải dựa vào hai đầu đã kiểm chứng.

## 3. Các phần việc theo thứ tự phụ thuộc

### A. Tạo đối chứng và đo ở chế độ quan sát

- [x] Tạo fixture đã ẩn danh từ hai dạng Work + Risk nêu trên. Lưu đủ cấu trúc request gồm lịch sử, sơ đồ tool, system prompt, tùy chọn suy luận, lượt sửa, định dạng đầu ra, thứ tự nhóm gọi và kích thước ID đại diện. Đối chiếu nguồn với journal. Nếu thiếu payload gốc, đánh dấu dữ liệu dựng lại. Không phụ thuộc file tạm, khóa API hoặc DB cá nhân.
- [x] Mở rộng `HistoryDiagnostics` để ghi nguyên nhân trước và sau thu gọn, phiên bản chính sách, phương pháp đo, số byte và token tách biệt, phần dự phòng, số tham chiếu, số dòng theo loại còn thấy và bị lược, thời gian đo. Ghép usage qua ID thao tác và lần thử. Tách số lần model, HTTP và biên nhận. Thiếu usage để trống và ghi lý do.
- [x] Chạy lại chính sách hiện tại và chính sách thử trên cùng đầu vào. Chế độ quan sát chỉ tính toán cục bộ, không gửi thêm request, không thay đổi tool, payload gửi đi, ledger hay checkpoint. Chỉ ghi chỉ số và mã lỗi an toàn. Không lưu nội dung thô, bí mật hoặc suy luận riêng tư.

**Điều kiện qua** · Phân biệt được giới hạn byte, token request, số dư run, số mục, tham chiếu, quét journal và lỗi provider. Hai fixture tái hiện đúng chỗ rơi dữ liệu. Đường mặc định cho cùng kết quả khi tắt thử nghiệm.

### B. Đo token theo tuyến và định dạng thực gửi

- [x] Mở rộng `ChatCompletionsToolGateway.request_budget` và `RequestBudget`. Tận dụng [cấu hình hiện có](../../../backend/app/core/config.py) và [Compose](../../../compose.yaml). Hồ sơ đo có phiên bản, ràng buộc provider, model, cách chọn endpoint, tokenizer, chat template, digest, định dạng request, chế độ suy luận, giới hạn output và sai số đã hiệu chuẩn. Lớp provider sở hữu khác biệt kỹ thuật. Runner chỉ nhận năng lực đo đã kiểm chứng.
- [x] Giữ nguyên đối chứng 1017. Với 1214, kiểm tra nguồn tokenizer và template trước khi dùng. Đối chiếu payload từ đường dựng thực tế với payload gửi qua transport giả lập, kể cả tool schema, lịch sử, text final, repair có schema và tùy chọn do gateway thêm. Dạng chưa hỗ trợ phải trả về trạng thái không đo được.
- [x] Hiệu chuẩn trên dữ liệu demo tiếng Việt, tiếng Anh, JSON, UUID, mô tả dài và nhiều tool. Tách mẫu hiệu chuẩn với mẫu kiểm tra. Ghi sai số có dấu, độ đếm thiếu lớn nhất, p95, tỷ lệ thiếu usage và thay đổi endpoint. Chọn biên an toàn bằng số đo và giới hạn của tuyến. Không sao chép hệ số byte/token hay biên của 1017.
- [x] Với OpenRouter tự chọn endpoint, chỉ cho phép nới theo token khi có cận đã xác minh cho mọi tuyến có thể được chọn trước lúc gửi. Endpoint ghi trên biên nhận chỉ dùng đối soát. Nếu không xác định được tập tuyến, giữ cận byte và tiếp tục D. Có thể đo riêng một tuyến cố định trên demo, báo kết quả tách biệt, giữ nguyên cấu hình tự chọn của người dùng.
- [x] Thiếu tài nguyên, sai digest, thay model, thiếu usage hoặc lệch quá biên thì vô hiệu hóa bộ đếm cho phạm vi liên quan, dựng lại theo phương án an toàn và ghi lý do. Đảm bảo fallback cũng tôn trọng giới hạn request và số dư nếu có. Không nới một tuyến dựa trên usage của tuyến khác.

**Điều kiện qua** · Không request nào trong tập kiểm tra bị đếm thiếu vượt biên cho phép. Bộ đếm lỗi không rò sang run khác. Bật được từng hồ sơ độc lập. Khi chưa xác nhận được 1214, báo rõ trạng thái chưa hiệu chuẩn.

### C. Tách giới hạn request, lịch sử và tổng run

- [ ] Dùng lại `request_capacity`. Tính lại khi tool catalog, prompt, evidence, output, repair hoặc số dư thay đổi. Đo trên toàn request sau khi ghép, không trừ prompt và schema lần nữa.

```text
request_limit = min(policy_input_cap, window - reserved_output - margin)
effective_limit = min(request_limit, remaining_input)  nếu run có trần input
effective_limit = request_limit                        nếu run không có trần input
fits = measured_input <= effective_limit
```

- [ ] Phần dự phòng phải bao phủ mức sinh tối đa thực sự được phép trên transport. Nếu không biết mức này, không suy ra từ tên model. Phân biệt lượng output dự phòng và usage đã tính. Dung lượng âm hoặc thiếu thông tin bắt buộc không cho phép gửi vượt giới hạn.
- [ ] Tách ngân sách lịch sử mềm khỏi giới hạn bảo vệ bộ nhớ, payload, số mục, tham chiếu và quét journal. Nhánh đã đo dùng token để quyết định có cần thu gọn. Giới hạn an toàn theo byte có cấu hình, kiểm tra chi phí parse và bộ nhớ trước khi tăng. Cập nhật đồng bộ `HistoryDiagnostics.check`, `_history_items` và đường ghép lượt trước. Đợt đầu giữ trần token của hợp đồng hiện tại. Nếu nó thực sự chặn, thay hợp đồng có phiên bản, kiểm tra manifest, backend, pin cũ và migration cần thiết trước khi mở rộng.
- [ ] Đo lại ngay trước dispatch với số dư mới nhất. Chỉ giữ chỗ cho lần gửi thực. Không tính chi phí cho các bản thử cục bộ. Bảo toàn kiểm tra lease, cấp phát child và quyết toán idempotent. Khi cần thêm trần token hoặc USD toàn run, triển khai riêng qua [dịch vụ usage](../../../backend/app/modules/assistant/application/session_usage_service.py) với giao dịch giữ chỗ, hoàn phần dư và đối soát biên nhận thiếu trước khi bật chính sách đó.

**Điều kiện qua** · Request vừa trần được giữ nguyên. Vượt trần phải thu gọn hoặc dừng đúng lý do. Hai request cùng số byte nhưng khác token có thể có quyết định khác nhau. Khi chỉ tăng cửa sổ model, trần chi phí, quyền và số lần gọi không đổi.

### D. Giữ bằng chứng khi phải thu gọn

Đã kiểm tra [bản chiếu trên cận byte](dynamic-context-projection.md) và đối chiếu với bộ đếm 1017 hiện có. C vẫn chờ. Hai mẫu đủ nguồn nên chưa cần E hoặc tóm tắt bằng model.

- [x] Trong [session_history.py](../../src/work_management_ai/runtime/session_history.py), ưu tiên dữ liệu của lượt đang xử lý. Giữ mục tiêu hiện tại, tham chiếu đã xác minh cần cho câu tiếp nối, yêu cầu chưa giải quyết, quyết định phê duyệt, lỗi cần sửa và biên nhận. Giữ cặp gọi và kết quả theo nhóm. Không thay đổi checkpoint, lịch sử gốc, pending call hoặc pending wait để làm vừa một request.
- [x] Trong [work_projection.py](../../src/work_management_ai/agents/orchestrator/work_projection.py), thử biểu diễn gọn không mất dữ liệu trước khi bỏ dòng. Dùng bảng tham chiếu cục bộ cho các ID lặp ở hai đầu cạnh, dùng chung trường giống nhau có kiểu và bỏ phần diễn giải có thể dựng lại. Bảo toàn chiều cạnh, trạng thái, hạn, liên kết blocker, phạm vi trang và bằng chứng Risk đúng phiên bản. Tiêu đề trùng vẫn là hai việc riêng.
- [x] Mã ngắn chỉ dùng để trình bày trong một bản chiếu. Không dùng làm quyền truy cập, thay cho `reference_id` trong tool hoặc ghép hai tenant. Có kiểm thử giải mã đối chiếu chính xác tập cạnh có hướng và nguồn gốc của từng giá trị. Khi thiếu đầu mút hay có nhiều phiên bản mâu thuẫn, đánh dấu phần chưa xác minh.
- [x] Đo các bản chiếu khả thi theo kích thước thực, lượng thông tin giữ lại và chi phí xử lý. Giới hạn số lần thử cục bộ. Kiểm tra giả định đơn điệu của tìm kiếm theo số dòng ở `_history_items`, vì dùng chung trường và thêm thống kê có thể làm bản ít dòng hơn dài hơn. Không chọn bản mất nguồn nếu đã có bản đủ nguồn vừa ngân sách.
- [x] Nếu vẫn thiếu chỗ, báo riêng nguồn chưa đọc, đã đọc chưa công bố, đã công bố bị lược và đã cũ. Giữ `evidence_set_ref` hợp lệ cùng phạm vi, phiên bản và cách tiếp tục. Tổng trên tập nhìn thấy chỉ được coi là tổng dự án khi nguồn chứng minh đã đủ phạm vi. Không suy ra thiếu quan hệ từ một đồ thị bị lược.
- [x] Chỉ thử tóm tắt bằng model nếu lịch sử cũ vẫn là nút thắt sau các bước trên. Đo thêm chi phí, độ trễ và lỗi mất thông tin. Bản tóm tắt chỉ hỗ trợ tìm lại nguồn, không cấp quyền, xác nhận hành động hay thay số liệu gốc.

**Điều kiện qua** · Với hai fixture báo cáo, ở dung lượng gốc của toàn request, model nhận đủ 10 việc, đúng 11 cặp cạnh, 2 blocker gồm 1 đang mở và mốc 22/12. Nếu cần truy xuất lại, đánh giá thêm theo E và báo số lần gọi phát sinh riêng. Ở ngân sách cố tình quá nhỏ, bắt buộc báo thiếu hoặc dừng an toàn. Không coi việc bằng chứng còn trong DB là đã đến được model.

### E. Để Orchestrator chủ động lấy đúng phần còn thiếu

- [ ] Thử trước bằng [hợp đồng bàn giao hiện có](../../src/work_management_ai/runtime/delegation.py). Work có thể nhận cả tập bằng `evidence_set_ref`. Risk nhận cùng mã tập và đúng một mã tham chiếu task hoặc ngữ cảnh Risk hợp lệ. Dùng chuyên gia khi cần đọc nguồn mới hoặc đánh giá chuyên môn. Đo riêng các lần giao lại chỉ để xem dữ liệu đã có.
- [ ] Chỉ khi đối chứng còn hiện tượng đọc lại tốn kém hoặc mất chi tiết, thử một công cụ chỉ đọc cho Orchestrator theo hướng dẫn cục bộ `docs/tool-design.md`. Dùng [RunEvidenceStore.retrieve](../../src/work_management_ai/runtime/evidence_sets.py), không thêm kho dữ liệu. Đây là hợp đồng đề xuất, chưa đăng ký.

| Thành phần | Hợp đồng đề xuất cho `read_evidence_set` |
|---|---|
| Mục đích | Xem lại một phần kết quả Work đã quyết toán trong run hiện tại. Chỉ đưa vào danh mục khả dụng khi có tập đủ điều kiện và còn lượt đọc. Giữ ổn định fingerprint của danh mục đã ghim. |
| Đầu vào | `evidence_set_ref`, `level` thuộc SUMMARY, COMPACT hoặc DETAIL, bộ lọc loại tài nguyên và mã tham chiếu thuộc tập, cursor do runtime cấp nếu có. Model chọn mức và phạm vi cần xem. Runtime giới hạn trang theo chỗ còn lại. |
| Đầu ra | Nguồn, phiên bản, thời điểm quan sát, phạm vi, dữ liệu đã lọc, đầu mút cần thiết để hiểu quan hệ, phần thiếu và cursor. Trang trống không chứng minh toàn dự án trống. |
| Giới hạn | Không đọc tùy ý DB, không mở rộng phạm vi đã công bố, không truy vấn trang chưa đọc, không ghi nghiệp vụ. Mọi lần đọc vẫn tính vào ngân sách tool và journal. |
| Lỗi | Nguồn cũ cần xác minh lại qua đường đọc có quyền. Từ chối mã sai run, hết hạn, mất quyền, sai fingerprint hay cursor đổi bộ lọc. Không trả chi tiết giúp suy ra sự tồn tại tài nguyên ngoài phạm vi. |

- [ ] Mọi mức truy xuất phải kiểm tra lại actor, tenant, run, quyền, độ mới, TTL và liên kết với settlement. Ràng buộc cursor với tập, phiên bản, phạm vi, bộ lọc và hạn dùng. Xác minh lại trước công bố và khi tiếp quản. Dữ liệu chứa chỉ dẫn giả vẫn là dữ liệu không đáng tin.
- [ ] Sau khi đọc, đưa phần đã chọn vào bước quyết định tiếp theo, dùng chung tham chiếu để tránh lặp. Không thu gọn ngay phần vừa yêu cầu đến mức mất nó lần nữa. Nếu không còn chỗ hoặc không còn lượt tổng hợp, không đề xuất một lần đọc vô ích. Dùng trạng thái tiến triển từ nguồn, phiên bản, bộ lọc và cursor để nhận diện vòng lặp. Tách kiểm tra fingerprint bắt buộc khỏi đọc trùng.
- [ ] Nếu thêm tool, cập nhật manifest, quyền, đăng ký, schema provider, phiên bản prompt, kiểm tra kích thước tool catalog và phục hồi pin cũ. Thử có và không có tool trên cùng tập. Chỉ giữ công cụ mới khi cải thiện chất lượng hoặc giảm chi phí truy xuất mà vẫn đạt tiêu chí phát hành.

**Điều kiện qua** · Đánh giá theo kết quả thay vì ép một chuỗi tool. Câu hỏi đủ nguồn không phát sinh đọc thừa. Thiếu cạnh đã lưu có thể phục hồi đúng đích. Thiếu dữ liệu chưa từng đọc phải được phân biệt rõ. Không có quyền thì không có dữ liệu.

### F. Phục hồi khi provider từ chối và phát hành

- [x] Gateway chỉ phân loại tràn context từ mã kỹ thuật có cấu trúc đã xác minh. HTTP 400 chung, lỗi schema, hết output, timeout, mất quyền và hết ngân sách có đường xử lý riêng. Không phân tích câu chữ lỗi để đoán ý định hoặc tự tiếp tục.
- [x] Khi xác nhận tràn context, hủy preview chưa công bố, đối soát lần gọi và dựng bản chiếu nhỏ hơn từ journal. Chỉ thử lại nếu còn quota theo chính sách retry đã ghim, request thực sự nhỏ hơn và trạng thái cho phép. Tính cả lần gửi lại vào ledger, tránh retry lồng nhau ở SDK và runner. Không phát lại tool đã quyết toán hoặc thao tác ghi chưa rõ kết quả.
- [x] Dùng các kết quả sẵn có như `HISTORY_LIMIT`, `BUDGET_EXHAUSTED`, `NO_PROGRESS` theo hợp đồng từng lớp. Theo dõi lý do chi tiết trong chẩn đoán. Bảo toàn cơ chế dừng, hủy, chờ phê duyệt và phục hồi sau gián đoạn.
- [x] Ghim phiên bản chính sách và hồ sơ đo trong dữ liệu thực thi bền vững. Kiểm tra tương thích API, worker và session cũ. Tách cờ thử nghiệm ngân sách khỏi lựa chọn prompt v17. Đã kiểm thử bật theo tổ chức trong môi trường cách ly. Khi quay lui, ngừng tiếp nhận lượt mới theo chính sách thử, giữ worker tương thích với các pin đang chạy. Luôn áp dụng quyền hiện tại. Không sửa journal hoặc tự chạy lại tác động bên ngoài.
- [ ] Bật trên tổ chức demo đang chạy sau khi kiểm tra điều kiện phát hành và chốt trần chi phí, độ trễ.

### G. Đánh giá tổng hợp câu trả lời v18

[Đối chứng v17 và v18](v18-synthesis.md) qua worker giữ nguyên ngân sách token và cơ chế sửa lỗi. Một cặp chạy đủ, cặp thứ hai gặp HTTP 403. Giữ v18 tắt mặc định vì còn lỗi nội dung và thiếu số lượt đánh giá.

### H1. Kiểm tra Risk cho toàn bộ công việc

[Đánh giá H1](work-h1-risk-coverage.md) kiểm tra việc Work 1.7 bổ sung các đánh giá còn thiếu trên danh sách dự án đã đọc đủ trang. Giữ nguyên ngân sách và xác minh từng việc. Xem [kết quả live ca 5](v19-live.md) về giới hạn số lượt đọc và xác minh.

### H2. Phân biệt điều kiện hoàn thành và rủi ro từ blocker

[Đánh giá H2](work-h2-blocker-exposure.md) kiểm tra số đường đi, trạng thái từng việc và phạm vi ảnh hưởng của blocker trong dữ liệu gửi cho Orchestrator v18. Cả hai ca replay giữ đủ bằng chứng ở mức 24.573 byte. [Kết quả live](v19-live.md) cho thấy cả ba báo cáo v18 vẫn có suy diễn. Giữ v18 tắt mặc định.

### H3. Đối chiếu bản nháp với bằng chứng trước khi xuất bản

[Đánh giá H3](work-h3-answer-review.md) kiểm tra cơ chế sửa từng đoạn của câu trả lời Markdown về nhiều việc. Bản thử nghiệm v19 dùng thêm tối đa một lượt model trong ngân sách hiện tại. Giữ v19 tắt mặc định vì chưa đạt điều kiện phát hành.

[Đối chứng ngoại tuyến v18 và v19](v19-replay.md) đo lượng đầu vào tăng thêm ở ca 5, 7, 8 và ghi nhận giới hạn khi bản nháp dài 20.000 ký tự. [Đối chứng live](v19-live.md) đo riêng số lượt xuất bản, độ đúng, token, chi phí và thời gian qua ba cặp thử nghiệm.

### H4. Đo chi phí từng bước và kiểm tra điểm toàn dự án

[Đánh giá H4](work-h4-call-profile.md) phân tích 132 yêu cầu ở 18 lượt tính điểm. Khi được bàn giao một dự án, Work 1.7 có thể chọn kiểm tra điểm toàn bộ ngay từ quyết định đầu. Ba lần thử riêng Work giảm từ 18 xuống 6 lượt model, chỉ một lần đủ 10 việc. Chưa mở rộng phát hành.

### H5. Đọc điểm Risk theo nhóm

[Đánh giá H5](work-h5-batch-risk.md) ghi nhận 3/3 lượt thử riêng Work xác minh đủ 10 việc trong ngân sách 22 lượt. Tổng lượt công cụ giảm từ 64 xuống 39 so với H4 A, tổng lượt model tăng từ 6 lên 7.

### H6. Kiểm tra câu trả lời sau H5

[Đánh giá H6](work-h6-answer-review.md) tách cấu hình reasoning của bước kiểm tra. Khi tắt reasoning ở riêng bước này, cả sáu lượt ca 5 đều trả lời được và phản ánh đúng tình trạng điểm của 10 việc. Vẫn còn suy diễn sai về phụ thuộc và nguyên nhân. Giữ v19 tắt mặc định.

### H7. Độ chính xác của câu trả lời Work

[Đánh giá H7](work-h7-answer-accuracy.md) ghi nhận 5/6 câu đúng toàn bộ ở bản E của v20 và 4/6 khi chạy lại, so với 2/6 ở H6. Cả 12 lượt đều trả được câu trả lời. Hai lượt nhầm việc chưa kiểm tra với việc chưa có đánh giá. Một lượt suy diễn nguyên nhân gây trễ. Giữ v20 tắt mặc định.

### H8. Phân biệt trạng thái điểm rủi ro

[Đánh giá H8](work-h8-risk-scores.md) thử v21 với bảng điểm dựng từ bằng chứng. Bản E giữ được chín và tám đánh giá cũ ở hai lượt chạm trần công cụ. Qua API, cả sáu lượt trả lời, 55/60 ô khớp dữ liệu và năm ô ghi rõ chưa kiểm tra. Chỉ 3/6 câu đúng toàn bộ, so với 4/6 ở bản B. Rà soát riêng đạt 12/12 ca điểm nhưng chỉ 1/3 ca đảo tỷ lệ đường đi vòng. Giữ v21 tắt mặc định.

### H9. Xác minh điểm rủi ro toàn dự án

[Đánh giá H9](work-h9-project-scores.md) cho phép Work 1.7 ghi nhận yêu cầu đọc điểm ngay khi lấy danh sách công việc và giữ ngân sách xác minh nếu các lượt sau không còn tiến triển. Bản E đạt 60/60 ô điểm và 5/6 câu đúng toàn bộ. Một lượt khẳng định dự án thiếu dữ liệu dự báo khi chỉ biết phạm vi đã đọc. Mô hình vẫn có thể mô tả sai tuyến đi vòng dù tỷ lệ đúng. Giữ v21 tắt mặc định.

### H10. Giới hạn dự báo và đường phụ thuộc

[Đánh giá H10](work-h10-forecast-paths.md) kiểm tra việc giới hạn kết luận theo dữ liệu đã đọc và cung cấp ví dụ đường đi từ đồ thị đã xác minh. Bản D đạt 60/60 ô điểm và 6/6 câu đúng toàn bộ qua API. Khi rà soát riêng, D sửa đúng 3/3 đường đi được hỏi trực tiếp nhưng chỉ loại được 2/3 ví dụ sai tự thêm vào phần dự báo. Giữ v21 tắt mặc định.

### H11. Ghi nhận yêu cầu trước khi Work điều tra

[Đánh giá H11](work-h11-request-scope.md) tách yêu cầu ban đầu khỏi nội dung bản nháp trong v21. Khi gán trước phạm vi đúng cho 60 quyết định của H10 D, ứng dụng loại được ví dụ đường đi sai còn sót lại, giữ nguyên 58 câu trả lời và từ chối một đoạn trích không khớp như trước. Khi chạy trực tiếp trên PrimaLabs, mô hình tự khai báo đúng cả bảy cờ trong 16/24 lượt thử riêng. Cả 24 bản nháp sau rà soát đều đạt mục tiêu từng ca. Đợt chính qua API đạt 2/6 câu đúng toàn bộ, bốn lượt còn lại dừng sau HTTP 429. Bốn hội thoại bổ sung có hai câu đúng toàn bộ, một câu nhầm ngày đóng trở ngại và một lỗi 429. Giữ v21 tắt mặc định.

[Đối chứng cùng cấu hình PrimaLabs](work-h10-h11-primalabs.md) ngày 29/12 ghi nhận H10 D đạt 5/6 và H11 đạt 2/6 câu đúng toàn bộ. Ba lượt lỗi đều có trích dẫn không khớp bản nháp khi rà soát. Hai lượt HTTP 429 đều phục hồi. Giữ H10 D làm đối chứng và v21 tắt mặc định.

### H12. Tách cách trình bày bản nháp, chọn dòng sửa và nén bằng chứng

[Đánh giá H12](work-h12-review.md) gồm 108 lượt rà soát riêng. Trên 12 bản nháp chính, H10 D và A đạt 10/12, B đạt 11/12, C đạt 12/12. A tách bản nháp khỏi JSON vẫn gặp lỗi trích dẫn. B sửa theo số dòng có thể làm mất thông tin cần trả lời. C nén bằng chứng, đạt 5/6 qua API với một lỗi trước bước rà soát. Trên năm bản nháp mới, C giảm 10,98% token vào ở bước rà soát so với H10 D, tương đương khoảng 1,55% trên sáu hội thoại nếu giữ nguyên các bước khác. Giữ các biến thể trong bộ đánh giá và v21 tắt mặc định.

### H13. Dùng thẻ, bảng và dòng đánh số khi rà soát

[Đánh giá H13](work-h13-review.md) so sánh năm nhóm trên 150 lượt rà soát. A đạt 12/12 câu đúng trên mẫu chính và 4/6 khi lặp lại các bản nháp từng gặp lỗi. B đạt 10/12 và 6/6. C lược bớt trường, đạt 10/12 và 4/6. Sáu hội thoại C qua API trả đúng cả 60 ô điểm hoặc trạng thái và 5/6 câu đúng toàn bộ. Trên cùng sáu bản nháp mới, C giảm 48,16% token vào ở bước rà soát so với H10 D, tương đương 7,16% toàn luồng nếu giữ nguyên các bước khác. Còn lỗi chọn vùng dự báo mà không chọn vùng điểm. Giữ H10 D làm đối chứng và v21 tắt mặc định.

[Bộ H13 mới](work-h13-grid.md) bổ sung D (lược trường và sửa bằng trích dẫn) để so sánh bốn cấu hình trên 16 ca, mỗi ca chạy ba lần. B đạt 45/48, A 41/48, C 36/48 và D 30/48. C tiết kiệm 32,87% token vào so với B ở bước rà soát nhưng thiếu dữ kiện trong cả hai ca cần mô tả. Trên 14 ca còn lại, B vẫn dẫn với 39/42. Ưu tiên kiểm tra B ở cấp hội thoại trước khi cân nhắc thay đổi mặc định.

### H14. Giữ mô tả trong bảng gọn

[So sánh H14 với H13 B và C](work-h14-review.md) trên 144 lượt mới cho kết quả B 45/48, H14 42/48 và C 33/48. H14 giữ mô tả và rút gọn mã dự án trong bộ lọc đọc trang. H14 đạt 6/6 lượt cần mô tả, giảm 32,49% token vào so với B và chỉ tăng 0,57% so với C. B vẫn dẫn về độ chính xác. Chỉ thử nghiệm ở bước rà soát, giữ nguyên mặc định.

### H15. Tiêu chí rà soát và nguồn bằng chứng

[So sánh 240 lượt H14 và H15](work-h15-review.md) trên 20 ca cho kết quả H14 đạt 52/60, A thêm tiêu chí đạt 53/60, B tách nguồn đạt 50/60 và C kết hợp đạt 54/60. C tăng 7,86% token vào so với H14. Cả bốn cùng đạt 10/12 lượt trên bốn ca mới, chỉ đúng 1/3 lần khi hỏi ngày hoàn tất thực tế. Giữ nguyên mặc định. Ưu tiên kiểm tra vì sao bản sửa bị cụt ở tên có ngoặc kép và cách biểu đạt dữ liệu chưa kiểm tra.

### H16. Xác định nơi mất nội dung khi tên chứa dấu ngoặc kép

[Đo tám lượt với ca quoted](work-h16-quoted.md) cho thấy cả năm bản sửa bị cụt đều đã thiếu nội dung trong phản hồi HTTP của OpenRouter. LangChain và gateway giữ nguyên giá trị ở 8/8 lượt. Chưa phân biệt được lỗi sinh của model với lỗi xử lý tại nhà cung cấp. Ba bản sửa cụt vẫn được áp dụng vì hợp lệ về cấu trúc. Giữ nguyên mặc định và ưu tiên đánh giá cách tham chiếu tên theo mã công việc.

### H16.1. So sánh endpoint trước khi đổi hợp đồng sửa

[Đối chứng 40 lượt cùng ca quoted và cấu hình H15 C](work-h16-1-providers.md) cho kết quả Wafer MXFP4 và Morph FP8 đều đạt 10/10, PrimaLabs MXFP4 đạt 2/10 và Ornn FP8 đạt 0/10 khi cần giữ đủ tên. Đối số đã bị cụt ngay trong phản hồi HTTP ở 17 lượt. Chưa thể quy lỗi cho riêng model, lượng tử hóa hay bộ phân tích. Ưu tiên kiểm tra Wafer và Morph trên bộ ca đầy đủ trước khi thay đổi mặc định.

### H16.2. Rà soát độc lập trên đủ 20 ca với Helium Low

[Chạy lại H15 C qua Antigravity CLI](work-h15-helium-full.md) đạt 59/60, có 19/20 ca đúng cả ba lần. DeepSeek trên PrimaLabs đã lưu đạt 54/60. Helium giữ đủ tên có ngoặc kép 3/3 lần nhưng vẫn có một lần khẳng định ngày hoàn tất chưa được ghi nhận khi chưa kiểm tra. Dùng Helium Low mặc định cho bài rà soát độc lập trên dữ liệu giả lập. Tạm hoãn đo thêm endpoint trả phí, giữ nguyên cấu hình ứng dụng. Đề xuất H17 kiểm tra khả năng phân biệt dữ liệu chưa đọc, đã xác nhận thiếu và đã có giá trị trên các ca mới.

## 4. Kiểm chứng trước khi đề xuất phát hành

[Đánh giá live ngày 25/12/2026](dynamic-context-live.md) tại `e940d28` đã hoàn tất 24 lượt trên sáu bản sao demo. **Chưa đạt điều kiện phát hành.** Cả v16 và v17 đạt 0/3 báo cáo ca 8 dù giữ đủ hàng Work. Tiếp tục dùng v16 làm đối chứng. Chưa bật thử nghiệm trên tổ chức đang chạy.

**Các nhánh đối chứng** · Dùng cùng build, dữ liệu, prompt, model, chính sách endpoint và ngân sách. So sánh hiện trạng, chỉ thay đo token, chỉ thay cách chiếu, rồi kết hợp. Chỉ thêm nhánh đọc lại khi còn thiếu bằng chứng. Tách riêng so sánh v16 với v17. Ghi endpoint thực tế, phiên bản, cache, độ mới và phần thay đổi cục bộ để tránh quy nhầm nguyên nhân.

| Nhóm kiểm tra | Điều phải chứng minh |
|---|---|
| Đo token và giới hạn | Vừa trần, vượt một đơn vị, thiếu cấu hình, model đổi, thiếu usage, schema repair, cùng số byte khác token, chạm riêng giới hạn tham chiếu, thiếu ngân sách giữa chuẩn bị và gửi. Không có lần gửi vượt chính sách. |
| Độ đúng của dữ liệu | Đổi ID, thứ tự, tên trùng, cạnh đảo chiều, nhiều nhánh hội tụ, chu trình, trang chưa đọc, ngày và múi giờ khác. So sánh từng ID, trạng thái, hạn, bộ cạnh và phiên bản với nguồn. Không dùng đáp án Sao Mai trong runtime. |
| Tự chủ và phạm vi | Cùng dữ liệu nhưng mục tiêu khác, câu diễn đạt khác, câu tiếp nối có một hoặc nhiều đích, yêu cầu không liên quan đến Work. Đánh giá chọn nguồn, đối số, chất lượng hỏi lại, mức đọc thừa và kết quả cuối. |
| Quy mô | Tạo dự án nhỏ, 100 và 500 việc với mật độ cạnh khác nhau. Đo phân trang và truy xuất chọn lọc. Mẫu lớn phải trả lời đúng phạm vi hoặc nêu thiếu, không đòi toàn đồ thị nằm trong một request. |
| Bảo mật và khôi phục | Đổi tenant, thu hồi quyền giữa hai bước, nguồn hết hạn, cursor giả, prompt injection trong mô tả, job bị ngắt sau settlement, hai worker tranh lease và chuyển phiên bản. Không rò dữ liệu, tính tiền hai lần cho cùng receipt hoặc ghi trùng. |

**Các ca nghiệp vụ** · Chạy đủ 8 ca fixture. Lặp tối thiểu 3 lần mỗi ca 5, 7, 8 trên mỗi nhánh live được chọn, theo tiêu chí thử nghiệm của [đợt trước](work-t9-release.md). Dùng dữ liệu demo cách ly và chốt trần chi phí trước khi chạy. Ca 7 dùng cùng hội thoại trong chuỗi, ca khác mở mới. Với ca 5 cần cả bộ 10 điểm READY và bộ có điểm cũ, thiếu hoặc bị hạn chế quyền. Ca 8 kiểm tra ngày trước và sau hạn để phân biệt rủi ro với quá hạn. Các con số này chỉ là dữ liệu kiểm thử.

**Điều kiện phát hành** · Ca 8 phải có 3/3 báo cáo đúng tổng, mốc, quan hệ và căn cứ. Ca 5 đủ điểm khi có quyền và nguồn hợp lệ. Ca 7 tiếp nối đúng hoặc hỏi đúng chỗ mơ hồ. Người duyệt đối chiếu nội dung với nguồn. Tách có trả lời, đúng, một phần và thất bại. Báo số liệu thô, tỷ lệ thu gọn, lượt đọc trùng, token thực, HTTP thiếu receipt, chi phí đã biết và độ trễ theo nhóm. Chốt mức chi phí và độ trễ chấp nhận được trước thử nghiệm. Không mở rộng nếu có lỗi quyền, phát sinh ghi ngoài yêu cầu, vượt giới hạn, kết luận vô căn cứ hoặc thiếu số đo để quyết định. Ba lần lặp là điều kiện tối thiểu cho demo, chưa đủ kết luận độ tin cậy trên mọi dự án.

## 5. Lệnh kiểm tra và bàn giao

Chạy từ checkout chính. Bộ kiểm tra đã chạy ngày 25/12/2026 trước khi sửa runtime, gồm **593 bài AI và 47 bài backend đạt**. Có thay đổi cục bộ ngoài `6710638`, đặc biệt ở runner, gateway và delegation. Ghi lại bản build và đo lại đối chứng trước khi so sánh. Các lệnh này chưa kiểm tra provider live hoặc PostgreSQL.

```bash
(cd ai && .venv/bin/python -m pytest -q -m 'not live_provider' \
  tests/test_context_replay.py tests/test_checkout_history.py tests/test_work_t9.py tests/test_work_review.py \
  tests/runtime/test_tool_loop_history.py tests/runtime/test_tool_loop_budget.py \
  tests/runtime/test_evidence_sets.py tests/runtime/test_delegate_agent_v2.py \
  tests/test_openai_tool_gateway.py \
  src/work_management_ai/agents/orchestrator/tests/test_work_projection.py \
  src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py)
(cd backend && .venv/bin/python -m pytest -q tests/test_orchestrator_driver_admission.py)
```

Khi triển khai, bổ sung test mới vào bộ trên. Chạy thêm tích hợp với PostgreSQL thử nghiệm riêng đã migrate và cấu hình cho backend.

```bash
(cd backend && RUN_POSTGRES_INTEGRATION=1 .venv/bin/python -m pytest -q \
  tests/test_orchestrator_session_log_integration.py \
  tests/test_orchestrator_usage_integration.py \
  tests/test_orchestrator_tool_loop_worker_integration.py)
```

**Bàn giao từng phần** · Mỗi phần kèm mã nguồn, kiểm thử, kết quả đối chứng và cách tắt riêng. Ghi rõ thay đổi với hợp đồng cũ, giới hạn chưa giải quyết và quyết định tiếp tục hay dừng. Báo cáo thử nghiệm đặt cạnh kế hoạch này.

**Tài liệu tham chiếu** · Áp dụng nguyên tắc tách vòng lặp và quyền thực thi trong tài liệu cục bộ `docs/research/agentic-ai-design.md`. Tham khảo cách giữ phần gần nhất của [OpenClaw](https://docs.openclaw.ai/concepts/compaction) và cách đo theo tuyến của [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md). Chọn ngưỡng bằng số đo WorkAgentive.
