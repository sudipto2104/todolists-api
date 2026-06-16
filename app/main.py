import logging
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError

from app.database import engine, Base
from app.middleware import RequestLoggingMiddleware
from app.routers import auth, todos

# ── Tables ────────────────────────────────────────────────────────
# Creates all tables if they don't exist.
# In a production multi-replica setup with PostgreSQL, replace this
# with Alembic migrations run as a pre-deploy init container.
Base.metadata.create_all(bind=engine)

# ── Logging ───────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

# ── App ───────────────────────────────────────────────────────────
app = FastAPI(
    title="Secure Todo API",
    version="1.0.0",
    description=(
        "A production-ready secure REST API for managing todo lists. "
        "JWT authentication, per-user data isolation, and full audit logging."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
)

# ── Middleware ────────────────────────────────────────────────────
# Note: middleware is executed in reverse registration order.
# RequestLoggingMiddleware is registered last so it runs first (outermost layer).
app.add_middleware(RequestLoggingMiddleware)

# ── Routers ───────────────────────────────────────────────────────
app.include_router(auth.router)
app.include_router(todos.router)


# ── Exception handlers ────────────────────────────────────────────

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """
    Cleans up Pydantic 422 errors so internal field paths aren't
    exposed to the client verbatim.
    """
    errors = [
        {
            "field": ".".join(str(loc) for loc in e["loc"] if loc != "body"),
            "message": e["msg"],
        }
        for e in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(Exception)
async def global_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """
    Catch-all handler: logs the full traceback internally but never
    exposes stack traces or internal paths to the client.
    """
    logging.getLogger("api.errors").error(
        f"Unhandled exception | {request.method} {request.url.path} | {exc}",
        exc_info=True,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


# ── Health ────────────────────────────────────────────────────────

@app.get("/health", tags=["health"], summary="Health check")
def health_check():
    """Used by Kubernetes liveness and readiness probes."""
    return {"status": "ok"}
