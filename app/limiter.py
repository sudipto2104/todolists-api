import time
import logging
import threading
from collections import defaultdict
from fastapi import Request, HTTPException, status

logger = logging.getLogger("api.ratelimit")


class InMemoryRateLimiter:
    """
    Sliding window rate limiter — tracks request timestamps per key.

    Thread-safe via a lock. State is in-process, meaning:
    - State resets on restart
    - Does not share state across multiple replicas

    Trade-off documented in README: production upgrade is Redis-backed
    slowapi with the same dependency interface.
    """

    def __init__(self, max_requests: int, window_seconds: int):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._store: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def is_allowed(self, key: str) -> tuple[bool, int]:
        """
        Returns (allowed, retry_after_seconds).
        retry_after_seconds is 0 if allowed.
        """
        now = time.time()
        window_start = now - self.window_seconds

        with self._lock:
            # Evict timestamps outside the current window
            self._store[key] = [
                ts for ts in self._store[key] if ts > window_start
            ]
            count = len(self._store[key])

            if count >= self.max_requests:
                # Retry after the oldest request in the window expires
                oldest = self._store[key][0]
                retry_after = int(oldest + self.window_seconds - now) + 1
                return False, retry_after

            self._store[key].append(now)
            return True, 0


# Singleton limiter: 10 auth attempts per IP per 60-second window
auth_limiter = InMemoryRateLimiter(max_requests=10, window_seconds=60)


def _extract_ip(request: Request) -> str:
    forwarded_for = request.headers.get("X-Forwarded-For", "")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check_auth_rate_limit(request: Request) -> None:
    """
    FastAPI dependency applied to auth endpoints.
    Returns 429 with a Retry-After header if the IP is over the limit.
    """
    ip = _extract_ip(request)
    key = f"auth:{ip}"
    allowed, retry_after = auth_limiter.is_allowed(key)

    if not allowed:
        logger.warning(f"Rate limit exceeded | ip={ip}")
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
