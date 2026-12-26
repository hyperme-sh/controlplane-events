"""Fixed private Plane handoffs for Events. Never forward browser headers."""
import asyncio
from http.client import HTTPSConnection, HTTPException as HTTPError
import json
from urllib.parse import urlsplit

from fastapi import HTTPException

OPERATIONS = {
    "room-webhooks": ("subscribe", "list", "remove", "receive", "inbox"),
    "social-grants": ("consent", "check", "revoke"),
}


class Plane:
    def __init__(self, origin, *, room_token, social_token):
        url = urlsplit(origin)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("Private Plane HTTPS origin required")
        if not room_token or not social_token or room_token == social_token:
            raise ValueError("Distinct Plane credentials required")
        self.host, self.port = url.hostname, url.port
        self.tokens = {"room-webhooks": room_token, "social-grants": social_token}

    async def __call__(self, family, operation, data):
        if operation not in OPERATIONS.get(family, ()):
            raise ValueError("Unsupported Plane operation")
        return await asyncio.to_thread(self._send, family, operation, data)

    def _send(self, family, operation, data):
        connection = HTTPSConnection(self.host, self.port, timeout=2)
        try:
            connection.request("POST", f"/api/v1/hypermesh/internal/{family}/{operation}",
                               body=json.dumps(data, allow_nan=False).encode(),
                               headers={"Authorization": "Bearer " + self.tokens[family],
                                        "Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status in (403, 404, 409, 422, 429):
                raise HTTPException(response.status, "Plane rejected operation")
            if response.status != 200:
                raise HTTPException(502, "Plane unavailable")
            raw = response.read(1048577)
            if len(raw) > 1048576:
                raise HTTPException(502, "Oversized Plane response")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise HTTPException(502, "Invalid Plane response")
            return result
        except (OSError, HTTPError, ValueError, RecursionError):
            raise HTTPException(503, "Plane unavailable") from None
        finally:
            connection.close()
