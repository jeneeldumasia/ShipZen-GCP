import json
import logging
from database import get_connection

logger = logging.getLogger(__name__)


def log_audit_event(
    project_id: str,
    user_id: str,
    action: str,
    resource_type: str,
    resource_id: str,
    details: dict,
):
    """
    Appends an event to the audit_logs table.
    This table is logically append-only.

    Exceptions are caught and logged rather than propagated.
    Audit logging is a side effect — a DB failure here must not crash the
    originating API request.
    """
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_logs
                        (project_id, user_id, action, resource_type, resource_id, details)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (project_id, user_id, action, resource_type,
                     resource_id, json.dumps(details)),
                )
        logger.info(
            f"Audit event logged: {action} on {resource_type} {resource_id} by {user_id}")
        # Admin changes also feed the security alerts (security_events.py).
        from security_events import record_audit_action
        record_audit_action(action)
    except Exception as e:
        # Log and swallow — never let audit logging break the caller
        logger.error(
            f"Failed to write audit event ({action} / {resource_id}): {e}")
