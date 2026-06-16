import os
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app import models, schemas

logger = logging.getLogger("api.auth")

# ── Config ────────────────────────────────────────────────────────
# SECRET_KEY must be set via environment variable in production.
# A missing or default key will raise clearly at startup via the validator below.
SECRET_KEY = os.getenv("SECRET_KEY", "")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))

if not SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY environment variable is not set. "
        "Set a cryptographically random value of at least 32 characters."
    )

if len(SECRET_KEY) < 32:
    raise RuntimeError(
        "SECRET_KEY is too short. Use at least 32 random characters."
    )

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")


# ── Password utils ────────────────────────────────────────────────

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


# ── JWT utils ─────────────────────────────────────────────────────

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[str]:
    """Returns username from a valid token, or None if expired/invalid."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str | None = payload.get("sub")
        return username if username else None
    except JWTError:
        return None


# ── Auth log ──────────────────────────────────────────────────────

def log_failed_attempt(
    db: Session,
    username_attempted: str,
    reason: str,
    ip_address: Optional[str],
    user_id: Optional[int] = None,
) -> None:
    """
    Persists a failed auth attempt to the auth_logs table.
    Called on wrong password, unknown user, or inactive account.
    """
    entry = models.AuthLog(
        username_attempted=username_attempted,
        reason=reason,
        ip_address=ip_address,
        user_id=user_id,
    )
    db.add(entry)
    db.commit()
    logger.warning(
        f"Failed auth attempt | username={username_attempted!r} "
        f"reason={reason} ip={ip_address}"
    )


# ── Current user dependency ───────────────────────────────────────

def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> models.User:
    """
    Validates the Bearer token and returns the authenticated User.
    Raises 401 if the token is missing, malformed, expired, or the user no longer exists.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    username = decode_token(token)
    if username is None:
        raise credentials_exception

    user = db.query(models.User).filter(
        models.User.username == username
    ).first()

    if user is None:
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    return user
