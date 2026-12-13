"""Redeploy a tenant app as a platform operator, without the owner's sign-in.

Runs inside the API pod (it imports the API's own modules), started by the
Redeploy App workflow:

    kubectl exec -i -n shipzen-system deploy/shipzen-api -- python - <namespace> < scripts/redeploy-app.py

It does what the Redeploy button does: a new production deployment of the same
repository, branch, port and build context as the project's live release (or
its newest production release), queued through the same outbox. It is recorded
as triggered_by "operator:redeploy" and in the audit log as user "operator".
Typical use: after a rebuild, when the restored release points at an image the
teardown deleted.
"""
import json
import sys
import time
import uuid

from psycopg2.extras import DictCursor

from audit import log_audit_event
from database import get_connection
from helpers import check_deploy_limits, image_uri_for, queue_deployment
from platform_clients import _redis_client

ns = sys.argv[1] if len(sys.argv) > 1 else ""
if not ns:
    sys.exit("usage: redeploy-app.py <tenant namespace>")

with get_connection() as conn:
    with conn.cursor(cursor_factory=DictCursor) as cur:
        cur.execute("SELECT * FROM projects WHERE namespace = %s;", (ns,))
        project = cur.fetchone()
        if not project:
            sys.exit(f"No project with namespace {ns}")
        if project["status"] not in ("Ready", "Provisioning"):
            sys.exit(f"Project {ns} is {project['status']}, so it can't deploy")
        cur.execute(
            "SELECT 1 FROM deployments WHERE project_id = %s AND kind = 'production' "
            "AND state IN ('Queued', 'Building', 'Deploying', 'Verifying') LIMIT 1;", (project["id"],))
        if cur.fetchone():
            sys.exit(f"A deployment is already in progress for {ns}")
        cur.execute(
            "SELECT * FROM deployments WHERE project_id = %s AND kind = 'production' "
            "AND repo_url IS NOT NULL ORDER BY (deployment_id = %s) DESC, created_at DESC LIMIT 1;",
            (project["id"], project.get("live_deployment_id") or ""))
        source = cur.fetchone()
        if not source:
            sys.exit(f"{ns} has no production release to redeploy")

check_deploy_limits(project["id"])

deployment_id = str(uuid.uuid4())
image_uri = image_uri_for(project["id"], deployment_id)
branch = source.get("branch") or project.get("branch") or "main"
with get_connection() as conn:
    with conn.cursor(cursor_factory=DictCursor) as cur:
        cur.execute(
            """INSERT INTO deployments
                   (deployment_id, project_id, repo_url, image_uri, replicas, port, state,
                    branch, triggered_by, build_context)
               VALUES (%s, %s, %s, %s, 1, %s, 'Queued', %s, 'operator:redeploy', %s);""",
            (deployment_id, project["id"], source["repo_url"], image_uri,
             source.get("port") or 8080, branch, source.get("build_context")))
        queue_deployment(cur, {
            "deployment_id": deployment_id,
            "project_id": project["id"],
            "repo_url": source["repo_url"],
            "branch": branch,
            "build_context": source.get("build_context") or "",
            "image_name": image_uri,
            "queued_at": str(time.time()),
            "retries": "0",
            "trace_id": str(uuid.uuid4()),
        })
    conn.commit()

log_audit_event(project_id=project["id"], user_id="operator", action="DEPLOY",
                resource_type="deployment", resource_id=deployment_id,
                details={"repo_url": source["repo_url"], "branch": branch,
                         "redeploy_of": source["deployment_id"]})
try:
    _redis_client.publish("shipzen:events:project_reconcile",
                          json.dumps({"project_id": project["id"], "event": "deployment_created"}))
except Exception as e:  # the controller's sweep picks it up anyway
    print(f"warning: reconcile event not published: {e}")

print(f"Queued deployment {deployment_id} for {ns} (redeploy of {source['deployment_id']}, branch {branch})")
print(deployment_id)
