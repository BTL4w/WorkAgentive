"""Local Streamable HTTP transport for the development server."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.routing import Route


def create_local_app(server: Server[dict[str, object]]) -> FastAPI:
    manager = StreamableHTTPSessionManager(
        server,
        stateless=True,
        json_response=True,
        security_settings=TransportSecuritySettings(
            allowed_hosts=["127.0.0.1:*"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
        ),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        async with manager.run():
            yield

    return FastAPI(
        routes=[Route("/mcp", manager.asgi_app)],
        lifespan=lifespan,
        openapi_url=None,
    )
