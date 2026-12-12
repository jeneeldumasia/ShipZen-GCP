"""The signed-in user, and platform admin endpoints."""
import datetime
import logging
import os
import re
import uuid
from typing import Optional

from psycopg2.extras import DictCursor
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from kubernetes import client as k8s_client

from audit import log_audit_event
from auth import User, evict_user_token_cache, get_current_user
from database import get_connection
from helpers import _serialize
from shipzen_common import notify
from platform_clients import _redis_client, apps_v1, get_redis
from ratelimit import limiter

logger = logging.getLogger('api')
router = APIRouter()


# ── Users & Admin ─────────────────────────────────────────────────────────────


@router.get("/users/me", tags=["Users"])
@limiter.limit("100/minute")
def get_me(request: Request, current_user: User = Depends(get_current_user)):
    """Get the currently logged-in user's profile and role."""
    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                cur.execute("SELECT id, email, role, email_notifications FROM users WHERE id = %s;",
                            (current_user.user_id,))
                row = cur.fetchone()
    except Exception as e:
        logger.error(f"Failed to fetch user profile: {e}")
        raise HTTPException(status_code=500, detail="Database error")
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    return {"user_id": row["id"], "email": row["email"], "role": row["role"], "is_admin": current_user.is_admin,
            "email_notifications": row["email_notifications"]}


class NotificationsRequest(BaseModel):
    email: bool


