# DeepSeek Harness, OpenClaw và cách đưa bằng chứng vào bước rà soát Work

29/12/2026 · Đọc mã nguồn và tài liệu công khai, đo ngoại tuyến trên [12 lượt H10 D và H11](work-h10-h11-primalabs.csv).

**Cả hai dự án đều có công cụ gửi JSON dạng văn bản cho mô hình.** Điểm đáng áp dụng cho WorkAgentive là quyết định riêng từng loại dữ liệu cần cho mô hình thấy gì. Câu hỏi, bằng chứng và bản nháp có vai trò khác nhau. Đặc biệt, khi yêu cầu mô hình trích dẫn chính xác, cách trình bày bản nháp và cách kiểm chứng vị trí sửa đều quan trọng.

## 1. DeepSeek Harness

Đọc mã tại [a27af8b](https://github.com/deepseek-ai/deepseek-harness/tree/a27af8b2726eccfcbdbffc1c79b5100248bb81bc). Đây là phần mềm điều phối agent. Việc gọi DeepSeek qua OpenRouter trong WorkAgentive không tự động đưa các cơ chế của Harness vào ứng dụng.

- **Vòng lặp.** Mỗi bước dựng thông điệp từ lịch sử phiên cùng các công cụ được phép hiển thị. Khi mô hình gọi công cụ, hệ thống kiểm tra, thực thi và ghi nhận kết quả để mô hình tiếp tục. Kết quả có vai trò `tool` và mã lời gọi tương ứng trong biểu diễn nội bộ. [Agent loop](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/core/agent-loop/README.md#what-a-step-does) · [ToolResultMessage](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/llm/llm/src/message.ts#L197-L205)
- **Dữ liệu và cách trình bày.** Runtime kiểm tra giá trị trả về theo schema rồi gọi `output.render` để tạo nội dung cho mô hình. Công cụ có thể tạo metadata riêng cho giao diện. Hợp đồng còn phân biệt giá trị dùng trong lúc thực thi với nội dung ghi vào lịch sử. [Hợp đồng](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/core/tools/src/contracts.ts#L18-L26) · [Xử lý kết quả](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/core/tools/src/pipeline.ts#L652-L675) · [Phạm vi lưu trữ](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/core/tools/src/contracts.ts#L458-L465)
- **Định dạng theo công cụ.** Công cụ đọc tệp trình bày đường dẫn, văn bản theo số dòng và vị trí đọc tiếp. Công cụ hỏi người dùng trả về JSON dạng chuỗi chứa các câu trả lời. [Đọc tệp](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/fs/tool-fs/src/read-render.ts#L172-L190) · [Hỏi người dùng](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/interaction/tool-ask-user/src/index.ts#L81-L99)
- **Kết quả dài.** Khi bật chính sách giới hạn tương ứng, mô hình có thể nhận phần đầu, phần cuối và hướng dẫn lấy lại nội dung đầy đủ. Giới hạn này độc lập với việc công cụ nguồn đã lược bớt dữ liệu từ trước. [Spill policy](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/spill/spill-policy/README.md#what-the-model-sees)
- **Giao việc.** Lời gọi khởi tạo agent con trả xác nhận đã khởi động. Kết quả đến sau qua thông báo hoàn thành. Một agent con mới cần nhiệm vụ đủ ngữ cảnh, còn kiểu fork có thể sử dụng lịch sử kế thừa. [Cơ chế giao việc](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/subagent/tool-subagent/README.md#result-acknowledgement)

## 2. OpenClaw

Đọc mã tại [86787f2](https://github.com/openclaw/openclaw/tree/86787f24c5cbbffb67cb54e007c7f98c65a28528). Các ví dụ bên dưới thuộc runtime và adapter cụ thể. Plugin hoặc nhà cung cấp khác có thể chọn cách biểu diễn khác.

- **Vòng lặp.** Runtime dựng context, gọi mô hình, thực thi công cụ và lưu lịch sử. Với giao thức gọi công cụ gốc ở adapter OpenAI Chat Completions, kết quả lấy từ `content` và gắn `tool_call_id`. [Agent loop](https://docs.openclaw.ai/concepts/agent-loop) · [Adapter](https://github.com/openclaw/openclaw/blob/86787f24c5cbbffb67cb54e007c7f98c65a28528/packages/ai/src/openai-completions-messages.ts#L320-L356)
- **Dữ liệu và cách trình bày.** `textResult` nhận riêng văn bản và `details`. `jsonResult` chuyển payload sang chuỗi JSON rồi giữ cả payload trong `details`. Hai phần có thể chứa cùng thông tin. Đây không phải cơ chế tự động che dữ liệu nhạy cảm. [Hàm tạo kết quả](https://github.com/openclaw/openclaw/blob/86787f24c5cbbffb67cb54e007c7f98c65a28528/src/agents/tools/tool-results.ts#L10-L24)
- **Ví dụ thực tế.** `web_fetch` loại các trường như thời gian lấy dữ liệu, độ dài thô và thời gian xử lý trước khi gửi phần còn lại dưới dạng JSON. `session_status` tạo văn bản trạng thái. `sessions_list` có thể bỏ nội dung xem trước và giảm số hàng trả về để vừa ngân sách. [Web fetch](https://github.com/openclaw/openclaw/blob/86787f24c5cbbffb67cb54e007c7f98c65a28528/src/agents/tools/web-fetch.ts#L925-L934) · [Session status](https://github.com/openclaw/openclaw/blob/86787f24c5cbbffb67cb54e007c7f98c65a28528/src/agents/tools/session-status-tool.ts#L810-L825) · [Sessions list](https://github.com/openclaw/openclaw/blob/86787f24c5cbbffb67cb54e007c7f98c65a28528/src/agents/tools/sessions-list-tool.ts#L745-L776)
- **Context và agent con.** Danh sách kỹ năng cung cấp mô tả ngắn. Agent có thể đọc chi tiết khi cần. Khi bật tính năng cắt bớt kết quả cũ, bản gửi mô hình có thể ngắn hơn lịch sử lưu. Theo mặc định, agent con có phiên riêng và trả kết quả cho agent cha tổng hợp. [Context](https://docs.openclaw.ai/concepts/context) · [Session pruning](https://docs.openclaw.ai/concepts/session-pruning) · [Subagents](https://docs.openclaw.ai/tools/subagents)
- **Phục hồi.** Tài liệu mô tả trường hợp mô hình kết thúc mà không trả lời. OpenClaw có thể yêu cầu trả lời thêm một lần từ kết quả đã có, tránh gọi lại công cụ. Đây là trường hợp riêng, không chứng minh OpenClaw tự sửa được trích dẫn sai của H11. [Cách kết thúc lượt](https://github.com/openclaw/openclaw/blob/86787f24c5cbbffb67cb54e007c7f98c65a28528/docs/concepts/agent-loop.md#L116-L133)

## 3. Liên hệ với lỗi trích dẫn

Công cụ sửa tệp của hai dự án cho thấy hai lựa chọn. [DeepSeek str_replace_editor](https://github.com/deepseek-ai/deepseek-harness/blob/a27af8b2726eccfcbdbffc1c79b5100248bb81bc/packages/fs/tool-str-replace-editor/README.md#L49-L55) yêu cầu chuỗi cũ xuất hiện đúng một lần. [OpenClaw edit-diff](https://github.com/openclaw/openclaw/blob/86787f24c5cbbffb67cb54e007c7f98c65a28528/src/agents/sessions/tools/edit-diff.ts#L447-L546) ưu tiên khớp chính xác rồi mới thử chuẩn hóa có giới hạn, kiểm tra tính duy nhất, ranh giới và chồng lấn. Đây là ví dụ về sửa tệp. Không có căn cứ để coi chúng là quy trình kiểm chứng mọi câu trả lời của hai hệ thống.

Trong WorkAgentive, [WorkEvidenceProjection](../../src/work_management_ai/agents/orchestrator/work_projection.py#L725) đã tạo dữ liệu riêng cho mô hình. [Runner](../../src/work_management_ai/agents/orchestrator/runner.py#L1975) dùng bằng chứng đang hiển thị để tạo một lượt rà soát riêng và bỏ danh sách công cụ nghiệp vụ ở lượt đó. [WorkReview.items](../../src/work_management_ai/agents/orchestrator/work_review.py#L321) đóng gói câu hỏi, bằng chứng, bản nháp và các trường bổ sung thành một chuỗi JSON trong thông điệp `user`. Bản nháp có bảng xác minh đã được đánh số dòng. [WorkReview.apply](../../src/work_management_ai/agents/orchestrator/work_review.py#L352) dùng số dòng cho vùng bảng và dự báo, còn các sửa đổi nhỏ vẫn phải khớp nguyên văn.

[Ba lỗi đầu ra của benchmark](work-h10-h11-primalabs.md#phân-tích-các-câu-chưa-đạt) đều tái hiện được khi áp dụng quyết định đã lưu. Hai lượt trích đoạn không tồn tại. Lượt còn lại trả về `&quot;` trong khi bản nháp có dấu ngoặc kép. JSON biểu diễn dấu này bằng `\"` bên trong chuỗi. Không có `&quot;` trong cả 12 thông điệp đầu vào được dựng lại. Giải mã HTML chỉ giải thích được một trường hợp. Chưa thể kết luận định dạng JSON gây ra lỗi.

## 4. Đo trên dữ liệu WorkAgentive

Dùng [sáu cặp trên PrimaLabs](work-h10-h11-primalabs.md), cùng [câu hỏi H7](work-h7-answer-accuracy.md#tiêu-chí). Dựng lại thông điệp thứ hai của `WorkReview.items` bằng mã tương ứng mỗi bản, bản nháp, bằng chứng, phạm vi đã lưu và bảng điểm tạo từ các tham chiếu đã xác minh. Đối chiếu nội dung bản nháp và bằng chứng với bản ghi. Đếm byte UTF-8 sau khi chuyển thành chuỗi JSON với `ensure_ascii=False`, trước lớp đóng gói HTTP. Tỷ lệ tính trên tổng số byte, chỉ tính giá trị từng trường, không cộng tên khóa vào tử số.

| Thành phần | H10 D, 6 lượt | H11, 6 lượt | Cả 12 lượt |
|---|---:|---:|---:|
| Toàn bộ nội dung thông điệp rà soát mang vai trò user | 140.837 | 147.890 | 288.727 |
| Bằng chứng và metadata trong observations | 114.645 | 122.850 | 237.495 |
| Bản nháp | 14.960 | 15.875 | 30.835 |
| Bảy cờ work_request | 0 | 1.022 | 1.022 |

**Bằng chứng chiếm 82,26% và bản nháp chiếm 10,68%** tổng số byte. Bảy cờ chỉ chiếm **0,69%** thông điệp của H11. Phép đo không bao gồm system prompt, schema công cụ giao việc, lịch sử các bước trước hoặc schema đầu ra. Cờ nhỏ vẫn có thể ảnh hưởng lớn đến quyết định. Không dùng chênh lệch dung lượng hai bản để ước tính chi phí riêng của H11 vì nội dung điều tra và bản nháp khác nhau.

### Hai thử nghiệm về kích thước

| Cách biểu diễn cùng dữ liệu | Byte UTF-8 | Giảm so với ban đầu |
|---|---:|---:|
| JSON hiện tại | 288.727 | — |
| JSON bỏ khoảng trắng sau dấu phân cách | 276.238 | 4,33% |
| JSON gọn và gom tên trường lặp lại của các hàng bằng chứng | 244.051 | 15,47% |

Ở phép thử cuối, với mỗi danh sách `typed_output.evidence`, lưu danh sách khóa của từng dạng hàng một lần. Mỗi hàng giữ chỉ số của bộ khóa và các giá trị theo thứ tự. Dựng lại từng đối tượng và so sánh với dữ liệu gốc, đủ 12/12 lượt khớp. Dữ liệu lồng bên trong các trường giữ nguyên. Cách biểu diễn thử này chưa được đưa vào ứng dụng. Chưa đo token, chi phí hoặc khả năng mô hình đọc đúng các cột sau biến đổi. Các tệp đầu vào là bản ghi thử nghiệm cục bộ, tệp CSV trong thư mục chỉ chứa số liệu từng lượt.

## 5. Đề xuất thử tiếp

[Báo cáo H12](work-h12-review.md) ghi lại kết quả thử riêng A, B, C và sáu hội thoại qua API sau khảo sát này.

**Ưu tiên chất lượng trích dẫn trước tối ưu dung lượng.** Giữ H10 D làm đối chứng. Thay từng yếu tố độc lập để phân biệt nguyên nhân.

| Phép thử | Chỉ thay đổi | Điều cần kiểm tra |
|---|---|---|
| A · Hiển thị bản nháp | Giữ nguyên bằng chứng, hợp đồng sửa và câu hỏi. Tách bản nháp thành văn bản có số dòng, giữ nguyên dấu câu và xuống dòng. | Model có trích đúng hơn khi không phải đọc bản nháp bên trong chuỗi JSON không? |
| B · Xác định đoạn sửa | Giữ cách trình bày gốc. Đánh mã cho từng đoạn có thể sửa. Model chọn mã đoạn và nguồn bằng chứng, ứng dụng kiểm tra chúng trên đúng phiên bản bản nháp. | Có giảm lỗi trích dẫn mà vẫn giữ được phần trả lời đúng nằm cạnh lỗi không? |
| C · Giảm trường lặp | Chỉ đổi cách biểu diễn bằng chứng. Tận dụng [cơ chế bảng hiện có](../../src/work_management_ai/agents/orchestrator/work_projection.py#L597) khi phù hợp. | Đối chiếu token trên biên nhận, độ trễ, chi phí, điểm 0, trạng thái cũ, nguồn và chiều quan hệ phụ thuộc. |

Giữ dữ liệu người dùng và công cụ ở vai trò dữ liệu, kể cả khi nội dung giả mạo chỉ dẫn hay số dòng. Runtime phải từ chối mã đoạn lạ, phiên bản cũ, vùng chồng lấn và nguồn không được phép. Không tự bỏ qua sửa đổi có trích dẫn sai. Nếu thử phục hồi, giới hạn một lần rà soát lại bằng bằng chứng đã xác minh trong ngân sách hiện có và ghi nhận chi phí riêng.

Chạy đối chứng trên cùng các bản nháp trước khi đo lại hội thoại đầy đủ. Cần gọi lại bước rà soát để đánh giá tác động đến quyết định của mô hình. Dùng lại quyết định cũ chỉ kiểm tra được cách ứng dụng áp dụng quyết định. Giữ các ca có dấu ngoặc kép, đoạn bị bịa, trích dẫn trùng, câu hỏi có giả định, yêu cầu đường đi thật và chi tiết tự thêm. Báo cáo riêng số câu đúng toàn bộ, số lỗi bị từ chối và số sửa sai vẫn được chấp nhận. Mục tiêu của ca H7 vẫn là 6/6 câu đúng toàn bộ.

Phạm vi khảo sát gồm mã và tài liệu của hai dự án, cùng phép đo ngoại tuyến trong WorkAgentive. Chưa chạy trực tiếp hai harness trên tác vụ Sao Mai Checkout, chưa thay đổi mã ứng dụng và chưa gọi thêm API mô hình.
