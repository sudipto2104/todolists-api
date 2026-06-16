import time
import logging
import uuid
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("api.requests")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """
    Logs every HTTP request with:
    - A short unique request ID for log correlation
    - HTTP method, path, status code, duration
    - Client IP (honouring X-Forwarded-For for ingress/proxy setups)

    Also injects security response headers on every response.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())[:8]
        request.state.request_id = request_id

        ip = self._extract_ip(request)
        method = request.method
        path = request.url.path
        start = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = (time.perf_counter() - start) * 1000
            logger.error(
                f"[{request_id}] {method} {path} | ip={ip} | "
                f"duration={duration_ms:.1f}ms | UNHANDLED ERROR: {exc}"
            )
            raise

        duration_ms = (time.perf_counter() - start) * 1000
        status_code = response.status_code

        log_line = (
            f"[{request_id}] {method} {path} | "
            f"status={status_code} | ip={ip} | duration={duration_ms:.1f}ms"
        )

        if status_code == 401:
            logger.warning(f"{log_line} | FAILED_AUTH")
        elif status_code == 429:
            logger.warning(f"{log_line} | RATE_LIMITED")
        elif status_code >= 500:
            logger.error(log_line)
        else:
            logger.info(log_line)

        # Security headers on every response
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = "no-store"
        # HSTS is only meaningful with TLS — the ingress handles termination
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )

        return response

    @staticmethod
    def _extract_ip(request: Request) -> str:
        forwarded_for = request.headers.get("X-Forwarded-For", "")
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()
        return request.client.host if request.client else "unknown"
