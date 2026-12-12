"""Sanitized administrative audit helpers."""

from datetime import date, datetime

from flask import current_app, g

from extensions import db
from models import AdminAuditEvent
from services.admin_auth import is_admin_user


SCHOLARSHIP_AUDIT_FIELDS = (
    "name", "provider", "description", "benefits", "official_url", "information_url",
    "eligibility_criteria", "required_documents", "education_levels", "states", "categories",
    "scholarship_type", "income_limit", "deadline", "source_checked_at",
    "information_verified", "active", "admin_managed",
)


def _json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def scholarship_snapshot(scholarship):
    return {field: _json_value(getattr(scholarship, field)) for field in SCHOLARSHIP_AUDIT_FIELDS}


def diff_snapshots(before, after):
    """Return only changed fields, avoiding unrelated record data in the audit row."""
    if before is None:
        return {"after": after}
    if after is None:
        return {"before": before}
    return {
        "fields": {
            field: {"before": before.get(field), "after": after.get(field)}
            for field in sorted(set(before) | set(after))
            if before.get(field) != after.get(field)
        }
    }


def record_admin_event(action, target_type, target_id=None, changes=None, outcome="success"):
    """Add an event to the current transaction; callers commit it with the change."""
    actor = getattr(g, "current_user", None)
    if not is_admin_user(actor, current_app.config.get("ADMIN_EMAILS", ())):
        raise RuntimeError("An authorized administrator is required to write audit events.")
    db.session.add(AdminAuditEvent(
        actor_user_id=actor.id,
        actor_email=str(actor.email).strip().casefold()[:320],
        action=str(action)[:100],
        target_type=str(target_type)[:60],
        target_id=target_id,
        outcome=outcome if outcome in {"success", "failure"} else "failure",
        changes=changes or {},
    ))


def scholarship_event(action, scholarship, before=None):
    after = scholarship_snapshot(scholarship) if scholarship is not None else None
    target_id = scholarship.id if scholarship is not None else None
    record_admin_event(
        action,
        "scholarship",
        target_id,
        diff_snapshots(before, after),
    )


def account_status_snapshot(user):
    return {"is_suspended": bool(user.is_suspended)}
