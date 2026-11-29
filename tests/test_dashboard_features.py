import asyncio
import os

import pytest

pytest.importorskip("fastapi")
os.environ.setdefault("DISCORD_TOKEN", "test-token")
os.environ.setdefault("SUPER_OWNER_ID", "1")
os.environ.setdefault("DISCORD_CLIENT_ID", "test-client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "test-secret")
os.environ.setdefault("SESSION_SECRET", "test-session-secret")
from dashboard_server import RateLimitMiddleware


def test_rate_limit_middleware_uses_sliding_window_and_retry_after():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    limiter = RateLimitMiddleware(app, max_requests=2, window_seconds=60)
    responses = []

    async def send(message):
        responses.append(message)

    scope = {"type": "http", "path": "/", "client": ("198.51.100.10", 1234)}
    for _ in range(3):
        asyncio.run(limiter(scope, lambda: None, send))

    assert len(seen) == 2
    starts = [message for message in responses if message["type"] == "http.response.start"]
    assert starts[-1]["status"] == 429
    assert (b"retry-after", b"60") in starts[-1]["headers"]
