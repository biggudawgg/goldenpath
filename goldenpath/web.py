"""Hardening shared by both FastAPI apps (backend, prediction service): per-client rate limit, security headers, gzip.

Settings (env, read when the app is built):
  GP_RATE_PER_MIN  requests per minute per client IP (default 240), GP_RATE_BURST  burst above that (default 60).
Generous on purpose: mobile carriers put many phones behind one IP (CGNAT), so this stops floods, not crews.
Behind a reverse proxy run uvicorn with --proxy-headers --forwarded-allow-ips=<proxy IP>, or every request
looks like it comes from the proxy and shares one bucket.
"""
import json
import os
import threading
import time

from fastapi.middleware.gzip import GZipMiddleware

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-resource-policy", b"same-site"),
]


class RateLimit:
    """Pure-ASGI token bucket per client IP. Over the limit: 429 with Retry-After, before the app does any work."""

    def __init__(self, app, per_min: float, burst: int, clock=time.monotonic):
        self.app, self.rate, self.burst, self.clock = app, per_min / 60.0, burst, clock
        self.buckets: dict[str, tuple[float, float]] = {}  # ip -> (tokens, last seen)
        self.lock = threading.Lock()

    def allow(self, ip: str) -> float:
        """0 if allowed, else seconds until a token is free."""
        now = self.clock()
        with self.lock:
            if len(self.buckets) > 50_000:  # forget idle clients so memory stays bounded
                self.buckets = {k: v for k, v in self.buckets.items() if now - v[1] < 600}
            tokens, last = self.buckets.get(ip, (float(self.burst), now))
            tokens = min(float(self.burst), tokens + (now - last) * self.rate)
            if tokens >= 1:
                self.buckets[ip] = (tokens - 1, now)
                return 0.0
            self.buckets[ip] = (tokens, now)
            return (1 - tokens) / self.rate

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] == "OPTIONS":  # CORS preflights are free
            return await self.app(scope, receive, send)
        wait = self.allow((scope.get("client") or ("?",))[0])
        if not wait:
            return await self.app(scope, receive, send)
        body = json.dumps({"detail": "Too many requests"}).encode()
        await send({"type": "http.response.start", "status": 429, "headers": [
            (b"content-type", b"application/json"), (b"retry-after", str(max(1, round(wait))).encode()), *SECURITY_HEADERS]})
        await send({"type": "http.response.body", "body": body})


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def with_headers(msg):
            if msg["type"] == "http.response.start":
                msg = {**msg, "headers": [*msg.get("headers", []), *SECURITY_HEADERS]}
            await send(msg)
        await self.app(scope, receive, with_headers)


def harden(app):
    """Add gzip (heatmap/hospital JSON shrinks ~5-10x on slow mobile links), security headers and the rate limit.
    Call before adding CORS: the last middleware added runs first, so CORS stays outermost and a 429 still carries
    CORS headers (the page can read it); the limit runs before gzip and the app."""
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(RateLimit, per_min=float(os.environ.get("GP_RATE_PER_MIN", "240")),
                       burst=int(os.environ.get("GP_RATE_BURST", "60")))
    return app
