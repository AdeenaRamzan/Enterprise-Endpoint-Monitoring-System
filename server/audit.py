from fastapi import Request
from models import AuditLog, User
from sqlalchemy.orm import Session


def log_audit(
    db: Session,
    actor: User,
    action: str,
    target_employee_id: str = None,
    detail: dict = None,
    request: Request = None,
):
    """Append an entry to the admin audit trail. Pass ``request`` to capture
    the actor's source IP (Phase 1.3/1.5)."""
    ip = None
    if request is not None and request.client:
        ip = request.client.host
    entry = AuditLog(
        actor_username=actor.username,
        actor_role=actor.role.value,
        action=action,
        target_employee_id=target_employee_id,
        detail=detail or {},
        ip=ip,
    )
    db.add(entry)
    db.commit()
