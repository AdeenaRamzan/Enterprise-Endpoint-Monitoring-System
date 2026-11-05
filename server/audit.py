from fastapi import Request
from models import AuditLog, User
from sqlalchemy.orm import Session


def _client_ip(request: Request | None) -> str | None:
    if request is not None and request.client:
        return request.client.host
    return None


def log_event(
    db: Session,
    *,
    actor_username: str,
    actor_role: str,
    action: str,
    target_employee_id: str = None,
    detail: dict = None,
    request: Request = None,
):
    """Low-level append to the admin audit trail. Use this when there is no
    authenticated ``User`` object (e.g. a failed login); otherwise prefer
    ``log_audit``. The audit log is append-only by convention — nothing in the
    app updates or deletes rows."""
    entry = AuditLog(
        actor_username=actor_username,
        actor_role=actor_role,
        action=action,
        target_employee_id=target_employee_id,
        detail=detail or {},
        ip=_client_ip(request),
    )
    db.add(entry)
    db.commit()


def log_audit(
    db: Session,
    actor: User,
    action: str,
    target_employee_id: str = None,
    detail: dict = None,
    request: Request = None,
):
    """Append an entry for an authenticated actor. Pass ``request`` to capture
    the actor's source IP (Phase 1.3/1.5)."""
    log_event(
        db,
        actor_username=actor.username,
        actor_role=actor.role.value,
        action=action,
        target_employee_id=target_employee_id,
        detail=detail,
        request=request,
    )
