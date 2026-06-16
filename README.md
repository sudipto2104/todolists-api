# Secure Todo API

A production-ready secure REST API for managing todo lists, built with
**FastAPI**, **SQLite**, and deployed on **Kubernetes**.

> Time spent: ~3.5 hours  
> Language: Python 3.12  
> Framework: FastAPI  
> Database: SQLite (via SQLAlchemy)  
> Auth: JWT (HS256) + bcrypt

---

## Quick Start

### Prerequisites

- Docker
- `kind` or `minikube` for local Kubernetes
- `kubectl`
- Python 3.12+ (local dev only)

---

## Running Locally (without Docker)

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Set required environment variables
export SECRET_KEY="local-dev-secret-do-not-use-in-prod-32ch"
export DATABASE_URL="sqlite:///./data/todos.db"

# 4. Create the data directory and run
mkdir -p data
uvicorn app.main:app --reload --port 8000
```

- API: http://localhost:8000  
- Swagger UI: http://localhost:8000/docs

---

## Running with Docker

```bash
# Build the image
docker build -t todo-api:latest .

# Run with a persistent volume for the SQLite database
docker run -d \
  -p 8000:8000 \
  -v $(pwd)/data:/app/data \
  -e SECRET_KEY="local-dev-secret-do-not-use-in-prod-32ch" \
  --name todo-api \
  todo-api:latest

# Verify
curl http://localhost:8000/health
# → {"status":"ok"}

# Tail logs
docker logs -f todo-api
```

---

## Running on Kubernetes (kind)

```bash
# 1. Create a local cluster
kind create cluster --name todo-api

# 2. Build and load the image (no registry needed for kind)
docker build -t todo-api:latest .
kind load docker-image todo-api:latest --name todo-api

# 3. Edit the secret before deploying
#    Open k8s/secret.yaml and replace the SECRET_KEY value

# 4. Apply manifests in order
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/configmap.yaml
kubectl apply -f k8s/secret.yaml
kubectl apply -f k8s/pvc.yaml
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml
# kubectl apply -f k8s/ingress.yaml  # requires nginx ingress controller

# 5. Verify
kubectl get pods -n todo-api
kubectl logs -n todo-api deploy/todo-api

# 6. Port-forward to test without ingress
kubectl port-forward -n todo-api svc/todo-api-svc 8000:80
curl http://localhost:8000/health
```

---

## API Reference

### Authentication

#### Register a user

```bash
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username": "alice", "password": "Secret123"}'
```

Password requirements: ≥8 characters, ≥1 uppercase letter, ≥1 digit.

```json
{"id": 1, "username": "alice", "created_at": "2025-01-01T00:00:00Z"}
```

#### Get a token

```bash
curl -X POST http://localhost:8000/auth/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=alice&password=Secret123"
```

```json
{"access_token": "eyJ...", "token_type": "bearer"}
```

### Todos

All todo endpoints require `Authorization: Bearer <token>`.

#### Create a todo

```bash
curl -X POST http://localhost:8000/todos/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"title": "Buy groceries", "description": "Milk, eggs, bread"}'
```

#### List todos

```bash
# All todos (paginated)
curl "http://localhost:8000/todos/?limit=20&offset=0" \
  -H "Authorization: Bearer <token>"

# Filter by completion status
curl "http://localhost:8000/todos/?completed=false" \
  -H "Authorization: Bearer <token>"
```

#### Update a todo

```bash
# Toggle completion
curl -X PATCH http://localhost:8000/todos/1 \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"completed": true}'

