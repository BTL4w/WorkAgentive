# T58.1 · MCP thử nghiệm trên loopback

Chỉ dùng dữ liệu giả. Entrypoint riêng không cần OAuth, DB hay model. API chính
không mount mock. Không mở tunnel hoặc bind ra mạng. Chạy từ `backend/`.

```bash
uv sync --locked
uv run --locked pytest -q tests/test_mcp_server.py
uv run --locked python -m app.scripts.mock_mcp
```

URL mặc định là `http://127.0.0.1:8000/mcp`. Nếu 8000 đang bận, thay lệnh
cuối bằng lệnh sau và dùng cùng cổng cho cả hai client như bên dưới.

```bash
uv run --locked uvicorn app.scripts.mock_mcp:create_app --factory --host 127.0.0.1 --port 18758
```

## Inspector UI

Trong shell riêng dùng Node 24.22.1 rồi chạy

```bash
npx @modelcontextprotocol/inspector@2.21.0 --web --transport http --server-url http://127.0.0.1:18758/mcp
```

Chỉ mở URL có token trên máy cá nhân. Bật kết nối trong Servers, chọn Tools →
get_task, nhập `11111111-1111-4111-8111-111111111111`, bấm Execute Tool.
Thử lại với `22222222-2222-4222-8222-222222222222` để kiểm tra lỗi không tìm thấy.

## Codex CLI qua app-server

Dùng shell riêng và thư mục cấu hình mới. Đoạn thử gọi trực tiếp công cụ qua
API thử nghiệm của CLI 0.180.0. Không gửi prompt hoặc bắt đầu lượt suy luận.

```bash
export CODEX_HOME="$(mktemp -d)"
codex mcp add workagentive-test --url http://127.0.0.1:18758/mcp
timeout 35 python3 - <<'PY'
import json
import subprocess

with subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE,
                      stdout=subprocess.PIPE, text=True) as proc:
    def call(i, method, **params):
        request = dict(method=method, params=params)
        if i:
            request["id"] = i
        print(json.dumps(request), file=proc.stdin, flush=True)
        if not i:
            return
        for line in proc.stdout:
            reply = json.loads(line)
            if reply.get("id") == i:
                assert "error" not in reply, reply.get("error")
                return reply["result"]
        raise RuntimeError("Codex closed stdout")

    call(1, "initialize", clientInfo=dict(name="smoke", version="1"),
         capabilities=dict(experimentalApi=True))
    call(None, "initialized")
    tid = call(2, "thread/start", ephemeral=True)["thread"]["id"]
    server = "workagentive-test"
    status = call(3, "mcpServerStatus/list", threadId=tid, serverName=server)
    assert "get_task" in status["data"][0]["tools"]
    for i, uid in enumerate(["bad", "11111111-1111-4111-8111-111111111111"], 4):
        result = call(i, "mcpServer/tool/call", threadId=tid, server=server,
                      tool="get_task", arguments={"task_id": uid})
        print(result)
        if i == 4:
            assert result["isError"]
        else:
            assert result["structuredContent"] == json.loads(result["content"][0]["text"])
            assert result["structuredContent"]["id"] == uid
PY
codex mcp remove workagentive-test
```

Xóa riêng thư mục tạm vừa tạo rồi đóng shell. Ngắt kết nối Inspector, đóng tab
và dùng Ctrl+C ở cả Inspector lẫn Uvicorn. Kiểm tra cổng thử bằng `ss -ltnp`.
Giữ nguyên các dịch vụ đã chạy từ trước.

## Kết quả ngày 02/01/2027

Python 3.13.14, FastAPI 0.140.3, MCP SDK 2.4.1. Đã đối chiếu phương thức
và phiên bản trên server tại cổng 18758. Cả hai client đều liệt kê và gọi
được get_task. Text JSON và structuredContent khớp nhau.

| Client | Đề nghị → chấp nhận | Kết quả |
| --- | --- | --- |
| Codex CLI 0.180.0 | 2025-06-18 → 2025-06-18 | Từ chối UUID sai rồi đọc được mẫu |
| Inspector Web 2.21.0, Node 24.22.1, Chromium | 2025-11-25 → 2025-11-25 | Đọc được mẫu và báo không tìm thấy UUID khác |
| ASGI qua SDK | 2026-07-28 → 2026-07-28 | server/discover và tools/list thành công, metadata lệch bị từ chối |
| ASGI qua SDK | 2099-01-01 → từ chối | HTTP 400, mã -32022 |

```json
{"id":"11111111-1111-4111-8111-111111111111","title":"Kiểm tra giao diện đăng nhập","status":"IN_PROGRESS","version":1}
```

POST /mcp trả trực tiếp, không redirect. Transport stateless trả 405 khi
Inspector thử mở luồng GET riêng. Các lời gọi POST vẫn hoạt động. Chưa thử
OAuth, dữ liệu thật hoặc phiên có model.
