"""Security-relevant events as a Prometheus counter, so they can alert.

shipzen_security_events_total{event} counts sign-in refusals, rejected GitHub
tokens, suspended users trying to sign in, and admin changes (role changes,
invitations, suspensions, deploy freezes, restarts). infra/system/shipzen-alerts.yaml
turns these into Telegram alerts. Only a fixed set of label values is used, so
the metric's cardinality stays tiny.
"""
import logging

from prometheus_client import Counter

logger = logging.getLogger("api")

SECURITY_EVENTS = Counter(
    "shipzen_security_events_total",
    "Security-relevant events (sign-in refusals, admin changes)",
    ["event"],
)

# Admin audit actions that are also counted as security events.
ADMIN_ACTIONS = {
    "UPDATE_ROLE": "role_changed",
    "CREATE_INVITATION": "invitation_created",
    "REVOKE_INVITATION": "invitation_revoked",
    "SUSPEND_USER": "user_suspended",
    "UNSUSPEND_USER": "user_unsuspended",
    "PAUSE_DEPLOYS": "deploy_freeze_changed",
    "RESUME_DEPLOYS": "deploy_freeze_changed",
    "SYSTEM_RESTART": "system_restart",
}

EVENTS = {"signin_rejected", "token_invalid", "suspended_signin", *ADMIN_ACTIONS.values()}


def record(event: str) -> None:
    """Count one security event. Never raises."""
    if event not in EVENTS:
        logger.warning(f"Unknown security event {event!r}; not counted")
        return
    try:
        SECURITY_EVENTS.labels(event).inc()
    except Exception as e:  # metrics must never break a request
        logger.warning(f"Couldn't count security event {event}: {e}")


def record_audit_action(action: str) -> None:
    event = ADMIN_ACTIONS.get(action)
    if event:
        record(event)
