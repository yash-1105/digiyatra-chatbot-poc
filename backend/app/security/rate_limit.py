"""In-process sliding-window rate limiter. Client addresses are kept only as salted hashes, and only for the window."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Request


class RateLimiter:
    MAX_KEYS = 10_000

    def __init__(self, limit: int, window_s: float) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._salt = secrets.token_bytes(16)  # per process: stored keys can't be turned back into addresses
        self._swept = time.monotonic()

    def _sweep(self, now: float) -> None:
        """Forget every client without a request inside the window."""
        self._swept = now
        for key in list(self._hits):
            events = self._hits[key]
            while events and now - events[0] > self.window_s:
                events.popleft()
            if not events:
                del self._hits[key]

    def check(self, key: str) -> tuple[bool, int]:
        """Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        key = hashlib.blake2b(key.encode(), key=self._salt, digest_size=16).hexdigest()
        with self._lock:
            if now - self._swept > self.window_s:
                self._sweep(now)
            if key not in self._hits and len(self._hits) >= self.MAX_KEYS:
                self._sweep(now)
                if len(self._hits) >= self.MAX_KEYS:
                    return False, max(1, int(self.window_s))  # fail closed under identity saturation
            q = self._hits[key]
            while q and now - q[0] > self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                return False, max(1, int(self.window_s - (now - q[0])) + 1)
            q.append(now)
            return True, 0


def _valid_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def masked_ip(value: str) -> str:
    """Network part only (/24 or /48), enough to verify the proxy configuration."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return "-"
    return str(ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 48}", strict=False))


def client_key(request: Request, trusted_proxies: list[str], hops: int = 0) -> str:
    peer = request.client.host if request.client else "unknown"
    secret = request.app.state.settings.proxy_shared_secret
    if secret:
        # Only Vercel's server-side middleware can authenticate a forwarded client IP.
        ip = request.headers.get("x-dy-client-ip", "")
        signature = request.headers.get("x-dy-client-signature", "")
        expected = hmac.new(secret.get_secret_value().encode(), ip.encode(), hashlib.sha256).hexdigest()
        if _valid_ip(ip) and hmac.compare_digest(signature.encode(), expected.encode()):
            return ip
        return peer
    if hops > 0:
        chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(chain) >= hops and _valid_ip(chain[-hops]):
            return chain[-hops]
        return peer
    if peer in trusted_proxies:
        # Each proxy appends the address it received the request from, so only the entries on the right were
        # written by our own proxies. The first one from the right that is not a trusted proxy is the client;
        # everything to its left is client-supplied and may be forged (the leftmost entry is never used).
        trusted = set(trusted_proxies)
        for entry in reversed([p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]):
            if not _valid_ip(entry):
                break
            if entry not in trusted:
                return entry
    return peer
