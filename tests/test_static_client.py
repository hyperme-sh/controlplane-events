import asyncio
import hashlib
import hmac
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from controlplane_events.static_client import (
    Delivery, Post, Room, authenticate_sender, room_call, social_call,
)

ACTOR = 'a'*64+'.'+'b'*64


def test_delivery():
    secret = uuid4().bytes + uuid4().bytes
    stamp = str(int(time.time()))
    tenant = uuid4()
    signature = hmac.new(secret, f"{tenant}.{stamp}.test".encode(), hashlib.sha256).hexdigest()
    headers = {"x-room-time": stamp, "x-room-signature": signature}
    authenticate_sender(headers, tenant, b"test", secret)
    with pytest.raises(HTTPException):
        authenticate_sender(headers, uuid4(), b"test", secret)
    with pytest.raises(HTTPException):
        authenticate_sender(headers, tenant, b"changed", secret)


def test_recheck_before_retry():
    ports = SimpleNamespace(tenant=uuid4(), plane=AsyncMock(side_effect=HTTPException(503)),
                            room_access=AsyncMock(side_effect=[True, False]))
    body = Delivery(room="one", subscription=uuid4(), recipient=ACTOR, eventId="a", event={})
    with pytest.raises(HTTPException) as caught:
        asyncio.run(room_call(ports, "receive", ACTOR, body))
    assert caught.value.status_code == 403
    ports.plane.assert_awaited_once()


def test_subscribe():
    ports = SimpleNamespace(tenant=uuid4(), plane=AsyncMock(), room_access=AsyncMock(return_value=True))
    asyncio.run(room_call(ports, "subscribe", ACTOR, Room(room="one")))
    ports.plane.assert_awaited_once_with("room-webhooks", "subscribe", {
        "room": "one", "tenant": str(ports.tenant), "recipient": ACTOR, "owner": ACTOR,
    })


@pytest.mark.parametrize("destination", ["farcaster", "atproto", "nostr"])
def test_consent_and_revocation(destination):
    user = SimpleNamespace(
        did="did:plc:test", cast=AsyncMock(return_value={"success": True, "cast": {"hash": "id"}}),
        create_record=AsyncMock(return_value={"cid": "id", "uri": "at://did:plc:test/app.bsky.feed.post/x"}),
        sign_and_relay=AsyncMock(return_value=("id", ["OK", "id", True, ""])),
    )
    ports = SimpleNamespace(tenant=uuid4(), plane=AsyncMock(side_effect=[{"allowed": True}, {"allowed": False}]),
                            owned_account=AsyncMock(return_value=user), take_post_slot=AsyncMock(return_value=True))
    body = Post(destination=destination, account=uuid4(), grant=uuid4(), text="fixture")
    assert asyncio.run(social_call(ports, "post", ACTOR, body)) == {"captured": True}
    assert "text" not in ports.plane.await_args.args[2]
    with pytest.raises(HTTPException) as caught:
        asyncio.run(social_call(ports, "post", ACTOR, body))
    assert caught.value.status_code == 403
    assert [user.cast.await_count, user.create_record.await_count, user.sign_and_relay.await_count] == [
        int(destination == key) for key in ("farcaster", "atproto", "nostr")
    ]


def test_plane_uses_private_authority_and_rejects_redirects(monkeypatch):
    from unittest.mock import Mock
    from controlplane_events import static_plane
    transport = Mock()
    monkeypatch.setattr(static_plane, "HTTPSConnection", transport)
    connection = transport.return_value
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"allowed":true}'
    plane = static_plane.Plane("https://plane.invalid", room_token="room", social_token="social")
    assert asyncio.run(plane("social-grants", "check", {})) == {"allowed": True}
    assert connection.request.call_args.kwargs["headers"]["Authorization"] == "Bearer social"
    response.status = 307
    with pytest.raises(HTTPException):
        asyncio.run(plane("room-webhooks", "inbox", {}))
    assert connection.request.call_args.kwargs["headers"]["Authorization"] == "Bearer room"
    assert connection.request.call_count == connection.close.call_count == 2
    with pytest.raises(ValueError):
        asyncio.run(plane("social-grants", "inbox", {}))


def test_delivery_stops_after_two_retries():
    ports = SimpleNamespace(tenant=uuid4(), plane=AsyncMock(side_effect=HTTPException(503)),
                            room_access=AsyncMock(return_value=True))
    body = Delivery(room="one", subscription=uuid4(), recipient=ACTOR, eventId="a", event={})
    with pytest.raises(HTTPException) as caught:
        asyncio.run(room_call(ports, "receive", ACTOR, body))
    assert caught.value.status_code == 503
    assert ports.plane.await_count == ports.room_access.await_count == 3
    assert all(call == ports.plane.await_args for call in ports.plane.await_args_list)


def test_fixture_browser_and_room_revocation(tmp_path):
    import json
    from starlette.requests import Request
    from controlplane_events.fixture import TestPorts

    tenant = uuid4()
    roster = tmp_path / "rooms.json"
    ports = TestPorts(tenant, AsyncMock(), uuid4().bytes + uuid4().bytes, roster)
    request = Request({"type": "http", "headers": [
        (b"x-tenant-id", str(tenant).encode()), (b"authorization", b"Bearer fixture")]})
    ports.verify = AsyncMock(return_value=dict(azp="s3rch-web", typ="Bearer", principal=ACTOR,
                                             currentKey=ACTOR, scope="social:account", sub="fixture"))
    assert asyncio.run(ports.browser(request, tenant, "social:account")) == ACTOR
    with pytest.raises(HTTPException):
        asyncio.run(ports.browser(request, tenant, "social:post"))
    roster.write_text(json.dumps({"fixture-one": [ACTOR]}))
    assert asyncio.run(ports.room_access(tenant, ACTOR, "fixture-one", "receive"))
    roster.write_text("{}")
    assert not asyncio.run(ports.room_access(tenant, ACTOR, "fixture-one", "receive"))


@pytest.mark.parametrize("destination", ["nostr", "atproto", "farcaster"])
def test_capture_never_contacts_a_provider(destination, tmp_path):
    from controlplane_events.fixture import TestPorts
    tenant = uuid4()
    ports = TestPorts(tenant, AsyncMock(return_value={"allowed": True}), uuid4().bytes * 2, tmp_path)
    account = ports.account_id(ACTOR, destination)
    body = Post(destination=destination, account=account, grant=uuid4(), text="fixture")
    assert asyncio.run(social_call(ports, "post", ACTOR, body)) == {"captured": True}
    with pytest.raises(HTTPException) as denied:
        asyncio.run(social_call(ports, "post", ACTOR.upper(), body))
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as limited:
        asyncio.run(social_call(ports, "post", ACTOR, body))
    assert limited.value.status_code == 429
    assert len(ports.captures) == 1 and ports.captures[0][:2] == (account, destination)
