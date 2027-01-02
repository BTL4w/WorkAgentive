"""Exercise the Resource Server through HTTP with an ephemeral issuer key."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from time import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from pwdlib import PasswordHash
from pydantic import ValidationError
from sqlalchemy import delete, update

from app.core.config import Settings
from app.core.database import create_session_factory
from app.main import create_app
from app.modules.audit.adapters.database_models import AuditEventModel
from app.modules.identity.adapters.database_models import AuthSessionModel, UserModel
from app.modules.mcp.adapters.database_models import Grant
from app.modules.mcp.api.protected import METADATA
from app.modules.organization.adapters.database_models import MembershipModel, OrganizationModel
from app.modules.organization.domain.roles import MembershipRole
from tests.test_mcp_server import ACCEPT, ID, URL, rpc

ISSUER = "https://issuer.example.test"
RESOURCE = URL + "/mcp"
ROOT = "/api/v1/mcp"
CALL = rpc("tools/call", name="get_task", arguments={"task_id": ID})


@pytest.mark.parametrize(
    "uri", ["", "http://external.test", "https://bad.test/", "https://*", "https://a@b"]
)
def test_invalid_mcp_config(uri: str) -> None:
    with pytest.raises(ValidationError):
        Settings(
            mcp_server_enabled=True,
            mcp_issuer=uri,
            mcp_resource=RESOURCE,
            mcp_origins=[URL],
            mcp_client_ids=["one"],
        )


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in")
@pytest.mark.asyncio
async def test_mcp_authorization(monkeypatch: pytest.MonkeyPatch) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.PyJWK.from_json(RSAAlgorithm.to_jwk(key.public_key()))

    def signing_key(self: jwt.PyJWKClient, token: str) -> jwt.PyJWK:
        return public

    monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key_from_jwt", signing_key)
    a, b = uuid4(), uuid4()
    settings = Settings(
        environment="test",
        mcp_server_enabled=True,
        mcp_issuer=ISSUER,
        mcp_resource=RESOURCE,
        mcp_origins=[URL],
        mcp_client_ids=["one", "two"],
        local_auth_organization_slug=a.hex,
    )

    def token(**changes: object) -> str:
        claims: dict[str, object] = dict(
            iss=ISSUER,
            aud=RESOURCE,
            sub=a.hex,
            client_id="one",
            iat=int(time()),
            exp=int(time()) + 300,
            scope="work:read",
        )
        claims.update(changes)
        return jwt.encode(claims, key, algorithm="RS256", headers={"typ": "at+jwt"})

    def auth(**kw: object) -> dict[str, str]:
        return {"Authorization": "Bearer " + token(**kw)}

    app = create_app(settings)
    sessions = create_session_factory(app.state.database_engine)
    password = "IntegrationAuth123!"
    hashed = PasswordHash.recommended().hash(password)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=URL, headers=ACCEPT
        ) as client,
    ):
        async with sessions.begin() as db:
            for uid, role in [(a, MembershipRole.ADMIN), (b, MembershipRole.MANAGER)]:
                email = uid.hex + "@example.test"
                db.add(OrganizationModel(id=uid, slug=uid.hex, name="pilot"))
                db.add(
                    UserModel(
                        id=uid,
                        email_display=email,
                        email_normalized=email,
                        display_name="pilot",
                        password_hash=hashed,
                    )
                )
                await db.flush()
                db.add(MembershipModel(id=uid, user_id=uid, organization_id=uid, role=role))
                await db.flush()
                db.add(
                    Grant(
                        id=uid,
                        issuer=ISSUER,
                        subject=uid.hex,
                        client_id="one",
                        user_id=uid,
                        organization_id=uid,
                        membership_id=uid,
                        scopes=["work:read"],
                        expires_at=datetime.now(UTC) + timedelta(hours=1),
                    )
                )
        try:
            assert (await client.get(METADATA)).json()["resource"] == RESOURCE
            login = await client.post(
                "/api/v1/auth/login", json={"email": a.hex + "@example.test", "password": password}
            )
            assert login.status_code == 200
            missing = await client.post("/mcp", json=CALL, headers={"X-Request-ID": "untrusted"})
            assert missing.status_code == 401 and METADATA in missing.headers["WWW-Authenticate"]
            assert missing.headers["X-Request-ID"] != "untrusted"
            for change in (
                dict(aud="wrong"),
                dict(iss="wrong"),
                dict(exp=0),
                dict(client_id="unknown"),
                dict(sub=""),
            ):
                assert (
                    await client.post("/mcp", json=CALL, headers=auth(**change))
                ).status_code == 401
            for scope in ["", "people:read"]:
                response = await client.post("/mcp", json=CALL, headers=auth(scope=scope))
                assert (
                    response.status_code == 403
                    and "insufficient_scope" in response.headers["WWW-Authenticate"]
                )
            assert (
                await client.post("/mcp", json=CALL, headers={**auth(), "Origin": ISSUER})
            ).status_code == 403
            assert (
                await client.post("/mcp", content=b"x" * 65537, headers=auth())
            ).status_code == 413
            origin = {"Origin": URL}
            assert (await client.post(ROOT + "/link/1")).status_code == 403
            start = await client.post(ROOT + "/link/1", headers=origin)
            query = parse_qs(urlsplit(start.headers["location"]).query)
            assert query["code_challenge_method"] == ["S256"]
            callback = {"state": query["state"][0], "code": "test"}

            async def exchange(
                self: httpx.AsyncClient, url: str, *, data: dict[str, str]
            ) -> httpx.Response:
                assert url == ISSUER + "/token" and data["code_verifier"]
                return httpx.Response(
                    200,
                    request=httpx.Request("POST", url),
                    json={"access_token": token(client_id=settings.mcp_link_client)},
                )

            with monkeypatch.context() as patch:
                patch.setattr(httpx.AsyncClient, "post", exchange)
                assert (await client.get(ROOT + "/callback", params=callback)).status_code == 303
                assert (await client.get(ROOT + "/callback", params=callback)).status_code == 400
            page = await client.get(ROOT + "/grants")
            assert a.hex in page.text and b.hex not in page.text
            assert (await client.post(ROOT + f"/revoke/{b}", headers=origin)).status_code == 303
            assert (
                await client.post("/mcp", json=CALL, headers=auth(sub=b.hex))
            ).status_code == 200
            listing = rpc("tools/list")
            response = await client.post("/mcp", json=listing, headers=auth())
            assert response.json()["result"]["tools"][0]["name"] == "get_task"
            async with sessions.begin() as db:
                await db.execute(
                    update(MembershipModel)
                    .where(MembershipModel.id == b)
                    .values(role=MembershipRole.EMPLOYEE)
                )
            allowed, hidden = await asyncio.gather(
                client.post("/mcp", json=CALL, headers=auth()),
                client.post("/mcp", json=listing, headers=auth(sub=b.hex)),
            )
            assert allowed.json()["result"]["structuredContent"]["id"] == ID
            assert hidden.json()["result"]["tools"] == []
            assert (
                await client.post("/mcp", json=CALL, headers=auth(sub=b.hex))
            ).status_code == 403
            assert (await client.post(ROOT + f"/revoke/{a}", headers=origin)).status_code == 303
            assert (await client.post("/mcp", json=CALL, headers=auth())).status_code == 403
            second = auth(client_id="two")
            assert (await client.post("/mcp", json=CALL, headers=second)).status_code == 200
            async with sessions.begin() as db:
                await db.execute(update(UserModel).where(UserModel.id == a).values(is_active=False))
            assert (await client.post("/mcp", json=CALL, headers=second)).status_code == 403
        finally:
            async with sessions.begin() as db:
                await db.execute(
                    delete(AuditEventModel).where(AuditEventModel.organization_id == a)
                )
                await db.execute(
                    delete(AuthSessionModel).where(AuthSessionModel.membership_id == a)
                )
                await db.execute(delete(MembershipModel).where(MembershipModel.id.in_([a, b])))
                await db.execute(delete(UserModel).where(UserModel.id.in_([a, b])))
                await db.execute(delete(OrganizationModel).where(OrganizationModel.id.in_([a, b])))