@router.put("/users/me/notifications", tags=["Users"])
@limiter.limit("10/minute")
def set_my_notifications(request: Request, body: NotificationsRequest,
                         current_user: User = Depends(get_current_user)):
    """Turn deployment emails (live / failed / down) on or off for yourself."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET email_notifications = %s WHERE id = %s;",
                        (body.email, current_user.user_id))
        conn.commit()
    return {"email_notifications": body.email}


class UpdateRoleRequest(BaseModel):
    role: str


@router.get("/admin/users", tags=["Admin"])
@limiter.limit("100/minute")
def list_users(request: Request, current_user: User = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                cur.execute(
                    "SELECT id, email, role, created_at, suspended_at, suspended_reason "
                    "FROM users ORDER BY created_at DESC;")
                return [_serialize(dict(r)) for r in cur.fetchall()]
    except Exception as e:
        logger.error(f"Failed to list users: {e}")
        raise HTTPException(status_code=500, detail="Database error")


@router.put("/admin/users/{user_id}/role", tags=["Admin"])
@limiter.limit("50/minute")
def update_user_role(request: Request, user_id: str, body: UpdateRoleRequest, current_user: User = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Forbidden")
    if body.role not in ["admin", "user"]:
        raise HTTPException(
            status_code=400, detail="Invalid role. Must be 'admin' or 'user'.")
    if body.role != "admin" and user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="You can't remove your own admin role. Ask another admin.")

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                if body.role != "admin":
                    # Never demote the last admin, or nobody can manage the platform.
                    # FOR UPDATE serialises concurrent demotions.
                    cur.execute("SELECT id FROM users WHERE role = 'admin' FOR UPDATE;")
                    admins = {r[0] for r in cur.fetchall()}
                    if user_id in admins and len(admins) <= 1:
                        raise HTTPException(status_code=409, detail="That's the last admin. Promote someone else first.")
                cur.execute(
                    # 'manual': granted by an admin, so the env-list check at
                    # sign-in leaves it alone (see database.get_or_create_user).
                    "UPDATE users SET role = %s, admin_source = CASE WHEN %s = 'admin' THEN 'manual' END "
                    "WHERE id = %s RETURNING id;", (body.role, body.role, user_id))
                if not cur.fetchone():
                    raise HTTPException(
                        status_code=404, detail="User not found")
            conn.commit()
            
        # Instantly evict the demoted/promoted user's tokens to prevent stale access
        evict_user_token_cache(user_id)
        try:
            _redis_client.publish("shipzen:events:cache_evict", user_id)
        except Exception as e:
            logger.warning(f"Failed to publish cache_evict event: {e}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update user role: {e}")
        raise HTTPException(status_code=500, detail="Database error")

    log_audit_event(
        project_id=None,
        user_id=current_user.user_id,
        action="UPDATE_ROLE",
        resource_type="user",
        resource_id=user_id,
        details={"new_role": body.role},
    )
    return {"message": f"User {user_id} role updated to {body.role}"}


# ── Invitations ──────────────────────────────────────────────────────────────


class CreateInvitationRequest(BaseModel):
    github_login: Optional[str] = Field(default=None, max_length=39)
    email: Optional[str] = Field(default=None, max_length=255)
    role: str = "user"
    # None: never expires. Only pending invitations expire; accepted ones stay.
    expires_in_days: Optional[int] = Field(default=14, ge=1, le=365)

    @field_validator("role")
    @classmethod
    def _role(cls, v: str) -> str:
        if v not in ("user", "admin"):
            raise ValueError("role must be 'user' or 'admin'")
        return v

    @field_validator("github_login")
    @classmethod
    def _login(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        v = v.strip().lstrip("@")
        # GitHub logins: letters, digits and single hyphens, not at either end.
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}", v):
            raise ValueError("not a valid GitHub login")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if "@" not in v or v.startswith("@") or v.endswith("@") or " " in v:
            raise ValueError("not a valid email address")
        return v


def _require_admin(user: User):
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Forbidden")


@router.get("/admin/invitations", tags=["Admin"])
@limiter.limit("60/minute")
def list_admin_invitations(request: Request, current_user: User = Depends(get_current_user)):
    """Pending and accepted invitations, newest first."""
    _require_admin(current_user)
    from database import list_invitations
    return [_serialize(inv) for inv in list_invitations()]


@router.post("/admin/invitations", tags=["Admin"], status_code=201)
@limiter.limit("30/minute")
def create_admin_invitation(request: Request, body: CreateInvitationRequest,
                            current_user: User = Depends(get_current_user)):
    """Invite someone by GitHub login or verified email. Takes effect at once, no redeploy."""
    _require_admin(current_user)
    if not body.github_login and not body.email:
        raise HTTPException(status_code=400, detail="Give a GitHub login or an email address")
    from database import create_invitation
    inv = create_invitation(created_by=current_user.user_id, github_login=body.github_login,
                            email=body.email, role=body.role, expires_in_days=body.expires_in_days)
    log_audit_event(project_id=None, user_id=current_user.user_id, action="CREATE_INVITATION",
                    resource_type="invitation", resource_id=str(inv["id"]),
                    details={"github_login": inv["github_login"], "email": inv["email"], "role": inv["role"]})
    out = _serialize(inv)
    # Emailed only when it names an address and Resend is set up (RESEND_API_KEY);
    # otherwise the admin tells the person, and the UI says so.
    out["emailed"] = bool(inv["email"]) and notify.send_invitation(inv["email"], inv["role"], inv.get("expires_at"))
    return out


@router.delete("/admin/invitations/{invitation_id}", tags=["Admin"])
@limiter.limit("30/minute")
def delete_admin_invitation(request: Request, invitation_id: str,
                            current_user: User = Depends(get_current_user)):
    """Revoke an invitation. If it was accepted, that user loses access immediately."""
    _require_admin(current_user)
    try:
        uuid.UUID(invitation_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Invitation not found")
    from database import revoke_invitation
    inv = revoke_invitation(invitation_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Invitation not found")
    if inv.get("accepted_by"):
        # Drop their cached sign-in here and on the other API replicas.
        evict_user_token_cache(inv["accepted_by"])
        try:
            _redis_client.publish("shipzen:events:cache_evict", inv["accepted_by"])
        except Exception as e:
            logger.warning(f"Failed to publish cache_evict event: {e}")
    log_audit_event(project_id=None, user_id=current_user.user_id, action="REVOKE_INVITATION",
                    resource_type="invitation", resource_id=invitation_id,
                    details={"github_login": inv["github_login"], "email": inv["email"],
                             "was_accepted": bool(inv.get("accepted_by"))})
    return {"message": "Invitation revoked"}


@router.get("/admin/audit-logs", tags=["Admin"])
@limiter.limit("100/minute")
def list_global_audit_logs(request: Request, limit: int = Query(50, ge=1, le=200), current_user: User = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                # Names next to the ids, so the page can say who did what to
                # whom: the actor's email, the project's name, and for a change
                # to a user (role, suspension) that user's email.
                cur.execute(
                    """
                    SELECT a.*, u.email AS user_email, p.name AS project_name,
                           t.email AS target_email
                    FROM audit_logs a
                    LEFT JOIN users u ON u.id = a.user_id
                    LEFT JOIN projects p ON p.id = a.project_id
                    LEFT JOIN users t ON a.resource_type = 'user' AND t.id = a.resource_id
                    ORDER BY a.timestamp DESC, a.id DESC LIMIT %s;
                    """,
                    (limit,)
                )
                return [_serialize(dict(r)) for r in cur.fetchall()]
    except Exception as e:
        logger.error(f"Failed to fetch global audit logs: {e}")
        raise HTTPException(status_code=500, detail="Database error")


@router.get("/admin/summary", tags=["Admin"])
@limiter.limit("100/minute")
def admin_summary(request: Request, current_user: User = Depends(get_current_user)):
    """Platform-wide totals for the admin dashboard. The lists the dashboard
    also loads are capped pages, so their lengths can't serve as counts."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                cur.execute("""
                    SELECT
                      (SELECT COUNT(*) FROM projects WHERE deleted_at IS NULL) AS projects,
                      (SELECT COUNT(*) FROM deployments) AS deployments,
                      -- Earlier releases stay 'Running' at 0 replicas as rollback targets.
                      (SELECT COUNT(*) FROM deployments
                        WHERE state = 'Running' AND replicas > 0) AS running,
                      (SELECT COUNT(*) FROM users) AS users
                """)
                return {k: int(v) for k, v in dict(cur.fetchone()).items()}
    except Exception as e:
        logger.error(f"Failed to build the admin summary: {e}")
        raise HTTPException(status_code=500, detail="Database error")


@router.get("/admin/deployments", tags=["Admin"])
@limiter.limit("100/minute")
def list_global_deployments(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: Optional[str] = Query(default=None, description="cursor format: <updated_at>|<deployment_id>"),
    current_user: User = Depends(get_current_user)
):
    """List all deployments across the platform, with project and owner info."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")

    query = """
        SELECT d.deployment_id, d.project_id, d.repo_url, d.image_uri,
               d.replicas, d.port, d.state, d.updated_at, d.last_error, d.kind,
               p.name AS project_name, p.namespace AS project_namespace,
               u.email AS owner_email
        FROM deployments d
        JOIN projects p ON d.project_id = p.id
        LEFT JOIN users u ON p.owner_id = u.id
    """
    params: list = []

    if cursor:
        try:
            cursor_updated_at, cursor_deployment_id = cursor.split("|", 1)
            query += " WHERE (d.updated_at, d.deployment_id) < (%s, %s)"
            params.extend([cursor_updated_at, cursor_deployment_id])
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid cursor format")

    query += " ORDER BY d.updated_at DESC, d.deployment_id DESC LIMIT %s;"
    params.append(limit)

    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                cur.execute(query, tuple(params))
                return [_serialize(dict(r)) for r in cur.fetchall()]
    except Exception as e:
        logger.error(f"Failed to list global deployments: {e}")
        raise HTTPException(status_code=500, detail="Failed to list global deployments")


