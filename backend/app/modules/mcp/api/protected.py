"""Bounded, stateless HTTP gateway for the authenticated MCP fixture."""

import asyncio
import json
import logging
from contextvars import ContextVar
from time import monotonic
from typing import Any, cast
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from mcp import types
from mcp.server import Server, ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from app.core.config import Settings
from app.core.database import create_session_factory
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.mcp.api.grants import grant_routes
from app.modules.mcp.application import fixture
from app.modules.mcp.application.access import SCOPES, Access

log = logging.getLogger("uvicorn.error.mcp")
METADATA = "/.well-known/oauth-protected-resource/mcp"
_allowed = ContextVar("fixture_read", default=False)


async def listing(
    ctx: ServerRequestContext[dict[str, object]], params: types.PaginatedRequestParams | None
) -> types.ListToolsResult:
    if not _allowed.get():
        return types.ListToolsResult(tools=[])
    return await fixture.list_tools(ctx, params)


async def call(
    ctx: ServerRequestContext[dict[str, object]], params: types.CallToolRequestParams
) -> types.CallToolResult:
    if not _allowed.get():
        return fixture.error("Forbidden")
    return await fixture.call_tool(ctx, params)


class Gateway:
    def __init__(self, access: Access):
        self.access = access
        config = access.settings
        self.host = urlsplit(config.mcp_resource).netloc
        self.challenge = (
            f'Bearer resource_metadata="{config.mcp_resource[:-4]}{METADATA}", scope="work:read"'
        )
        self.manager = StreamableHTTPSessionManager(
            Server[dict[str, object]]("WorkAgentive", on_list_tools=listing, on_call_tool=call),
            stateless=True,
            json_response=True,
            security_settings=TransportSecuritySettings(
                allowed_hosts=[self.host], allowed_origins=config.mcp_origins
            ),
        )
        self.window = monotonic()
        self.counts: dict[str, int] = {}

    def limited(self, key: str) -> bool:
        if monotonic() - self.window >= 60:
            self.window = monotonic()
            self.counts.clear()
        if key not in self.counts and len(self.counts) >= 4096:
            return True
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key] > 120

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        start = monotonic()
        audit = {"request_id": request.state.request_id, "tool": "-", "grant": "-", "actor": "-"}
        messages: list[Message] = []
        status = 500
        try:
            async with asyncio.timeout(10):
                status = await self.dispatch(request, audit, messages)
        except TimeoutError:
            status = 504
            messages.clear()
        finally:
            log.info(
                "mcp %s decision=%s status=%d elapsed_ms=%.1f",
                audit,
                "allow" if status < 400 else "deny",
                status,
                (monotonic() - start) * 1000,
            )
        if messages:
            for message in messages:
                await send(message)
        else:
            headers: dict[str, str] = {}
            if status == 401:
                headers["WWW-Authenticate"] = self.challenge
            if status == 403 and audit.get("error") == "insufficient_scope":
                headers["WWW-Authenticate"] = self.challenge + ', error="insufficient_scope"'
            await Response(status_code=status, headers=headers)(scope, receive, send)

    async def dispatch(self, req: Request, audit: dict[str, str], messages: list[Message]) -> int:
        origins = req.headers.getlist("origin")
        cfg = self.access.settings
        if (
            req.headers.getlist("host") != [self.host]
            or req.url.scheme != urlsplit(cfg.mcp_resource).scheme
            or (origins and (len(origins) != 1 or origins[0] not in cfg.mcp_origins))
        ):
            return 403
        if self.limited(req.client.host if req.client else "-"):
            return 429
        auth = req.headers.getlist("authorization")
        if len(auth) != 1 or auth[0][:7].lower() != "bearer " or len(auth[0]) > 16384:
            return 401
        identity = await self.access.tokens.authenticate(auth[0][7:])
        if not identity:
            return 401
        if req.method != "POST":
            return 405
        body = bytearray()
        async for chunk in req.stream():
            if len(body) + len(chunk) > 65536:
                return 413
            body.extend(chunk)
        try:
            rpc = json.loads(body.decode())
        except (ValueError, RecursionError):
            return 400
        if not isinstance(rpc, dict):
            return 400
        rpc = cast(dict[str, Any], rpc)
        method = rpc.get("method")
        if method == "tools/call":
            params = rpc.get("params")
            audit["tool"] = (
                "get_task"
                if isinstance(params, dict)
                and cast(dict[str, Any], params).get("name") == "get_task"
                else "unknown"
            )
        elif method == "tools/list":
            audit["tool"] = "tools/list"

        grant = await self.access.grants.lookup(identity.subject, identity.client)
        if not grant:
            audit["error"] = "no_grant"
            return 403
        audit.update(grant=str(grant.id), actor=str(grant.user_id))
        permissions = await self.access.permissions(grant, identity)
        if permissions is None:
            audit["error"] = "inactive_actor"
            return 403
        if not identity.scopes.intersection(grant.scopes):
            audit["error"] = "insufficient_scope"
            return 403
        allowed = "work:read" in permissions
        if method == "tools/call" and not allowed:
            audit["error"] = "forbidden"
            return 403

        async def replay() -> Message:
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        async def capture(message: Message) -> None:
            messages.append(message)

        reset = _allowed.set(allowed)
        try:
            await self.manager.asgi_app(req.scope, replay, capture)
        finally:
            _allowed.reset(reset)
        return int(messages[0]["status"])


def mount(app: FastAPI, config: Settings, engine: AsyncEngine) -> StreamableHTTPSessionManager:
    sessions = create_session_factory(engine)
    access = Access(
        config, sessions, CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
    )
    gateway = Gateway(access)
    app.router.routes.append(Route("/mcp", gateway))
    app.include_router(grant_routes(access))

    async def metadata() -> dict[str, object]:
        return dict(
            resource=config.mcp_resource,
            authorization_servers=[config.mcp_issuer],
            scopes_supported=sorted(SCOPES),
            bearer_methods_supported=["header"],
        )

    app.add_api_route(METADATA, metadata, include_in_schema=False)
    return gateway.manager
