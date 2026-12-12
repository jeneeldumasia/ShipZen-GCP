"""Deploying a push to a project's tracked branch.

Only one production deployment can be in flight per project (a unique index
enforces it). When a push arrives while one is, it is not dropped:

- if that deployment is still Queued for the same branch, the worker hasn't
  cloned yet and will build the branch as it is now, which includes the push,
  so only its commit details are updated;
- otherwise the push is saved in pending_pushes (newest wins), and
  start_pending_pushes_once() deploys it when nothing is in flight any more.
"""
import logging

import psycopg2
from fastapi import HTTPException

from audit import log_audit_event
from database import get_connection
from helpers import check_deploy_limits, image_uri_for, queue_deployment

logger = logging.getLogger('api')

IN_FLIGHT_STATES = ("Queued", "Building", "Deploying", "Verifying")


def last_port(cur, project_id: str) -> int:
    cur.execute("SELECT port FROM deployments WHERE project_id = %s ORDER BY created_at DESC LIMIT 1;",
                (project_id,))
    row = cur.fetchone()
    return row[0] if row else 8080


def insert_push_deployment(cur, project_id: str, repo_url: str, branch: str, port: int,
                           commit: tuple) -> str:
    """Insert a Queued production deployment for a push, with its outbox message,
    in the caller's transaction. `commit` is (sha, message, author, url)."""
    import time
    import uuid
    deployment_id = str(uuid.uuid4())
    image_uri = image_uri_for(project_id, deployment_id)
    cur.execute(
        """
        INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state,
                                 branch, triggered_by, commit_sha, commit_message, commit_author, commit_url,
                                 build_context)
        VALUES (%s, %s, %s, %s, %s, %s, 'Queued', %s, 'push', %s, %s, %s, %s,
                (SELECT build_context FROM deployments WHERE project_id = %s AND kind = 'production'
                 AND build_context IS NOT NULL ORDER BY created_at DESC LIMIT 1))
        """,
        (deployment_id, project_id, repo_url, image_uri, 1, port, branch, *commit, project_id),
    )
    queue_deployment(cur, {
        "deployment_id": deployment_id,
        "project_id":    project_id,
        "repo_url":      repo_url,
        "branch":        branch,
        "image_name":    image_uri,
        "queued_at":     str(time.time()),
        "retries":       "0",
    })
    return deployment_id


def handle_push_while_in_flight(cur, project_id: str, repo_url: str, branch: str, commit: tuple):
    """None when nothing is in flight (the caller deploys now). Otherwise deal
    with the push as the module docstring says and return a short message."""
    cur.execute(
        "SELECT deployment_id, state, commit_sha, branch FROM deployments WHERE project_id = %s "
        "AND kind = 'production' AND state IN %s LIMIT 1;",
        (project_id, IN_FLIGHT_STATES))
    row = cur.fetchone()
    if not row:
        return None
    deployment_id, state, sha, in_flight_branch = row[0], row[1], row[2], row[3]
    if commit[0] and sha == commit[0]:
        return "This commit is already deploying."
    if state == "Queued" and (in_flight_branch or "main") == branch:
        cur.execute(
            "UPDATE deployments SET commit_sha = %s, commit_message = %s, commit_author = %s, commit_url = %s "
            "WHERE deployment_id = %s AND state = 'Queued';",
            (*commit, deployment_id))
        return "The queued deployment will include this push."
    cur.execute(
        """
        INSERT INTO pending_pushes (project_id, repo_url, branch, commit_sha, commit_message, commit_author, commit_url)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (project_id) DO UPDATE SET
            repo_url = EXCLUDED.repo_url, branch = EXCLUDED.branch, commit_sha = EXCLUDED.commit_sha,
            commit_message = EXCLUDED.commit_message, commit_author = EXCLUDED.commit_author,
            commit_url = EXCLUDED.commit_url, received_at = NOW();
        """,
        (project_id, repo_url, branch, *commit))
    logger.info(f"Push to {project_id} saved until its current deployment finishes")
    return "This push will deploy when the current deployment finishes."


def deploy_push(cur, project_id: str, repo_url: str, branch: str, commit: tuple):
    """Deploy a push now, or save it if a deployment is in flight.

    Returns (deployment_id, None) when it was queued, or (None, message) when
    it waits. Two deliveries at the same moment can both see nothing in flight;
    the second then hits the one-in-flight unique index and is saved instead of
    failing with a 500."""
    waiting = handle_push_while_in_flight(cur, project_id, repo_url, branch, commit)
    if waiting:
        return None, waiting
    cur.execute("SAVEPOINT deploy_push;")
    try:
        deployment_id = insert_push_deployment(cur, project_id, repo_url, branch, last_port(cur, project_id), commit)
    except psycopg2.errors.UniqueViolation:
        cur.execute("ROLLBACK TO SAVEPOINT deploy_push;")
        waiting = handle_push_while_in_flight(cur, project_id, repo_url, branch, commit)
        if waiting is None:
            raise
        return None, waiting
    cur.execute("RELEASE SAVEPOINT deploy_push;")
    return deployment_id, None


def start_pending_pushes_once() -> int:
    """Deploy saved pushes whose project has nothing in flight any more.

    Blocking I/O: run it in a thread. Rows are locked with SKIP LOCKED, so API
    replicas don't start the same push twice. Returns how many were started.
    """
    started = []
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM pending_pushes pp USING projects p "
                        "WHERE p.id = pp.project_id AND p.deleted_at IS NOT NULL;")
            cur.execute(
                """
                SELECT pp.project_id, pp.repo_url, pp.branch, pp.commit_sha, pp.commit_message,
                       pp.commit_author, pp.commit_url
                FROM pending_pushes pp
                WHERE NOT EXISTS (SELECT 1 FROM deployments d WHERE d.project_id = pp.project_id
                                  AND d.kind = 'production' AND d.state IN %s)
                ORDER BY pp.received_at
                FOR UPDATE OF pp SKIP LOCKED
                LIMIT 10;
                """, (IN_FLIGHT_STATES,))
            for project_id, repo_url, branch, *commit in cur.fetchall():
                try:
                    check_deploy_limits(project_id)
                except HTTPException as limit:
                    logger.info(f"Dropping saved push for {project_id}: {limit.detail}")
                    cur.execute("DELETE FROM pending_pushes WHERE project_id = %s;", (project_id,))
                    continue
                cur.execute("SAVEPOINT start_push;")
                try:
                    deployment_id = insert_push_deployment(
                        cur, project_id, repo_url, branch, last_port(cur, project_id), tuple(commit))
                except Exception as e:
                    # Most likely a deploy started in the meantime: try again next pass.
                    cur.execute("ROLLBACK TO SAVEPOINT start_push;")
                    logger.info(f"Saved push for {project_id} not started yet: {type(e).__name__}")
                    continue
                cur.execute("DELETE FROM pending_pushes WHERE project_id = %s;", (project_id,))
                started.append((project_id, deployment_id, repo_url, branch))
        conn.commit()
    for project_id, deployment_id, repo_url, branch in started:
        log_audit_event(project_id=project_id, user_id="webhook", action="WEBHOOK_DEPLOY",
                        resource_type="deployment", resource_id=deployment_id,
                        details={"repo_url": repo_url, "branch": branch, "via": "saved-push"})
    return len(started)
