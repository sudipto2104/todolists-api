# ── Stage 1: builder ─────────────────────────────────────────────
FROM python:3.12-slim AS builder

WORKDIR /build

# Upgrade pip and install dependencies into an isolated prefix.
# This layer is cached until requirements.txt changes.
COPY requirements.txt .
RUN pip install --upgrade pip \
 && pip install --no-cache-dir --prefix=/install -r requirements.txt


# ── Stage 2: runtime ─────────────────────────────────────────────
FROM python:3.12-slim AS runtime

# Create a dedicated non-root user and group.
# Never run application code as root in production.
RUN groupadd --gid 1001 appgroup \
 && useradd --uid 1001 --gid appgroup --no-create-home --shell /bin/false appuser

WORKDIR /app

# Copy only the installed packages from the builder — not pip itself
COPY --from=builder /install /usr/local

# Copy application source
COPY app/ ./app/

# Create the data directory for SQLite and set ownership.
# This directory is expected to be mounted as a PersistentVolume in Kubernetes.
RUN mkdir -p /app/data && chown -R appuser:appgroup /app/data

# Drop to non-root before any runtime operations
USER appuser

EXPOSE 8000

# Container-level health check (Kubernetes probes are the primary mechanism,
# but this also works for plain Docker deployments).
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c \
        "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" \
    || exit 1

# Exec form ensures SIGTERM from Kubernetes goes directly to uvicorn,
# enabling graceful shutdown rather than being swallowed by a shell wrapper.
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "1", \
     "--log-level", "info", \
     "--no-access-log"]
# --workers 1: SQLite cannot safely handle concurrent writer processes.
# --no-access-log: our RequestLoggingMiddleware produces structured logs; uvicorn's
#                  access log would be redundant noise.
