# T45 · Chạy Codex Proxy cùng WorkAgentive

Chỉ dùng cho phát triển với dữ liệu demo. Bản [Codex Proxy e95c070](https://github.com/icebear0828/codex-proxy/tree/e95c070bb79b884c445e513ded6d43043e6a1dd2) ghi điều kiện phi thương mại. Chưa xác minh chính sách lưu dữ liệu tương đương OpenRouter. Lệnh gọi thật dùng hạn mức tài khoản Codex.

## Thiết lập trên máy mới

Đã thử trên Linux x86-64 dùng glibc, Node.js 24.18.1, npm, Git, trình biên dịch C/C++ và Rust stable có Cargo. Cần công cụ chạy dự án gồm uv, Corepack và Docker Compose. Từ thư mục gốc, kiểm tra phiên CLI và cài bản đã ghim một lần.

```bash
codex login status
make codex-proxy-install
test -f .env || cp .env.example .env
```

Nếu chưa đăng nhập, dùng `codex login`. Trình cài dùng lockfile của proxy để biên dịch TypeScript và thư viện TLS native vào `~/.local/share/workagentive/codex-proxy/e95c070`. Mỗi lần chạy lại, trình cài kiểm tra thư viện hiện có. Nếu cài đặt hỏng hoặc đổi phiên bản Node gây lỗi ABI, dừng dịch vụ và di chuyển thư mục phiên bản cũ trước khi cài lại.

Đặt các biến sau trong `.env` ở thư mục gốc. Thay giá trị cũ nếu biến đã tồn tại. Tạo khóa riêng bằng `openssl rand -hex 32` và điền vào `APP_CODEX_PROXY_API_KEY`. Giữ tệp ở quyền 600. Không đưa token đăng nhập Codex vào biến này.

```dotenv
APP_AI_PROVIDER=codex_proxy
APP_AI_MODEL=gpt-6-luna
APP_AI_SMALLER_LLM_MODEL=gpt-6-luna
APP_CODEX_PROXY_AUTOSTART=true
APP_CODEX_PROXY_URL=http://127.0.0.1:8080/v1
```

## Chạy hằng ngày

```bash
make dev
```

Sau bước cài phụ thuộc, migration và seed PostgreSQL, trình chạy khởi động Redis nếu URL trỏ đến localhost hoặc 127.0.0.1. Sau khi proxy báo đã mở cổng, FastAPI, Next.js và worker khởi động. Cấu hình tenant của worker vẫn áp dụng. Các tiến trình nhận cấu hình theo thứ tự ưu tiên biến môi trường, `.env` gốc rồi `backend/.env`. Dùng `make dev-codex APP_AI_MODEL=gpt-6.1-terra` để thử Terra cho model chính. Mở hội thoại mới sau khi đổi model.

Nhấn Ctrl+C để dừng các tiến trình của phiên. PostgreSQL và Redis vẫn chạy cho đến khi dừng bằng Docker Compose. Nếu cổng proxy bận, hãy chọn cổng trống hoặc đặt `APP_CODEX_PROXY_AUTOSTART=false` để dùng [máy chủ tự quản lý](parallel-agent-t44.md). Chế độ tự khởi động chỉ áp dụng cho `make dev` trên máy chủ, bao gồm các lệnh gọi qua `make up` và `make dev-codex`. Nó không mở cổng ra mạng để phục vụ container.

- Proxy chỉ lắng nghe trên 127.0.0.1, nhận POST có Bearer key tại `/v1/chat/completions` cho Luna và Terra. Không có dashboard, API quản trị hoặc cơ chế chuyển sang OpenRouter khi lỗi.
- Proxy đọc access token từ `$CODEX_HOME/auth.json` hoặc `~/.codex/auth.json`. Mỗi yêu cầu đọc lại tệp để nhận phiên mới từ CLI. Tài khoản chỉ nằm trong bộ nhớ của proxy. Khi phiên hết hạn, đăng nhập lại qua CLI. Cấu hình CLI chỉ dùng kho khóa hệ điều hành và không có tệp này chưa được hỗ trợ.
- Ở bản đã ghim, trường `user` của Chat Completions đặt định danh hội thoại nội bộ. Proxy có thể tự nối phản hồi từ yêu cầu trước nếu hai lời nhắc có chung phần đầu. Trình chạy cấp UUID mới cho từng yêu cầu. WorkAgentive tiếp tục quản lý và gửi lịch sử đã chọn.
- Khi nhận HTTP 429, kiểm tra hạn mức và thời gian đặt lại của tài khoản. Giới hạn token đầu ra vẫn có thể bị proxy bỏ qua. Gateway kiểm tra lại trước khi sử dụng kết quả, nhưng token đã sinh có thể đã tiêu hao hạn mức.

## Kiểm tra ngày 01/01/2027

Đã thử cài mới trong thư mục riêng và kiểm tra lại bản cài cố định. Chạy `make dev` với PostgreSQL demo và Redis riêng. Next.js và FastAPI trả HTTP 200, worker khởi động và Ctrl+C giải phóng các cổng. Ở lần khởi động thứ hai với cổng 8080, đăng nhập demo thành công. Khi chủ động dừng proxy, trình chạy cũng dừng các dịch vụ ứng dụng. Proxy từ chối khóa sai (401), model ngoài danh sách (400) và đường dẫn quản trị (404). Một lần khởi động ban đầu thất bại do tệp thực thi FastAPI còn trỏ đến tên thư mục cũ. Chạy `uv sync --locked --reinstall-package fastapi` từ `backend` đã sửa đường dẫn trên máy này.

### Streaming và hạn mức

Gửi yêu cầu in các số từ 1 đến 60, đo từ lúc bắt đầu yêu cầu HTTP đến phần `delta.content` đầu tiên khác rỗng và đến dấu kết thúc SSE. Mỗi lượt trả đúng 60 số qua 119 đoạn, có `[DONE]`, 39 token vào và 123 token ra. Thời gian tính bằng giây, mỗi ô là một mẫu.

| Model | Đoạn đầu khi dùng khóa mặc định của proxy | Kết thúc | Đoạn đầu với UUID riêng | Kết thúc |
|---|---:|---:|---:|---:|
| Luna | 2,121 | 4,313 | 1,177 | 3,341 |
| Terra | 1,937 | 3,172 | 1,431 | 2,726 |

Kiểm tra riêng qua [gateway xem trước](ablation/parallel_t43.py) cho kết quả `75%` khớp câu trả lời cuối trên cả hai model. Với khóa tự suy ra, hai lượt cùng dữ liệu Luna báo lần lượt 674 và 773 token vào. Sau khi cấp UUID riêng, cả hai lượt báo 674. Đây là lý do phòng ngừa việc nối phiên, chưa đủ để kết luận đã có rò rỉ dữ liệu.

Đặt giới hạn 100 ms cho một yêu cầu Luna qua gateway. Nhận `ModelTimeoutError` sau khoảng 120 ms ở bản cuối. Lượt xem trước tiếp theo hoàn tất sau 2,184 giây. Việc dừng chờ ở ứng dụng không đảm bảo phía cung cấp chưa dùng hạn mức. Các kiểm thử ngoại tuyến mô phỏng riêng HTTP 429 và lỗi đọc quá hạn.

Hai cặp phép đo SSE nhận được các header `x-codex-primary-used-percent` và `x-codex-secondary-used-percent`. Mức đã dùng tại hai thời điểm lần lượt là 9% và 35% cho cửa sổ 300 phút, 1% và 5% cho cửa sổ 10.080 phút. Đây là số liệu toàn tài khoản trong khi phiên Codex và các thử nghiệm cùng chạy. Không dùng chênh lệch để tính chi phí benchmark.

### Benchmark qua worker

[Biên nhận đã lược bỏ nội dung](parallel-agent-t45.jsonl) dùng cùng năm câu hỏi và cách chấm thủ công của [T43](parallel-agent-t43.md). Hai cấu hình đều dùng provider T44, đường dẫn Chat Completions, TLS native, mức suy luận low, Orchestrator v24 và Work 1.7.0. Mỗi cấu hình có máy chủ proxy chạy xuyên suốt các lượt của cả hai model. Mỗi tổ hợp dùng một bản sao PostgreSQL và namespace Redis riêng. API qua ASGI và worker thực thi công việc thật, không gọi OpenRouter. Ca 4 tiếp tục hội thoại của ca 3. Đối chiếu nội dung các bảng dự án, công việc, phụ thuộc, trở ngại và đánh giá rủi ro trước và sau mỗi lượt.

- `derived` là đợt đầu dùng cách suy ra định danh của proxy. `isolated` là bản cuối cấp UUID cho từng yêu cầu.
- Một yêu cầu Terra ở đợt đầu bị HTTP 503 trước khi tạo lượt 4. Đã kiểm tra cơ sở dữ liệu và tiếp tục từ hội thoại cũ. Luna ở đợt sau cũng gặp lỗi 503 trước ca 1 khi kiểm tra điều kiện tiếp nhận (`AI_ADMISSION_UNAVAILABLE`). Đã thử lại sau khi xác nhận chưa tạo công việc. Các lần bị chặn trước khi gọi model không có biên nhận sử dụng model.
- Đo thời gian từ lúc gửi tin nhắn cho đến khi worker hoàn tất. Các đợt chạy có chồng lấn, gồm cả thời điểm máy đang biên dịch và thử khởi động. Mỗi cấu hình có một mẫu cho mỗi câu hỏi. Không dùng kết quả để kết luận tốc độ hoặc chất lượng thay đổi vì UUID.
- Ước tính credit theo giả định Standard của T43, tính cả token cache như đầu vào thông thường. Không cộng các phép thử streaming và timeout riêng vào bảng.

| Cấu hình | Model | Đạt | Một phần | Lỗi | Trung vị mỗi lượt | Yêu cầu | Token vào / ra | Credit ước tính |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Đầu | Luna | 2 | 2 | 1 | 95,449 s | 41 | 311.873 / 10.728 | 0,9137825 |
| Đầu | Terra | 5 | 0 | 0 | 100,013 s | 33 | 242.826 / 8.360 | 7,1156500 |
| UUID riêng | Luna | 3 | 2 | 0 | 89,790 s | 39 | 298.733 / 9.901 | 0,8705950 |
| UUID riêng | Terra | 5 | 0 | 0 | 84,183 s | 34 | 259.677 / 8.286 | 7,5276750 |

Đã đối chiếu 147 phản hồi HTTP 200 với sổ token của worker. Không còn khoản giữ mở. Hai đợt ước tính tổng cộng 16,4277025 credit.

**Luna đợt đầu.** Đạt ca so sánh và ca không tìm thấy dự án. Ca sandbox dừng với `MODEL_INVALID_OUTPUT` sau 9 phản hồi HTTP 200. Bản rà soát mâu thuẫn về việc đối soát có phải tiền nhiệm trực tiếp của nghiệm thu. Ca trễ năm ngày liệt kê đủ 5 việc gián tiếp nhưng kết luận chỉ có 4 và mô tả sai đường đến lịch sử thanh toán.

**Luna với UUID riêng.** Trong ca so sánh, model báo 7 việc quá hạn ở cả hai dự án, trong khi số đúng là 6 và 8. Trong ca sandbox, model nhận ra đánh giá cũ và nêu đúng callback trực tiếp, nhưng bỏ qua quan hệ từ đối soát đến lịch sử thanh toán và từ lịch sử đến nghiệm thu. Bản rà soát nêu đúng tiến độ, hai nhánh phụ thuộc và ba ưu tiên. Chấm đạt phần nội dung dù lặp bảng ưu tiên. Trong ca trễ năm ngày, gateway từ chối một đợt gọi công cụ không hợp lệ. Lượt này phục hồi, xác định đúng 1 việc trực tiếp và 5 việc gián tiếp, không khẳng định mức trễ thực tế. Cách diễn đạt về hai đường tới nghiệm thu chưa nêu rõ cần cả hai đầu vào. Ca dự án không tìm thấy giới hạn đúng phạm vi truy cập.

**Terra ở cả hai đợt.** Đúng các chỉ số của hai dự án, phân biệt đánh giá rủi ro đã cũ với trở ngại ngân hàng, xác định được cả hai nhánh phụ thuộc trong bản rà soát. Ở ca trễ năm ngày, model kiểm tra lại 11 quan hệ, nêu đúng 1 việc trực tiếp và 5 việc gián tiếp, giải thích vì sao không thể dự báo mức trễ chính xác. Không bịa thông tin về Phoenix Quantum 2099.

## Kiểm tra ngoại tuyến từ thư mục gốc

```bash
node --test scripts/codex-proxy.test.mjs
(cd backend && .venv/bin/python -m pytest -q tests/test_dev_proxy.py tests/test_ai_config.py tests/test_orchestrator_driver_admission.py)
(cd ai && .venv/bin/python -m pytest -q tests/test_parallel_t4{3,4,5}.py tests/test_codex_proxy.py tests/test_openai_tool_gateway.py)
```

Các kiểm thử đối chiếu biên nhận, xác thực cấu hình, kiểm tra vòng đời tiến trình và các nhánh lỗi. Điểm nội dung được đối chiếu từ câu trả lời đã công bố. Pytest không chấm lại nội dung.
