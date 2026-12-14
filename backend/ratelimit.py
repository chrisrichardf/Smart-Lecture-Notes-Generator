"""Simple in-memory sliding-window rate limiter, keyed by client IP."""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .config import RATE_WINDOW_SECONDS, TRUST_PROXY

_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    if TRUST_PROXY:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check(request: Request, bucket: str, limit: int) -> None:
    if limit <= 0:
        return
    key = f"{bucket}:{client_ip(request)}"
    now = time.time()
    with _lock:
        q = _hits[key]
        while q and now - q[0] > RATE_WINDOW_SECONDS:
            q.popleft()
        if len(q) >= limit:
            wait = int(RATE_WINDOW_SECONDS - (now - q[0])) + 1
            raise HTTPException(
                status_code=429,
                detail=f"Too many requests. Please wait about {max(wait // 60, 1)} minute(s) and try again.",
            )
        q.append(now)
