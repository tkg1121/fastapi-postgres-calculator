"""JWT registration, login, and a protected identity endpoint."""

from datetime import datetime, timedelta, timezone
import logging
import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.schemas import UserCreate, UserLogin, UserRead
from app.users import create_user, login_user


router = APIRouter(tags=["authentication"])
logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)
DatabaseSession = Annotated[Session, Depends(get_db)]
TOKEN_ISSUER = "fastapi-calculator"
TOKEN_AUDIENCE = "calculator-api"
TOKEN_LIFETIME = timedelta(minutes=30)


class TokenResponse(BaseModel):
    """The signed access token returned by a successful login."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"


def _jwt_secret() -> str:
    """Require a strong configured secret without exposing its contents."""
    secret = os.getenv("JWT_SECRET_KEY", "")
    if len(secret.encode("utf-8")) < 32:
        logger.error("JWT secret is missing or too short")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication unavailable.",
        )
    return secret


def create_access_token(user_id: int, *, now: datetime | None = None) -> str:
    """Issue a short-lived HS256 token for a database user ID."""
    issued_at = now or datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": issued_at,
        "exp": issued_at + TOKEN_LIFETIME,
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
    }
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def decode_access_token(token: str) -> int:
    """Validate the signature, required claims, and numeric user subject."""
    payload = jwt.decode(
        token,
        _jwt_secret(),
        algorithms=["HS256"],
        audience=TOKEN_AUDIENCE,
        issuer=TOKEN_ISSUER,
        options={"require": ["sub", "iat", "exp", "iss", "aud"]},
    )
    subject = payload["sub"]
    if not isinstance(subject, str) or not subject.isdecimal() or int(subject) < 1:
        raise InvalidTokenError("Invalid subject")
    return int(subject)


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def register_user(user: UserCreate, db: DatabaseSession):
    """Register through the existing validated and hashed user creation flow."""
    return create_user(user, db)


@router.post("/login", response_model=TokenResponse)
def issue_token(credentials: UserLogin, db: DatabaseSession):
    """Verify the stored password hash, then issue an access token."""
    public_user = login_user(credentials, db)
    return TokenResponse(access_token=create_access_token(public_user.id))


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: DatabaseSession,
) -> User:
    """Resolve the signed Bearer subject against the current database."""
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise invalid
    try:
        user_id = decode_access_token(credentials.credentials)
    except InvalidTokenError as error:
        raise invalid from error
    try:
        user = db.get(User, user_id)
    except SQLAlchemyError as error:
        try:
            db.rollback()
        except SQLAlchemyError:
            logger.warning("Authenticated user database rollback failed")
        logger.warning("Authenticated user database failure")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable.",
        ) from error
    if user is None:
        raise invalid
    return user


@router.get("/me", response_model=UserRead)
def read_current_user(user: Annotated[User, Depends(get_current_user)]):
    """Return public identity details after JWT validation."""
    return user
