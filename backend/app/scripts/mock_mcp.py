"""Run only on loopback with python -m app.scripts.mock_mcp."""

import uvicorn
from fastapi import FastAPI
from mcp.server import Server

from app.modules.mcp.api.server import create_local_app
from app.modules.mcp.application.fixture import call_tool, list_tools


def create_app() -> FastAPI:
    server = Server[dict[str, object]](
        "WorkAgentive Mock", on_list_tools=list_tools, on_call_tool=call_tool
    )
    return create_local_app(server)


if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=8000)