@router.post("/admin/system/restart", tags=["Admin"])
@limiter.limit("2/minute")
def restart_system(request: Request, current_user: User = Depends(get_current_user)):
    """Restart ShipZen system pods (worker and api)."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    
    now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
    patch = {
        "spec": {
            "template": {
                "metadata": {
                    "annotations": {
                        "kubectl.kubernetes.io/restartedAt": now_str
                    }
                }
            }
        }
    }
    
    errors = []
    for deploy_name in ["shipzen-worker", "shipzen-api"]:
        try:
            apps_v1.patch_namespaced_deployment(
                name=deploy_name,
                namespace="shipzen-system",
                body=patch
            )
        except Exception as e:
            logger.error(f"Failed to restart {deploy_name}: {e}")
            errors.append(str(e))
            
    log_audit_event(project_id=None, user_id=current_user.user_id, action="SYSTEM_RESTART",
                    resource_type="platform", resource_id="shipzen-system",
                    details={"deployments": ["shipzen-worker", "shipzen-api"], "errors": len(errors)})
    if errors:
        raise HTTPException(status_code=500, detail=f"Failed to restart some system pods: {', '.join(errors)}")

    return {"status": "restarting"}


# The database's disk, for the admin dashboard's storage bar. Cloud SQL gets
# 10 GB when Terraform sets no size (terraform/postgres.tf), and grows it on its
# own; the dashboard used to assume 100 GB, so it always looked nearly empty.
DB_DISK_GB = float(os.getenv("DB_DISK_GB", "10"))


@router.get("/admin/metrics", tags=["Admin"])
@limiter.limit("30/minute")
def admin_metrics(request: Request, current_user: User = Depends(get_current_user)):
    """Fetch real-time cluster metrics for the admin dashboard."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
        
    metrics = {
        "nodes": {"total": 0, "active": 0, "cpu_usage_pct": 0},
        "db": {"storage_pct": 0, "text": "Unavailable"},
        "redis": {"hit_rate_pct": 0},
        "argocd": {"status": "Unknown"}
    }
    
    # 1. K8s Nodes CPU
    try:
        core_v1 = k8s_client.CoreV1Api()
        custom_api = k8s_client.CustomObjectsApi()
        
        nodes = core_v1.list_node().items
        metrics["nodes"]["total"] = len(nodes)
        
        try:
            node_metrics = custom_api.list_cluster_custom_object('metrics.k8s.io', 'v1beta1', 'nodes')
            total_cpu_capacity = 0
            total_cpu_usage = 0
            active = 0
            
            for node in nodes:
                alloc = node.status.allocatable.get('cpu', '1')
                capacity_m = int(alloc) * 1000 if not alloc.endswith('m') else int(alloc.replace('m', ''))
                total_cpu_capacity += capacity_m
                
                for nm in node_metrics.get('items', []):
                    if nm['metadata']['name'] == node.metadata.name:
                        usage_str = nm['usage']['cpu']
                        try:
                            usage_m = int(usage_str.replace('n', '')) / 1000000 if usage_str.endswith('n') else (int(usage_str.replace('m', '')) if usage_str.endswith('m') else int(usage_str) * 1000)
                        except ValueError:
                            usage_m = 0
                        total_cpu_usage += usage_m
                        active += 1
                        break
            
            metrics["nodes"]["active"] = active
            if total_cpu_capacity > 0:
                metrics["nodes"]["cpu_usage_pct"] = int((total_cpu_usage / total_cpu_capacity) * 100)
        except Exception as e:
            logger.warning(f"Failed to fetch node metrics (metrics server might not be running): {e}")
            metrics["nodes"]["active"] = len([n for n in nodes if any(c.type == 'Ready' and c.status == 'True' for c in n.status.conditions)])
            metrics["nodes"]["cpu_usage_pct"] = 0
    except Exception as e:
        logger.warning(f"Failed to fetch nodes: {e}")

    # 2. Database Storage
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_database_size(current_database());")
                size_bytes = cur.fetchone()[0]
                size_gb = size_bytes / (1024**3)
                metrics["db"]["storage_pct"] = min(100, int(size_gb / DB_DISK_GB * 100))
                metrics["db"]["text"] = f"{size_gb:.1f} GB of {DB_DISK_GB:g} GB"
    except Exception as e:
        logger.warning(f"Failed to fetch DB size: {e}")

    # 3. Redis Hit Rate
    try:
        r = get_redis()
        info = r.info("stats")
        hits = int(info.get("keyspace_hits", 0))
        misses = int(info.get("keyspace_misses", 0))
        if hits + misses > 0:
            metrics["redis"]["hit_rate_pct"] = int((hits / (hits + misses)) * 100)
        else:
            metrics["redis"]["hit_rate_pct"] = 100
    except Exception as e:
        logger.warning(f"Failed to fetch Redis stats: {e}")
        
    # 4. ArgoCD Sync
    try:
        custom_api = k8s_client.CustomObjectsApi()
        # Namespaced list: the API may read Applications only in argocd (infra/api/rbac.yaml).
        apps = custom_api.list_namespaced_custom_object('argoproj.io', 'v1alpha1', 'argocd', 'applications')
        if apps.get('items'):
            app = next((a for a in apps['items'] if a['metadata']['name'] == 'shipzen-platform'), apps['items'][0])
            status = app.get('status', {}).get('sync', {}).get('status', 'Unknown')
            metrics["argocd"]["status"] = status
        else:
            metrics["argocd"]["status"] = "Unknown"
    except Exception as e:
        # Don't report "Synced" when we couldn't actually check: a healthy-looking
        # status that's really an error hides problems from whoever reads it.
        logger.warning(f"Failed to fetch ArgoCD status: {e}")
        metrics["argocd"]["status"] = "Unknown"

    return metrics