# Edit title only (PATCH — other fields unchanged)
curl -X PATCH http://localhost:8000/todos/1 \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"title": "Buy groceries and coffee"}'
```

---

## Security Controls

| Control | Implementation |
|---|---|
| Authentication | JWT HS256, 30-minute expiry, configurable via env |
| Password storage | bcrypt with automatic salting — plaintext never persisted |
| Failed auth logging | Every failed attempt written to `auth_logs` table with IP and reason |
| Ownership enforcement | `owner_id` set server-side from JWT; DB-level FK enforced via SQLite pragma |
| Rate limiting | Sliding window: 10 auth attempts / IP / 60s |
| User enumeration prevention | Identical error message for unknown username and wrong password |
| IDOR prevention | Ownership mismatch returns 404, not 403 |
| Security headers | `X-Content-Type-Options`, `X-Frame-Options`, `HSTS`, `Cache-Control: no-store`, `Referrer-Policy` |
| Input validation | Pydantic validators on all request bodies with length limits |
| Stack trace suppression | Global exception handler — full traceback logged internally, generic 500 to client |
| Container hardening | Non-root user (UID 1001), read-only root filesystem, all Linux capabilities dropped |
| Kubernetes hardening | `automountServiceAccountToken: false`, seccomp `RuntimeDefault`, resource limits/requests |
| Ingress hardening | TLS enforcement, nginx rate limiting, 64KB body size cap |
| Secret at startup | App refuses to start if `SECRET_KEY` is absent or under 32 characters |

---

## Architecture Decisions

### Why FastAPI?
Strong typing via Pydantic catches malformed input before business logic runs.
Auto-generated OpenAPI docs make the API self-documenting for reviewers.

### Why SQLite?
Zero infrastructure overhead — no separate database pod or connection pool.
Appropriate for this scope. Data persists via a Kubernetes PersistentVolumeClaim.

### Why JWT over session cookies or API keys?
JWTs are stateless — no DB lookup per request. The short expiry (30 min)
limits the damage window of a stolen token.

### Why bcrypt?
bcrypt is deliberately slow (work factor tunable), making offline brute-force
attacks expensive even if the database is compromised.

---

## Known Trade-offs and Production Upgrade Path

### 1. In-memory rate limiter
**Current:** State lives in process memory. Resets on restart and is not
shared across replicas.  
**Production fix:** Replace with `slowapi` + Redis. The dependency interface
(`check_auth_rate_limit`) stays the same — only `limiter.py` changes.

### 2. SQLite — single writer, single replica
**Current:** SQLite cannot handle concurrent writers. Forced to `replicas: 1`
and `strategy: Recreate` (brief downtime on deploys).  
**Production fix:** Replace with PostgreSQL. Update `DATABASE_URL` in the
ConfigMap, remove `check_same_thread`, switch to `RollingUpdate` + multiple
replicas. No application logic changes needed — SQLAlchemy abstracts the driver.

### 3. JWT has no revocation / logout
**Current:** Tokens are valid until expiry. A stolen token cannot be
invalidated before it expires.  
**Production fix:** Maintain a Redis denylist keyed by a `jti` (JWT ID) claim.
On logout, add the token ID with a TTL matching the token expiry.

### 4. Secret management
**Current:** `SECRET_KEY` stored in a Kubernetes Secret (base64, not
encrypted at rest by default).  
**Production fix:** Use Sealed Secrets, AWS Secrets Manager, or HashiCorp
Vault Agent injector. Rotating the key invalidates all existing tokens —
acceptable given the 30-minute expiry.

### 5. Auth log retention
**Current:** `auth_logs` table grows indefinitely.  
**Production fix:** Kubernetes CronJob to purge entries older than 90 days,
or stream to a SIEM (Datadog, Splunk) for brute-force alerting.

### 6. No HTTPS in local setup
**Current:** Local dev runs plain HTTP.  
**Production fix:** The ingress manifest is pre-configured for TLS. Use
cert-manager + Let's Encrypt for automatic certificate provisioning.
`Strict-Transport-Security` is already set in middleware, ready to activate.

### 7. No account lockout
**Current:** Failed attempts are logged but do not lock the account.  
**Production fix:** Query `auth_logs` for N failures within a window for a
given user_id; set `is_active=False` after threshold. Require email-based
reactivation or admin intervention.

---

## Project Structure

```
todo-api/
├── app/
│   ├── main.py          # FastAPI app, middleware registration, exception handlers
│   ├── auth.py          # JWT encode/decode, bcrypt, get_current_user dependency
│   ├── models.py        # SQLAlchemy models: User, Todo, AuthLog
│   ├── database.py      # Engine, session factory, SQLite pragmas, get_db dependency
│   ├── schemas.py       # Pydantic request/response schemas with validators
│   ├── limiter.py       # In-memory sliding window rate limiter
│   ├── middleware.py    # Structured request logging + security response headers
│   └── routers/
│       ├── auth.py      # POST /auth/register, POST /auth/token
│       └── todos.py     # POST /todos/, GET /todos/, PATCH /todos/{id}
├── k8s/
│   ├── namespace.yaml
│   ├── configmap.yaml
│   ├── secret.yaml
│   ├── pvc.yaml
│   ├── deployment.yaml
│   ├── service.yaml
│   └── ingress.yaml
├── Dockerfile
├── .dockerignore
└── README.md
```
