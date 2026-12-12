"""Audit log."""
import logging

from psycopg2.extras import DictCursor
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from auth import User, get_current_user
from database import get_connection, verify_project_access
from helpers import _serialize
from ratelimit import limiter

logger = logging.getLogger('api')
router = APIRouter()


# ── Audit ─────────────────────────────────────────────────────────────────────


@router.get("/projects/{project_id}/audit", tags=["Audit"])
@limiter.limit("100/minute")
def get_audit_logs(
    request: Request,
    project_id: str,
    limit: int = Query(default=50, ge=1, le=500),
    project: dict = Depends(verify_project_access),
    current_user: User = Depends(get_current_user),
):
    """List audit log entries for a project, newest first, with who made each (email).

    Only owners and admins may list a project's members, so only they see
    other people's emails here; editors and viewers see their own.
    """

    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                cur.execute(
                    """
                    SELECT a.*, u.email AS user_email
                    FROM audit_logs a
                    LEFT JOIN users u ON u.id = a.user_id
                    WHERE a.project_id = %s
                    ORDER BY a.timestamp DESC, a.id DESC
                    LIMIT %s;
                    """,
                    (project_id, limit),
                )
                rows = [_serialize(dict(r)) for r in cur.fetchall()]
    except Exception as e:
        logger.error(f"Failed to fetch audit logs: {e}")
        raise HTTPException(
            status_code=500, detail="Failed to fetch audit logs")
    if project.get("my_role") not in ("owner", "admin"):
        for row in rows:
            if row["user_id"] != current_user.user_id:
                row["user_email"] = None
            if isinstance(row.get("details"), dict) and "email" in row["details"]:
                row["details"] = {k: v for k, v in row["details"].items() if k != "email"}
    return rows


@router.get("/audit", tags=["Audit"])
@limiter.limit("100/minute")
def get_global_audit_logs(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
):
    """List recent audit log entries from every project the user can see, newest first.

    As on a project's own activity, only the project's owner (or an admin)
    sees other people's emails: who did it, and who was added or removed.
    """
    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                if current_user.is_admin:
                    cur.execute(
                        """
                        SELECT a.*, p.name as project_name, u.email AS user_email
                        FROM audit_logs a
                        JOIN projects p ON a.project_id = p.id
                        LEFT JOIN users u ON u.id = a.user_id
                        ORDER BY a.timestamp DESC, a.id DESC LIMIT %s;
                        """,
                        (limit,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT a.*, p.name as project_name, p.owner_id AS project_owner_id,
                               u.email AS user_email
                        FROM audit_logs a
                        JOIN projects p ON a.project_id = p.id
                        LEFT JOIN users u ON u.id = a.user_id
                        WHERE a.user_id = %s
                           OR p.owner_id = %s
                           OR EXISTS (
                               SELECT 1 FROM project_members pm
                               WHERE pm.project_id = p.id AND pm.user_id = %s
                           )
                        ORDER BY a.timestamp DESC, a.id DESC LIMIT %s;
                        """,
                        (current_user.user_id, current_user.user_id, current_user.user_id, limit),
                    )
                rows = [_serialize(dict(r)) for r in cur.fetchall()]
    except Exception as e:
        logger.error(f"Failed to fetch global audit logs: {e}")
        raise HTTPException(
            status_code=500, detail="Failed to fetch audit logs")
    for row in rows:
        owner_id = row.pop("project_owner_id", None)
        if current_user.is_admin or owner_id == current_user.user_id:
            continue
        if row["user_id"] != current_user.user_id:
            row["user_email"] = None
        if isinstance(row.get("details"), dict) and "email" in row["details"]:
            row["details"] = {k: v for k, v in row["details"].items() if k != "email"}
    return rows
