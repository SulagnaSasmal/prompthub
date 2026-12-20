import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import limit, limit_address
from app.core.security import (
    create_access_token,
    hash_password,
    password_stamp,
    verify_password,
)
from app.models.password_reset import PasswordResetToken
from app.models.user import User
from app.schemas.user import (
    PUBLISHED_PASSWORD,
    ForgotPasswordOut,
    ForgotPasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    Token,
    UserCreate,
    UserOut,
)
from app.services.audit_service import record_audit_event

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# Checked when the user name is unknown, so that both cases take the same time.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: UserCreate, request: Request, db: Session = Depends(get_db)):
    limit_address("register", request)
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=400, detail="Username already taken")
    if db.query(User).filter(User.email == body.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(
        username=body.username,
        email=body.email,
        hashed_password=hash_password(body.password),
        full_name=body.full_name,
        roles="consumer",
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Username or email already registered") from exc
    record_audit_event(db, event_type="user.registered", target_type="user", target_id=user.user_id)
    db.commit()
    db.refresh(user)
    return user


@router.post("/login", response_model=Token)
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    limit_address("login", request)
    limit(f"login:{body.username.lower()}")
    user = db.query(User).filter(User.username == body.username, User.is_active.is_(True)).first()
    correct = verify_password(body.password, user.hashed_password if user else _DUMMY_HASH)
    if not user or not correct or body.password == PUBLISHED_PASSWORD:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    token = create_access_token({"sub": str(user.user_id), "roles": user.roles, "pwd": password_stamp(user.hashed_password)})
    return Token(access_token=token)


@router.post("/forgot-password", response_model=ForgotPasswordOut)
def forgot_password(body: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    limit_address("reset", request)
    limit(f"reset:{body.email.lower()}")
    user = db.query(User).filter(User.email == body.email, User.is_active.is_(True)).first()
    message = "If an account exists for that email, a reset token has been created. Ask your administrator for it."
    if not user:
        record_audit_event(db, event_type="password_reset.requested", target_type="user", payload={"email": body.email, "matched": False})
        db.commit()
        return ForgotPasswordOut(message=message)

    raw_token = new_reset_token(db, user)
    record_audit_event(db, event_type="password_reset.requested", target_type="user", target_id=user.user_id, payload={"email": body.email, "matched": True})
    db.commit()
    return ForgotPasswordOut(message=message, reset_token=raw_token if settings.expose_reset_token else None)


@router.post("/reset-password")
def reset_password(body: ResetPasswordRequest, request: Request, db: Session = Depends(get_db)):
    limit_address("reset", request)
    reset = (
        db.query(PasswordResetToken)
        .filter(
            PasswordResetToken.token_hash == _hash_reset_token(body.token),
            PasswordResetToken.used_at.is_(None),
        )
        .first()
    )
    if not reset or _as_aware(reset.expires_at) < datetime.now(UTC):
        raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
    user = db.query(User).filter(User.user_id == reset.user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
    user.hashed_password = hash_password(body.new_password)
    # Use up every outstanding token for this person, not only this one.
    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == user.user_id, PasswordResetToken.used_at.is_(None)
    ).update({"used_at": datetime.now(UTC)})
    record_audit_event(db, event_type="password_reset.completed", target_type="user", target_id=user.user_id)
    db.commit()
    return {"message": "Password updated. You can sign in with the new password."}


def new_reset_token(db: Session, user: User) -> str:
    raw_token = secrets.token_urlsafe(32)
    db.add(PasswordResetToken(
        user_id=user.user_id,
        token_hash=_hash_reset_token(raw_token),
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    ))
    return raw_token


def _hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _as_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value
