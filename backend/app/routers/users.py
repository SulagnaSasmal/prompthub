from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import Capability, parse_roles
from app.dependencies import require_capability
from app.models.user import User
from app.routers.auth import new_reset_token
from app.schemas.user import ForgotPasswordOut, UserOut, UserRolesUpdate
from app.services.audit_service import record_audit_event

router = APIRouter(prefix="/api/v1/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_capability(Capability.ADMIN_MANAGE))):
    return db.query(User).order_by(User.username.asc()).all()


@router.patch("/{user_id}/roles", response_model=UserOut)
def update_roles(
    user_id: UUID,
    body: UserRolesUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability(Capability.ADMIN_MANAGE)),
):
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if "admin" in parse_roles(user.roles) and "admin" not in body.roles:
        others = db.query(User).filter(User.user_id != user_id, User.is_active.is_(True)).all()
        if not any("admin" in parse_roles(other.roles) for other in others):
            raise HTTPException(status_code=400, detail="This is the only administrator. Appoint another one first")
    before = user.roles
    user.roles = ",".join(sorted(set(body.roles)))
    record_audit_event(
        db,
        event_type="user.roles_changed",
        target_type="user",
        target_id=user.user_id,
        actor_id=current_user.user_id,
        payload={"from": before, "to": user.roles},
    )
    db.commit()
    db.refresh(user)
    return user


@router.post("/{user_id}/password-reset", response_model=ForgotPasswordOut)
def start_password_reset(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability(Capability.ADMIN_MANAGE)),
):
    user = db.query(User).filter(User.user_id == user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    raw_token = new_reset_token(db, user)
    record_audit_event(
        db,
        event_type="password_reset.issued",
        target_type="user",
        target_id=user.user_id,
        actor_id=current_user.user_id,
    )
    db.commit()
    return ForgotPasswordOut(message="Give this token to the user privately. It works once, for 30 minutes.", reset_token=raw_token)
