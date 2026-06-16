import logging
from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.database import get_db
from app import models, schemas
from app.auth import (
    hash_password,
    verify_password,
    create_access_token,
    log_failed_attempt,
)
from app.limiter import check_auth_rate_limit

logger = logging.getLogger("api.auth")

router = APIRouter(prefix="/auth", tags=["auth"])


def _get_client_ip(request: Request) -> str:
    """Extract real client IP, accounting for reverse proxies / ingress."""
    forwarded_for = request.headers.get("X-Forwarded-For", "")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post(
    "/register",
    response_model=schemas.UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
)
def register(
    user_in: schemas.UserCreate,
    db: Session = Depends(get_db),
):
    """
    Create a new user account.
    Passwords are never stored — only the bcrypt hash.
    """
    existing = db.query(models.User).filter(
        models.User.username == user_in.username
    ).first()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already registered",
        )

    user = models.User(
        username=user_in.username,
        hashed_password=hash_password(user_in.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info(f"New user registered | username={user.username!r}")
    return user


@router.post(
    "/token",
    response_model=schemas.Token,
    summary="Obtain a JWT access token",
    dependencies=[Depends(check_auth_rate_limit)],
)
def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    """
    Exchange username + password for a JWT Bearer token.

    Returns the same error for both unknown username and wrong password
    to prevent user enumeration attacks.

    Failed attempts are logged to the auth_logs table regardless of failure reason.
    """
    ip = _get_client_ip(request)

    user = db.query(models.User).filter(
        models.User.username == form_data.username
    ).first()

    # Case 1: user doesn't exist
    if not user:
        log_failed_attempt(
            db,
            username_attempted=form_data.username,
            reason="user_not_found",
            ip_address=ip,
        )
        # Identical error message — don't leak whether the username exists
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Case 2: wrong password
    if not verify_password(form_data.password, user.hashed_password):
        log_failed_attempt(
            db,
            username_attempted=form_data.username,
            reason="wrong_password",
            ip_address=ip,
            user_id=user.id,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Case 3: account is disabled
    if not user.is_active:
        log_failed_attempt(
            db,
            username_attempted=form_data.username,
            reason="inactive_account",
            ip_address=ip,
            user_id=user.id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    token = create_access_token(data={"sub": user.username})
    logger.info(f"Successful login | username={user.username!r} ip={ip}")
    return {"access_token": token, "token_type": "bearer"}
