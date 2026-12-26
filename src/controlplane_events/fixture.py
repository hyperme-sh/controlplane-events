"""Opt-in TEST VM application. Only synthetic accounts and explicit fixture room membership."""
import asyncio
from collections import deque
import json
import os
import re
import time
from uuid import UUID, uuid4, uuid5

from fastapi import FastAPI, HTTPException
import jwt

from controlplane_events.http_inbox import read_limited_body
from controlplane_events.static_client import routes
from controlplane_events.static_plane import Plane

ISSUER = "https://auth.test.hyperme.sh/realms/controlplane"
KEY = re.compile(r"[A-Za-z0-9_-]{64}[.][A-Za-z0-9_-]{64}")


class Capture:
    """Retain only bounded delivery IDs and destinations. No outbound transport."""
    def __init__(self, account, record):
        self.did = f"did:example:{account}"
        self.record = record

    async def cast(self, payload):
        return {"success": True, "cast": {"hash": self.record(payload["text"])}}

    async def create_record(self, payload):
        identifier = self.record(payload["record"]["text"])
        return {"cid": identifier, "uri": f"at://{self.did}/app.bsky.feed.post/{identifier}"}

    async def sign_and_relay(self, payload):
        identifier = self.record(payload["content"])
        return identifier, ["OK", identifier, True, "synthetic"]


class TestPorts:
    def __init__(self, tenant, plane, sender_key, roster):
        self.tenant, self.plane, self.sender_key = tenant, plane, sender_key
        if not tenant.int or len(sender_key) < 32:
            raise ValueError("TEST tenant and sender required")
        self.roster = roster
        self.slots = {}
        self.captures = deque(maxlen=512)
        self.jwks = jwt.PyJWKClient(ISSUER + "/protocol/openid-connect/certs", timeout=3, lifespan=60)
        self.lock = asyncio.Lock()
        self.refresh_after = 0.0
        self.keys = {}

    async def verify(self, token):
        kid = jwt.get_unverified_header(token).get("kid")
        if not isinstance(kid, str) or not kid:
            raise HTTPException(403)
        async with self.lock:
            if time.monotonic() >= self.refresh_after:
                self.keys = {}
                self.refresh_after = time.monotonic() + 5
                keys = await asyncio.to_thread(self.jwks.get_signing_keys, refresh=True)
                self.keys = {key.key_id: key.key for key in keys}
                self.refresh_after = time.monotonic() + 60
            if kid not in self.keys:
                raise HTTPException(403)
            return jwt.decode(token, self.keys[kid], algorithms=["RS256"], audience="s3rch-web",
                              issuer=ISSUER, options={"require": ["exp", "sub"]})

    async def browser(self, request, tenant, scope):
        headers = request.headers
        auth = headers.getlist("authorization")
        if (tenant != self.tenant or headers.getlist("x-tenant-id") != [str(tenant)]
                or len(auth) != 1 or not auth[0].startswith("Bearer ") or len(auth[0]) > 16384
                or "cookie" in headers or "x-api-key" in headers):
            raise HTTPException(403)
        try:
            claims = await self.verify(auth[0][7:])
        except (jwt.PyJWTError, ValueError, TypeError):
            raise HTTPException(403) from None
        if (claims.get("azp") != "s3rch-web" or claims.get("typ") != "Bearer"
                or not claims.get("sub") or "purpose" in claims or "spanopticon_auth" in claims
                or not isinstance(claims.get("scope"), str) or scope not in claims["scope"].split()
                or any(claims.get(k, str(tenant)) != str(tenant)
                       for k in ("https://spanopticon.dev/tenant_id", "tenant_id"))
                or any(not isinstance(claims.get(k), str) or not KEY.fullmatch(claims[k])
                       for k in ("principal", "currentKey"))):
            raise HTTPException(403)
        return claims["principal"]

    async def room_access(self, tenant, actor, room, op):
        # An explicit fixture membership snapshot, read again even for retries.
        try:
            members = json.loads(self.roster.read_text()).get(room)
        except (ValueError, OSError, AttributeError):
            return False
        return (tenant == self.tenant and room.startswith("fixture-")
                and isinstance(members, list) and actor in members)

    def account_id(self, actor, destination):
        return uuid5(self.tenant, f"synthetic/{actor}/{destination}")

    async def owned_account(self, tenant, actor, destination, account):
        if tenant != self.tenant or self.account_id(actor, destination) != account:
            return None

        def capture(_text):
            identifier = str(uuid4())
            self.captures.append((account, destination, identifier))
            return identifier

        return Capture(account, capture)

    async def take_post_slot(self, tenant, actor, destination):
        if tenant != self.tenant:
            return False
        now = time.monotonic()
        self.slots = {key: value for key, value in self.slots.items() if value > now}
        key = (actor, destination)
        if key in self.slots or len(self.slots) >= 1024:
            return False
        self.slots[key] = now + 10
        return True


def create_fixture():
    from pathlib import Path
    if (os.getenv("S3RCH_ACCESS_ENV") != "test-vm-synthetic"
            or os.getenv("KEYCLOAK_ISSUER") != ISSUER):
        raise RuntimeError("TEST VM fixture only")
    plane = Plane(os.environ["EVENTS_PLANE_ORIGIN"], room_token=os.environ["PLANE_ROOM_EVENTS_TOKEN"],
                  social_token=os.environ["PLANE_SOCIAL_GRANTS_TOKEN"])
    ports = TestPorts(UUID(os.environ["S3RCH_SPANOPTICON_TENANT_ID"]), plane,
                      os.environ["ROOM_SENDER_KEY"].encode(), Path("/run/fixtures/rooms.json"))
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(routes(ports, read_limited_body))

    @app.get("/health/ready")
    async def ready():
        return {"captureOnly": True}

    return app
