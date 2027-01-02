"""Same-origin account linking. Pending PKCE handshakes live in one pilot worker."""

import base64
import hashlib
import secrets
from dataclasses import dataclass
from html import escape
from time import monotonic
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError

from app.modules.identity.api.dependencies import ActorDependency
from app.modules.mcp.application.access import Access

ROOT = "/api/v1/mcp"
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}


@dataclass(frozen=True)
class Pending:
    verifier: str
    expires: float
    session: bytes
    membership: UUID
    client: str


def grant_routes(access: Access) -> APIRouter:
    config = access.settings
    origin = config.mcp_resource.removesuffix("/mcp")
    callback = origin + ROOT + "/callback"
    pending: dict[str, Pending] = {}
    router = APIRouter(prefix=ROOT, include_in_schema=False)

    def session_hash(request: Request) -> bytes:
        return hashlib.sha256(request.cookies[config.session_cookie_name].encode()).digest()

    def check_origin(request: Request) -> None:
        if request.headers.getlist("origin") != [origin]:
            raise HTTPException(403)

    async def grants(actor: ActorDependency) -> HTMLResponse:
        rows = await access.grants.active(actor)
        html = f'<meta charset="utf-8"><h1>Quyền MCP · {escape(actor.organization_name)}</h1>'
        for g in rows:
            html += (
                f'<form method="post" action="{ROOT}/revoke/{g.id}">'
                f"{escape(g.client_id)} · {escape(g.subject)} · {escape(' '.join(g.scopes))}"
                f" · {g.expires_at.isoformat()} <button>Ngắt liên kết</button></form>"
            )
        for i, c in enumerate(config.mcp_client_ids):
            html += (
                f'<form method="post" action="{ROOT}/link/{i}">'
                f"<button>Liên kết {escape(c)} · work:read</button></form>"
            )
        return HTMLResponse(html, headers=HEADERS)

    async def revoke(request: Request, actor: ActorDependency, grant_id: UUID) -> RedirectResponse:
        check_origin(request)
        await access.grants.revoke(actor, grant_id)
        return RedirectResponse(ROOT + "/grants", 303, headers=HEADERS)

    async def link(request: Request, actor: ActorDependency, index: int) -> RedirectResponse:
        check_origin(request)
        if not 0 <= index < len(config.mcp_client_ids):
            raise HTTPException(404)
        now = monotonic()
        for k in list(pending):
            if pending[k].expires <= now:
                del pending[k]
        if len(pending) >= 512:
            raise HTTPException(429)
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        pending[state] = Pending(
            verifier,
            now + 300,
            session_hash(request),
            actor.membership_id,
            config.mcp_client_ids[index],
        )
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        params = urlencode(
            dict(
                response_type="code",
                client_id=config.mcp_link_client,
                redirect_uri=callback,
                scope="work:read",
                resource=config.mcp_resource,
                state=state,
                code_challenge=challenge,
                code_challenge_method="S256",
                prompt="login",
            )
        )
        return RedirectResponse(config.mcp_issuer + "/auth?" + params, 303, headers=HEADERS)

    async def complete(
        request: Request, actor: ActorDependency, state: str, code: str
    ) -> RedirectResponse:
        p = pending.pop(state, None)
        if (
            not p
            or p.expires <= monotonic()
            or p.session != session_hash(request)
            or p.membership != actor.membership_id
        ):
            raise HTTPException(400)
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
                response = await client.post(
                    config.mcp_issuer + "/token",
                    data=dict(
                        grant_type="authorization_code",
                        client_id=config.mcp_link_client,
                        redirect_uri=callback,
                        code=code,
                        code_verifier=p.verifier,
                        resource=config.mcp_resource,
                    ),
                )
                response.raise_for_status()
                token = response.json()["access_token"]
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise HTTPException(502) from None
        identity = await access.tokens.authenticate(token, link=True)
        if not identity or "work:read" not in identity.scopes:
            raise HTTPException(403)
        try:
            await access.grants.link(actor, identity.subject, p.client)
        except IntegrityError:
            raise HTTPException(409) from None
        return RedirectResponse(ROOT + "/grants", 303, headers=HEADERS)

    router.add_api_route("/grants", grants, methods=["GET"])
    router.add_api_route("/revoke/{grant_id}", revoke, methods=["POST"])
    router.add_api_route("/link/{index}", link, methods=["POST"])
    router.add_api_route("/callback", complete, methods=["GET"])
    return router
