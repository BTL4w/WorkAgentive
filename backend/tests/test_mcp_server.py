"""Exercise the official SDK over ASGI and a real loopback socket."""

import json
import socket
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.scripts.mock_mcp import create_app as mock_app

URL = "http://127.0.0.1:8000"
ACCEPT = {"Accept": "application/json, text/event-stream"}
ID = "11111111-1111-4111-8111-111111111111"
CLIENT = {"name": "test", "version": "1"}
MODERN = "2026-07-28"


def rpc(method: str, **params: object) -> dict[str, object]:
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def test_main_app_has_no_mock() -> None:
    app = create_app(Settings(environment="test"))
    with TestClient(app) as client:
        assert client.post("/mcp", follow_redirects=False).status_code == 404


@pytest.mark.parametrize("version", ["2025-06-18", "2025-11-25"])
def test_initialize(version: str) -> None:
    with TestClient(mock_app(), base_url=URL) as client:
        response = client.post(
            "/mcp",
            headers=ACCEPT,
            json=rpc("initialize", protocolVersion=version, clientInfo=CLIENT, capabilities={}),
            follow_redirects=False,
        )
        assert response.status_code == 200
        assert response.json()["result"]["protocolVersion"] == version


def test_discovery_and_per_request_metadata() -> None:
    with TestClient(mock_app(), base_url=URL) as client:

        def post(method: str, version: str, meta_version: str):
            return client.post(
                "/mcp",
                headers={**ACCEPT, "Mcp-Method": method, "Mcp-Protocol-Version": version},
                json=rpc(
                    method,
                    _meta={
                        "io.modelcontextprotocol/protocolVersion": meta_version,
                        "io.modelcontextprotocol/clientInfo": CLIENT,
                        "io.modelcontextprotocol/clientCapabilities": {},
                    },
                ),
            )

        discovery = post("server/discover", MODERN, MODERN)
        assert MODERN in discovery.json()["result"]["supportedVersions"]
        listing = post("tools/list", MODERN, MODERN)
        assert listing.json()["result"]["tools"][0]["name"] == "get_task"
        assert post("tools/list", MODERN, "2025-06-18").status_code == 400
        unsupported = post("server/discover", "2099-01-01", "2099-01-01")
        assert unsupported.status_code == 400
        assert unsupported.json()["error"]["code"] == -32022


def test_get_task_contract_and_recovery() -> None:
    with TestClient(mock_app(), base_url=URL, headers=ACCEPT) as client:
        listing = client.post("/mcp", json=rpc("tools/list"))
        (tool,) = listing.json()["result"]["tools"]
        assert tool["name"] == "get_task"
        assert tool["annotations"]["readOnlyHint"]
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["inputSchema"]["properties"]["task_id"]["format"] == "uuid"
        for args, message in [
            ({}, "UUID"),
            ({"task_id": "bad"}, "UUID"),
            ({"task_id": ID, "actor": "admin"}, "UUID"),
            ({"task_id": "22222222-2222-4222-8222-222222222222"}, "not found"),
        ]:
            response = client.post("/mcp", json=rpc("tools/call", name="get_task", arguments=args))
            result = response.json()["result"]
            assert result["isError"]
            assert message in result["content"][0]["text"]

        valid = rpc("tools/call", name="get_task", arguments={"task_id": ID})
        assert client.post("/mcp", json=valid).json()["result"]["structuredContent"]["id"] == ID


def test_reject_external_origin() -> None:
    with TestClient(mock_app(), base_url=URL, headers=ACCEPT) as client:
        response = client.post(
            "/mcp", json=rpc("tools/list"), headers={"Origin": "https://example.org"}
        )
        assert response.status_code == 403


def test_loopback_http() -> None:
    # Pass a listening socket so parallel runs cannot race for a free port.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        fd = sock.fileno()
        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.scripts.mock_mcp:create_app",
                "--factory",
                "--fd",
                str(fd),
            ],
            cwd=Path(__file__).resolve().parents[1],
            pass_fds=(fd,),
        ) as process:
            try:
                response = httpx.post(
                    f"http://127.0.0.1:{sock.getsockname()[1]}/mcp",
                    headers=ACCEPT,
                    json=rpc("tools/call", name="get_task", arguments={"task_id": ID}),
                    timeout=10,
                    trust_env=False,
                )
                assert response.status_code == 200
                result = response.json()["result"]
                assert (
                    result["structuredContent"]
                    == json.loads(result["content"][0]["text"])
                    == {
                        "id": ID,
                        "title": "Kiểm tra giao diện đăng nhập",
                        "status": "IN_PROGRESS",
                        "version": 1,
                    }
                )
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    raise
