"""Redeploy a tenant app as a platform operator, without the owner's sign-in.

Runs inside the API pod (it imports the API's own modules), started by the
Redeploy App workflow:

    kubectl exec -i -n shipzen-system deploy/shipzen-api -- python - <namespace> < scripts/redeploy-app.py

It does what the Redeploy button does (the same rows the API writes): a new production deployment of the same
repository, branch, port and build context as the project's live release (or
its newest production release), queued through the same outbox. It is recorded
as triggered_by "operator:redeploy" and in the audit log as user "operator".
Typical use: after a rebuild, when the restored release points at an image the
teardown deleted.
"""
import json
import os
import sys
import time
import uuid

# Only psycopg2 and redis: the API container's memory limit is sized for its
# workers, and importing the API's modules (Google and Kubernetes clients) in
# a second process there got it OOM-killed.
import psycopg2
import redis
from psycopg2.extras import DictCursor

STREAM_NAME = os.getenv("STREAM_NAME", "deploy_stream")
MAX_DEPLOYS_PER_PROJECT_PER_MONTH = int(os.getenv("MAX_DEPLOYS_PER_PROJECT_PER_MONTH", "300"))


def image_uri_for(project_id, deployment_id):
    # Same rule as api/helpers.py image_uri_for.
    gar = os.getenv("GAR_REGISTRY_URL", "")
    base = "/".join(gar.split("/")[:2]) if gar else "local"
    return f"{base}/shipzen-builds/{project_id}:{deployment_id}"


ns = sys.argv[1] if len(sys.argv) > 1 else ""
if not ns:
    sys.exit("usage: redeploy-app.py <tenant namespace>")

conn = psycopg2.connect(os.environ["DATABASE_URL"])
with conn:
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
        # The same refusals as api/helpers.py check_deploy_limits (no user here).
        cur.execute("SELECT value FROM platform_settings WHERE key = 'deploy_freeze';")
        row = cur.fetchone()
        if row and row[0] and row[0].get("paused"):
            sys.exit("Deploys are paused by a platform admin")
        cur.execute("SELECT u.suspended_at IS NOT NULL FROM projects p JOIN users u ON u.id = p.owner_id "
                    "WHERE p.id = %s;", (project["id"],))
        row = cur.fetchone()
        if row and row[0]:
            sys.exit("This project's owner is suspended")
        cur.execute("SELECT count(*) FROM deployments WHERE project_id = %s "
                    "AND created_at >= date_trunc('month', NOW());", (project["id"],))
        if cur.fetchone()[0] >= MAX_DEPLOYS_PER_PROJECT_PER_MONTH:
            sys.exit("This project has used this month's deploys")


deployment_id = str(uuid.uuid4())
image_uri = image_uri_for(project["id"], deployment_id)
branch = source.get("branch") or project.get("branch") or "main"
with conn:
    with conn.cursor(cursor_factory=DictCursor) as cur:
        cur.execute(
            """INSERT INTO deployments
                   (deployment_id, project_id, repo_url, image_uri, replicas, port, state,
                    branch, triggered_by, build_context)
               VALUES (%s, %s, %s, %s, 1, %s, 'Queued', %s, 'operator:redeploy', %s);""",
            (deployment_id, project["id"], source["repo_url"], image_uri,
             source.get("port") or 8080, branch, source.get("build_context")))
        # The outbox row, as api/helpers.py queue_deployment writes it.
        payload = {
            "deployment_id": deployment_id,
            "project_id": project["id"],
            "repo_url": source["repo_url"],
            "branch": branch,
            "build_context": source.get("build_context") or "",
            "image_name": image_uri,
            "queued_at": str(time.time()),
            "retries": "0",
            "trace_id": str(uuid.uuid4()),
        }
        cur.execute(
            "INSERT INTO outbox_events (stream_name, event_type, payload) VALUES (%s, %s, %s);",
            (STREAM_NAME, "deploy", json.dumps(payload)))
        cur.execute(
            "INSERT INTO audit_logs (project_id, user_id, action, resource_type, resource_id, details) "
            "VALUES (%s, 'operator', 'DEPLOY', 'deployment', %s, %s);",
            (project["id"], deployment_id, json.dumps({
                "repo_url": source["repo_url"], "branch": branch,
                "redeploy_of": source["deployment_id"]})))
conn.close()

try:
    redis.Redis(host=os.getenv("REDIS_HOST", "redis-master.shipzen-system.svc.cluster.local"),
                port=int(os.getenv("REDIS_PORT", "6379")),
                password=os.getenv("REDIS_PASSWORD")).publish("shipzen:events:project_reconcile",
                          json.dumps({"project_id": project["id"], "event": "deployment_created"}))
except Exception as e:  # the controller's sweep picks it up anyway
    print(f"warning: reconcile event not published: {e}")

print(f"Queued deployment {deployment_id} for {ns} (redeploy of {source['deployment_id']}, branch {branch})")
print(deployment_id)
