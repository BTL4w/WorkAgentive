"""OAuth resource policy for the local oidc-provider pilot."""

import asyncio
from dataclasses import dataclass

import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.mcp.adapters.database_models import Grant
from app.modules.mcp.adapters.grants import Grants
from app.modules.organization.domain.roles import MembershipRole

SCOPES = {"work:read", "people:read"}


@dataclass(frozen=True)
class Identity:
    subject: str
    client: str
    scopes: frozenset[str]


class Tokens:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.keys = jwt.PyJWKClient(settings.mcp_issuer + "/jwks", timeout=3)

    def verify(self, token: str, link: bool = False) -> Identity:
        header = jwt.get_unverified_header(token)
        if header.get("typ") != "at+jwt" or header.get("alg") != "RS256":
            raise jwt.InvalidTokenError()
        key = self.keys.get_signing_key_from_jwt(token)
        data = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=self.settings.mcp_resource,
            issuer=self.settings.mcp_issuer,
            options={"strict_aud": True, "require": ["exp", "iat", "sub", "client_id"]},
        )
        clients = [self.settings.mcp_link_client] if link else self.settings.mcp_client_ids
        scope = data.get("scope", "")
        if (
            not data["sub"].strip()
            or len(data["sub"]) > 255
            or data["client_id"] not in clients
            or not isinstance(scope, str)
        ):
            raise jwt.InvalidTokenError()
        return Identity(data["sub"], data["client_id"], frozenset(scope.split()) & SCOPES)

    async def authenticate(self, token: str, *, link: bool = False) -> Identity | None:
        try:
            return await asyncio.to_thread(self.verify, token, link)
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            return None


class Access:
    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        actors: CurrentActorService,
    ):
        self.settings = settings
        self.grants = Grants(sessions, settings.mcp_issuer)
        self.actors = actors
        self.tokens = Tokens(settings)

    async def permissions(self, grant: Grant, identity: Identity) -> frozenset[str] | None:
        actor = await self.actors.resolve(
            organization_id=grant.organization_id, membership_id=grant.membership_id
        )
        if actor is None or actor.user_id != grant.user_id:
            return None
        # The synthetic management fixture is never assigned to an employee.
        if actor.role not in (MembershipRole.ADMIN, MembershipRole.MANAGER):
            return frozenset()
        return identity.scopes.intersection(grant.scopes)
