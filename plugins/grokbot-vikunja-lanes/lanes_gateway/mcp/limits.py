"""Request limits for the Vikunja lanes MCP gateway."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

__all__ = [
    "RateLimiter",
    "ConcurrencyGate",
    "read_body_capped",
]


class RateLimiter:
    def __init__(self, max_requests: int, window_seconds: float):
        self.max_requests = int(max_requests)
        self.window_seconds = float(window_seconds)
        if self.max_requests <= 0 or self.window_seconds <= 0:
            raise ValueError("max_requests and window_seconds must be > 0")
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._hits[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            self._prune(now)
            return False
        bucket.append(now)
        return True

    def _prune(self, now: float) -> None:
        if len(self._hits) > 10_000:
            cutoff = now - self.window_seconds
            empty = [k for k, v in self._hits.items() if not v or v[-1] < cutoff]
            for k in empty:
                del self._hits[k]

    def reset(self) -> None:
        self._hits.clear()


class ConcurrencyGate:
    def __init__(self, max_concurrent: int):
        self.max_concurrent = int(max_concurrent)
        if self.max_concurrent <= 0:
            raise ValueError("max_concurrent must be > 0")
        self._sem = asyncio.Semaphore(self.max_concurrent)
        self.active = 0

    async def try_acquire(self) -> bool:
        if self._sem.locked():
            return False
        await self._sem.acquire()
        self.active += 1
        return True

    def release(self) -> None:
        if self.active > 0:
            self.active -= 1
        self._sem.release()


async def read_body_capped(receive, max_bytes: int) -> Tuple[bytes, bool]:
    chunks: list = []
    total = 0
    too_large = False
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        body = message.get("body", b"")
        if body:
            total += len(body)
            if total > max_bytes:
                too_large = True
            if total <= max_bytes:
                chunks.append(body)
        if not message.get("more_body", False):
            break
    if too_large:
        return b"", True
    return b"".join(chunks), False
