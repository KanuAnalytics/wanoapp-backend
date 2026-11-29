#app/api/deps.py

from datetime import datetime, timezone
from typing import Optional
from fastapi import Depends, HTTPException, status, Query, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from app.core.config import settings
from app.core.database import get_database
from bson import ObjectId

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/v1/auth/login/json")
oauth2_scheme_optional = OAuth2PasswordBearer(
    tokenUrl="api/v1/auth/login/json",
    auto_error=False,
)

async def get_current_user(token: str = Depends(oauth2_scheme), request: Request = None):
    """Get current authenticated user"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    
    from app.services.device_sessions import validate
    await validate(token, payload, request)
    return user_id


def _token_issued_at(token: Optional[str]) -> Optional[int]:
    """Return the token's `iat` (epoch seconds), or None if absent/undecodable.

    get_current_user has already verified the signature; this only reads the
    claim so get_current_user can keep returning a bare user_id string."""
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
    iat = payload.get("iat")
    try:
        return int(iat) if iat is not None else None
    except (TypeError, ValueError):
        return None


def _ensure_token_not_revoked(user: dict, token: Optional[str]) -> None:
    """401 if the token was issued before the user's last password change.

    Tokens issued before `iat` existed are treated as issued at epoch, but
    only matter when password_changed_at is set, so users who never changed
    their password keep their old tokens."""
    changed_at = user.get("password_changed_at")
    if not isinstance(changed_at, datetime):
        return
    if changed_at.tzinfo is None:
        changed_at = changed_at.replace(tzinfo=timezone.utc)
    iat = _token_issued_at(token)
    if iat is None:
        iat = 0
    # iat has whole-second precision; compare at the same precision so a
    # token minted in the same second as the change (e.g. login right after
    # reset) is not rejected.
    if iat < int(changed_at.timestamp()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_active_user(
    current_user: str = Depends(get_current_user),
    token: str = Depends(oauth2_scheme),
    request: Request = None,
):
    """Verify user is active"""
    db = get_database()
    user = getattr(request.state, "device_session_user", None) if request is not None else None
    if user is None:
        user = await db.users.find_one({"_id": ObjectId(current_user), "is_active": True})
    
    if not user or user.get("is_active") is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user"
        )

    _ensure_token_not_revoked(user, token)
    from app.services.device_sessions import generation_ok
    if not generation_ok(user, token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Could not validate credentials", headers={"WWW-Authenticate": "Bearer"})

    return current_user

async def get_optional_active_user(
    auth_required: bool = Query(True, alias="authenticated"),
    token: Optional[str] = Depends(oauth2_scheme_optional),
):
    """Optionally authenticate user; when authenticated=false, allow anonymous access."""
    if not auth_required:
        return None

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = await get_current_user(token)

    db = get_database()
    user = await db.users.find_one({"_id": ObjectId(user_id), "is_active": True})

    if not user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user"
        )

    _ensure_token_not_revoked(user, token)

    return user_id

async def get_verified_user(current_user: str = Depends(get_current_active_user)):
    """Get current user and verify they have verified email"""
    db = get_database()
    user = await db.users.find_one({"_id": ObjectId(current_user)})

    # Deliberately NOT enforced (review M11/M12): accounts created before
    # registration required a verified OTP were never marked is_verified, so
    # turning this check on would lock out the existing user base. Enable it
    # only after backfilling is_verified for legacy accounts (or migrating
    # them through a verification flow).
    # if not user.get("is_verified", False):
    #     raise HTTPException(
    #         status_code=status.HTTP_403_FORBIDDEN,
    #         detail="Email verification required. Please check your email and verify your account."
    #     )
    
    return current_user


async def require_admin(current_user: str = Depends(get_current_active_user)) -> str:
    """Allow only admin accounts (401 if not logged in, 403 if not admin)."""
    db = get_database()
    user = await db.users.find_one({"_id": ObjectId(current_user)}, {"user_type": 1})
    if not user or str(user.get("user_type", "")).lower() != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return current_user
