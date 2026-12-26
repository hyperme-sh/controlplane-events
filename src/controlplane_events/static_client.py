"""Events service adapters. Installation requires verified identity, ACL and Plane ports."""
import asyncio
import hashlib
import hmac
import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Room(Body):
    room: str = Field(pattern=r"^[!-~]{1,256}$")


class Subscription(Room):
    subscription: UUID


class Inbox(Subscription):
    after: int = Field(default=0, ge=0, le=2**63-1)


Principal = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{64}[.][A-Za-z0-9_-]{64}$")]


class Delivery(Subscription):
    recipient: Principal
    eventId: str = Field(pattern=r"^[!-~]{1,256}$")
    event: dict


class Account(Body):
    destination: Literal["farcaster", "atproto", "nostr"]


class Binding(Account):
    account: UUID
    grant: UUID


class Consent(Binding):
    expires: int = Field(gt=0)


class Post(Binding):
    text: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")


ROOMS = {"subscribe": Room, "list": Room, "remove": Subscription, "inbox": Inbox, "receive": Delivery}
SOCIAL = {"account": Account, "consent": Consent, "revoke": Binding, "post": Post}


def parse(model, raw):
    try:
        return model.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(422, "Invalid request") from None


def authenticate_sender(headers, tenant, raw, secret):
    stamp = headers.get("x-room-time", "")
    if not secret or len(secret) < 32:
        raise HTTPException(503, "Sender unavailable")
    if len(stamp) != 10 or not stamp.isascii() or not stamp.isdecimal() or abs(time.time()-int(stamp)) > 300:
        raise HTTPException(403, "Expired delivery")
    signed = f"{tenant}.{stamp}.".encode() + raw
    expected = hmac.new(secret, signed, hashlib.sha256).hexdigest().encode()
    if not hmac.compare_digest(headers.get("x-room-signature", "").encode(), expected):
        raise HTTPException(403, "Invalid delivery")


async def room_call(ports, op, actor, body):
    data = body.model_dump(mode="json")
    if op != "receive":
        data["recipient" if op == "inbox" else "owner"] = actor
        if op == "subscribe":
            data["recipient"] = actor
    data["tenant"] = str(ports.tenant)
    attempt = 0
    while True:
        if await ports.room_access(ports.tenant, actor, body.room, op) is not True:
            raise HTTPException(403, "Room access denied")
        try:
            return await ports.plane("room-webhooks", op, data)
        except HTTPException as exc:
            if op != "receive" or attempt == 2 or exc.status_code not in (502, 503, 504):
                raise
            await asyncio.sleep(0.1 * 2**attempt)
            attempt += 1


async def social_call(ports, op, actor, body):
    if op == "account":
        account = ports.account_id(actor, body.destination)
        return {"account": str(account), "captureOnly": True}
    data = body.model_dump(mode="json", exclude={"text"})
    data.update(tenant=str(ports.tenant), principal=actor)
    if op == "revoke":
        return await ports.plane("social-grants", op, data)
    account = await ports.owned_account(ports.tenant, actor, body.destination, body.account)
    if account is None:
        raise HTTPException(403, "Account unavailable")
    if op == "consent":
        return await ports.plane("social-grants", op, data)
    if not body.text.strip() or len(body.text.encode()) > 1024:
        raise HTTPException(422, "Invalid content")
    decision = await ports.plane("social-grants", "check", data)
    if decision.get("allowed") is not True:
        raise HTTPException(403, "Consent required")
    if await ports.take_post_slot(ports.tenant, actor, body.destination) is not True:
        raise HTTPException(429, "Posting limit")
    await publish(account, body.destination, body.text)
    return {"captured": True}


async def publish(account, destination, text):
    # Account adapters own signing and network authority. Never accept URLs or keys from the site.
    if destination == "farcaster":
        if len(text.encode()) > 320:
            raise HTTPException(422, "Cast too long")
        result = await account.cast({"text": text})
        ok = result.get("success") is True and bool(result.get("cast", {}).get("hash"))
    elif destination == "atproto":
        from datetime import UTC, datetime
        result = await account.create_record({
            "repo": account.did, "collection": "app.bsky.feed.post",
            "record": {"$type": "app.bsky.feed.post", "text": text,
                       "createdAt": datetime.now(UTC).isoformat().replace("+00:00", "Z")},
        })
        ok = bool(result.get("cid")) and str(result.get("uri")).startswith(
            f"at://{account.did}/app.bsky.feed.post/")
    elif destination == "nostr":
        event_id, ack = await account.sign_and_relay({
            "kind": 1, "created_at": int(time.time()), "tags": [], "content": text,
        })
        ok = bool(event_id) and ack[:3] == ["OK", event_id, True] and ack[2] is True
    else:
        raise HTTPException(422, "Unknown destination")
    if not ok:
        raise HTTPException(502, "Provider did not confirm delivery")


def routes(ports, read_body):
    router = APIRouter(prefix="/api/v1/events")

    @router.post("/{family}/{op}")
    async def dispatch(family: str, op: str, request: Request):
        model = {"room-webhooks": ROOMS, "social": SOCIAL}.get(family, {}).get(op)
        if not model:
            raise HTTPException(404)
        async with asyncio.timeout(10):
            if op == "receive":
                raw = await read_body(request, 16384)
                authenticate_sender(request.headers, ports.tenant, raw, ports.sender_key)
                body = parse(model, raw)
                actor = body.recipient
            else:
                actor = await ports.browser(request, ports.tenant, f"{family}:{op}")
                if not actor:
                    raise HTTPException(403)
                body = parse(model, await read_body(request, 4096))
            call = room_call if family == "room-webhooks" else social_call
            return JSONResponse(await call(ports, op, actor, body), headers={"Cache-Control": "no-store"})

    return router
