import os
import re
import time
import logging
import psycopg2
import datetime
import queue
import threading
import signal
import sys
import json
import socket
import requests
import base64
import hashlib
from psycopg2.extras import DictCursor
from psycopg2.pool import ThreadedConnectionPool
from jinja2 import Environment, FileSystemLoader
from kubernetes import client, config as k8s_config
from kubernetes.client.rest import ApiException
from kubernetes.client.models import V1Lease, V1LeaseSpec, V1ObjectMeta

import redis
from models import ProjectStatus, ProjectSchema
from metrics import (
    shipzen_drift_total,
    shipzen_reconciliation_duration_seconds,
    shipzen_deployment_success_total,
    shipzen_active_deployments,
    shipzen_database_up,
    shipzen_projects_failing,
    start_metrics_server
)

logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger('controller')

try:
    k8s_config.load_incluster_config()
except k8s_config.ConfigException:
    k8s_config.load_kube_config()

k8s_client = client.ApiClient()
k8s_core_api = client.CoreV1Api()
k8s_apps_api = client.AppsV1Api()
k8s_custom_api = client.CustomObjectsApi()
k8s_coordination_api = client.CoordinationV1Api()

# Leader Election Implementation using Kubernetes Lease coordination.k8s.io
class LeaderElector:
    def __init__(self, lease_name="shipzen-controller-leader", lease_namespace="shipzen-system", lease_duration=15, renew_deadline=10):
        self.lease_name = lease_name
        self.lease_namespace = os.getenv("POD_NAMESPACE", lease_namespace)
        self.holder_identity = os.getenv("POD_NAME", socket.gethostname())
        self.lease_duration = lease_duration
        self.renew_deadline = renew_deadline
        self.is_leader = False
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._renew_loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2)
        self.release()

    def _renew_loop(self):
        while not self._stop_event.is_set():
            self.try_acquire_or_renew()
            time.sleep(self.lease_duration / 3.0)

    def try_acquire_or_renew(self) -> bool:
        now = datetime.datetime.now(datetime.timezone.utc)
        try:
            lease = k8s_coordination_api.read_namespaced_lease(name=self.lease_name, namespace=self.lease_namespace, _request_timeout=self.renew_deadline)
            spec = lease.spec
            if spec.holder_identity == self.holder_identity:
                spec.renew_time = now
                spec.lease_duration_seconds = self.lease_duration
                k8s_coordination_api.replace_namespaced_lease(name=self.lease_name, namespace=self.lease_namespace, body=lease, _request_timeout=self.renew_deadline)
                self.is_leader = True
                return True
            else:
                renew_time = spec.renew_time or spec.acquire_time
                if renew_time:
                    if renew_time.tzinfo is None:
                        renew_time = renew_time.replace(tzinfo=datetime.timezone.utc)
                    age = (now - renew_time).total_seconds()
                    if age > (spec.lease_duration_seconds or self.lease_duration):
                        logger.info(f"Lease {self.lease_name} expired ({age:.1f}s old). Taking over leadership as {self.holder_identity} from {spec.holder_identity}.")
                        spec.holder_identity = self.holder_identity
                        spec.acquire_time = now
                        spec.renew_time = now
                        spec.lease_duration_seconds = self.lease_duration
                        spec.lease_transitions = (spec.lease_transitions or 0) + 1
                        k8s_coordination_api.replace_namespaced_lease(name=self.lease_name, namespace=self.lease_namespace, body=lease, _request_timeout=self.renew_deadline)
                        self.is_leader = True
                        return True
                self.is_leader = False
                return False
        except ApiException as e:
            if e.status == 404:
                new_lease = V1Lease(
                    metadata=V1ObjectMeta(name=self.lease_name, namespace=self.lease_namespace),
                    spec=V1LeaseSpec(
                        holder_identity=self.holder_identity,
                        lease_duration_seconds=self.lease_duration,
                        acquire_time=now,
                        renew_time=now,
                        lease_transitions=1
                    )
                )
                try:
                    k8s_coordination_api.create_namespaced_lease(namespace=self.lease_namespace, body=new_lease, _request_timeout=self.renew_deadline)
                    logger.info(f"Acquired new leader lease {self.lease_name} as {self.holder_identity}")
                    self.is_leader = True
                    return True
                except ApiException:
                    self.is_leader = False
                    return False
            else:
                logger.warning(f"Error accessing lease {self.lease_name}: {e}")
                self.is_leader = False
                return False
        except Exception as e:
            logger.warning(f"Unexpected error during leader election: {e}")
            self.is_leader = False
            return False

    def release(self):
        if self.is_leader:
            try:
                lease = k8s_coordination_api.read_namespaced_lease(name=self.lease_name, namespace=self.lease_namespace, _request_timeout=self.renew_deadline)
                if lease.spec.holder_identity == self.holder_identity:
                    lease.spec.holder_identity = None
                    k8s_coordination_api.replace_namespaced_lease(name=self.lease_name, namespace=self.lease_namespace, body=lease, _request_timeout=self.renew_deadline)
                    logger.info(f"Successfully released leader lease {self.lease_name}")
            except Exception as e:
                logger.warning(f"Failed to release lease cleanly: {e}")
        self.is_leader = False


# Workqueue for event-driven reconciliations
_work_queue = queue.Queue()

def event_listener_loop(elector):
    """Subscribes to Redis state change events and enqueues project IDs for instant reconciliation."""
    while True:
        try:
            pubsub = _redis_client.pubsub()
            pubsub.subscribe("shipzen:events:project_reconcile")
            logger.info("Event listener subscribed to 'shipzen:events:project_reconcile'")
            for msg in pubsub.listen():
                if msg["type"] == "message":
                    try:
                        data = json.loads(msg["data"])
                        project_id = data.get("project_id")
                        if project_id:
                            if elector.is_leader:
                                logger.info(f"Event received for project {project_id} -> enqueued for immediate reconciliation")
                                _work_queue.put(project_id)
                    except Exception as parse_e:
                        logger.warning(f"Failed to parse event message: {parse_e}")
        except Exception as conn_e:
            logger.warning(f"Redis event listener connection error: {conn_e}, reconnecting in 5s...")
            time.sleep(5)

# Raise if env var is missing rather than silently falling back to
# a hardcoded plaintext credential that will never work in-cluster.
DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is not set")

RECONCILIATION_INTERVAL = int(os.getenv("RECONCILIATION_INTERVAL", "15"))
# Scaled-down releases kept per project for rollback; older ones are cleaned up.
KEEP_RELEASES = int(os.getenv("KEEP_RELEASES", "3"))
# Blue-green: after a new release goes live, the previous one keeps running this
# long (no gap while the route switches; instant rollback meanwhile).
RELEASE_GRACE_MINUTES = int(os.getenv("RELEASE_GRACE_MINUTES", "10"))

# GCP Artifact Registry hostname — used when rendering the tenant namespace template
# so each tenant namespace gets an Artifact Registry pull secret via ESO.
# Format: us-central1-docker.pkg.dev/PROJECT_ID/REPO_ID
GAR_REGISTRY = os.getenv("GAR_REGISTRY", "")
GCP_PROJECT = os.getenv("GCP_PROJECT", "")
GCP_REGION = os.getenv("GCP_REGION", "us-central1")


def _egress_ports(raw: str) -> list:
    """TENANT_EGRESS_PORTS, e.g. "80,443,5432": the only TCP ports tenant apps
    may open to the internet. Empty (the default) leaves them unrestricted,
    as before; DNS and traffic inside the project are always allowed."""
    ports = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        port = int(part)
        if not 1 <= port <= 65535:
            raise ValueError(f"TENANT_EGRESS_PORTS: {port} is not a port")
        ports.append(port)
    return sorted(set(ports))


TENANT_EGRESS_PORTS = _egress_ports(os.getenv("TENANT_EGRESS_PORTS", ""))

TENANT_REPO_URL = os.environ.get("TENANT_REPO_URL", "https://github.com/jeneeldumasia/shipzen-tenants")
GITHUB_APP_ID = os.environ.get("GITHUB_APP_ID")
GITHUB_APP_PRIVATE_KEY = os.environ.get("GITHUB_APP_PRIVATE_KEY")

from shipzen_common.github_app import comment_on_pull_request, get_github_app_token
from shipzen_common.hostnames import valid_vanity, vanity_hostname
from shipzen_common.repo_config import valid_health_check_path, valid_image_digest, valid_port
from shipzen_common.notify import notify_deployment
from shipzen_common.sizes import scaling_problem, size_spec

# What this controller last wrote (or found) at each path in the tenants repo:
# path -> (blob sha, sha256 of the content, time.monotonic() when cached).
# The reconcile loop renders every manifest on every pass; when the rendered
# content matches the cache, the pass skips GitHub entirely instead of a GET per
# file per pass (rate limits). Entries expire after MANIFEST_CACHE_TTL_SECONDS,
# so a file changed or deleted in Git by hand is still repaired, just within
# that window instead of on the next pass. Empty after a restart or failover.
MANIFEST_CACHE_TTL_SECONDS = int(os.getenv("MANIFEST_CACHE_TTL_SECONDS", "600"))
_manifest_cache: dict = {}


def _cache_fresh(path: str, content_hash: str) -> bool:
    entry = _manifest_cache.get(path)
    return bool(entry and entry[1] == content_hash
                and time.monotonic() - entry[2] < MANIFEST_CACHE_TTL_SECONDS)


def commit_manifests_to_git(namespace: str, filename: str, content: str, delete: bool = False):
    path = f"namespaces/{namespace}/{filename}"
    content_hash = None
    if not delete:
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if _cache_fresh(path, content_hash):
            return

    token = get_github_app_token(TENANT_REPO_URL, write=True)
    if not token:
        logger.error("Failed to get GitHub token for GitOps")
        return
    parts = TENANT_REPO_URL.rstrip("/").split("/")
    owner, repo = parts[-2], parts[-1]
    if repo.endswith(".git"):
        repo = repo[:-4]

    api_url = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}"
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}

    sha = None
    existing = None
    resp = requests.get(api_url, headers=headers, timeout=15)
    if resp.status_code == 200:
        sha = resp.json()["sha"]
        try:
            existing = base64.b64decode(resp.json().get("content", "")).decode("utf-8")
        except Exception:
            existing = None
    elif resp.status_code != 404:
        logger.error(f"GitHub API error: {resp.status_code} {resp.text}")
        return

    if delete:
        _manifest_cache.pop(path, None)
        if sha:
            data = {"message": f"Delete {path}", "sha": sha, "branch": "main"}
            requests.delete(api_url, headers=headers, json=data, timeout=15)
        return

    # The reconcile loop calls this every pass; without this check each pass
    # pushed an empty commit to the tenants repo (and woke ArgoCD) for nothing.
    if existing is not None and existing == content:
        _manifest_cache[path] = (sha, content_hash, time.monotonic())
        return

    data = {
        "message": f"Update {path}",
        "content": base64.b64encode(content.encode('utf-8')).decode('utf-8'),
        "branch": "main"
    }
    if sha:
        data["sha"] = sha

    res = requests.put(api_url, headers=headers, json=data, timeout=15)
    if res.status_code in (200, 201):
        try:
            new_sha = res.json().get("content", {}).get("sha")
        except Exception:
            new_sha = None
        _manifest_cache[path] = (new_sha, content_hash, time.monotonic())
    else:
        # Don't trust the cache for this path until a pass succeeds again.
        _manifest_cache.pop(path, None)
        logger.error(f"Failed to commit to Git: {res.status_code} {res.text}")


ORPHAN_GC_EVERY = int(os.getenv("ORPHAN_GC_EVERY", "20"))   # full sweeps between GC/refresh runs (~20 min at the deployed RECONCILIATION_INTERVAL=60)
ORPHAN_GC_MAX_PER_RUN = 5
_orphan_gc_counter = 0


def gc_orphan_tenant_folders(active_namespaces: set):
    """Remove tenant folders in the GitOps repo that no project owns any more.

    Folders outlive their projects when the database is reset (e.g. a cluster
    rebuild) or a deletion is interrupted. ArgoCD keeps recreating those
    namespaces from Git, so they showed up as stale, Degraded apps. Postgres is
    the source of truth: a folder whose namespace has no live project is removed,
    and ArgoCD's cascade finalizer then deletes the namespace.

    Only called after the projects query succeeded; capped per run.
    """
    global _orphan_gc_counter
    _orphan_gc_counter += 1
    # First run 20 sweeps after start (~20 min as deployed), so ArgoCD has added the cascade finalizer
    # to existing tenant Applications before any folder is removed.
    if _orphan_gc_counter % ORPHAN_GC_EVERY != 0:
        return
    token = get_github_app_token(TENANT_REPO_URL, write=True)
    if not token:
        return
    parts = TENANT_REPO_URL.rstrip("/").split("/")
    owner, repo = parts[-2], parts[-1].removesuffix(".git")
    base = f"https://api.github.com/repos/{owner}/{repo}/contents/namespaces"
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}
    try:
        resp = requests.get(base, headers=headers, timeout=15)
        if resp.status_code != 200:
            return
        folders = [e["name"] for e in resp.json() if e.get("type") == "dir"]
    except Exception as e:
        logger.warning(f"Orphan GC: could not list tenant folders: {e}")
        return

    orphans = sorted(f for f in folders if f not in active_namespaces)[:ORPHAN_GC_MAX_PER_RUN]
    for ns in orphans:
        try:
            files = requests.get(f"{base}/{ns}", headers=headers, timeout=15).json()
            for f in files:
                if f.get("type") == "file":
                    commit_manifests_to_git(ns, f["name"], "", delete=True)
            shipzen_drift_total.inc()
            logger.warning(f"Orphan GC: removed tenant folder '{ns}' (no project owns this namespace)")
        except Exception as e:
            logger.warning(f"Orphan GC: failed to remove '{ns}': {e}")

def refresh_tenant_manifests(projects):
    """Re-render tenant.yaml for every Ready project, on the orphan-GC cadence (~20 min).

    tenant.yaml (namespace, quota, network policy, RBAC...) used to be written
    only while a project was Provisioning, so template changes never reached
    existing apps: e.g. a removed per-tenant PodMonitor kept scraping, and kept
    alerting, in every old namespace. commit_manifests_to_git skips unchanged
    files, so this only commits when the template output actually differs.
    """
    if _orphan_gc_counter % ORPHAN_GC_EVERY != 0:  # counter advanced by gc_orphan_tenant_folders
        return
    for row in projects:
        if row.get("status") != ProjectStatus.READY.value:
            continue
        try:
            manifests = render_tenant(row["namespace"], row["id"], row.get("name"), row.get("subdomain"))
            commit_manifests_to_git(row["namespace"], "tenant.yaml", manifests)
        except Exception as e:
            logger.warning(f"Tenant manifest refresh failed for {row.get('namespace')}: {e}")


REDIS_HOST = os.getenv("REDIS_HOST", "redis-master.shipzen-system.svc.cluster.local")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD")

# Module-level Redis singleton — created once, reused across all reconcile ticks.
_redis_client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, password=REDIS_PASSWORD, decode_responses=True)

jinja_env = Environment(loader=FileSystemLoader("templates"))


def _safe_health_path(value) -> str:
    """Health-check path for the manifest. The value came from the tenant's repo
    (shipzen.yaml); the worker validates it now, but rows written before that
    weren't, so check again here and fall back to '/' rather than render it."""
    if valid_health_check_path(value):
        return value
    if value not in (None, "", "/"):
        logger.warning("Ignoring invalid health_check_path from the database; using '/'")
    return "/"


def pinned_image(db_dep: dict):
    """The image to run, pinned to its digest when the worker recorded one:
    a tag can be moved to other content, a digest can't.
    Older deployments without a digest keep their tag. None when the release
    has no image at all: it is never rendered (it used to fall back to
    nginx:latest, which then ran as the tenant's app)."""
    image = db_dep.get('image_uri')
    if not image:
        return None
    digest = db_dep.get('image_digest')
    if digest and valid_image_digest(digest):
        return f"{image}@{digest}"
    return image


def _safe_port(value) -> int:
    return value if valid_port(value) else 8080


def _k8s_slug(value: str, max_len: int = 40) -> str:
    """Reduce free text to a DNS-label-safe slug before it touches YAML.

    Project names are user input and end up in label values and hostnames in
    the GitOps repo. Raw, a quote or newline in a name let a tenant inject
    extra Kubernetes objects that ArgoCD applies; even an innocent space
    produced an invalid label and a failed sync.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return slug[:max_len].strip("-") or "app"

# Module-level declaration — avoids lazy globals() check on every reconcile tick.
# Keys are project IDs; values are consecutive failure counts.
# Entries for terminated projects are pruned during each full reconcile sweep.
_project_failures: dict = {}
_deployment_failures: dict = {}

# A project that keeps failing is retried less often (30 s, 1, 2, 4, 8, then
# every 10 minutes) instead of on every pass. It used to be skipped for good
# after three failures, until the controller restarted, so one bad minute (an
# API blip, a GitHub outage) left that project unreconciled indefinitely.
PROJECT_BACKOFF_BASE_SECONDS = 30
PROJECT_BACKOFF_MAX_SECONDS = 600
_project_retry_at: dict = {}


def _project_due(p_id, now: float) -> bool:
    return _project_retry_at.get(p_id, 0.0) <= now


def _record_project_result(p_id, ok: bool, now: float) -> None:
    if ok:
        _project_failures.pop(p_id, None)
        _project_retry_at.pop(p_id, None)
        _update_failing_gauge()
        return
    failures = _project_failures.get(p_id, 0) + 1
    _project_failures[p_id] = failures
    if failures >= 3:
        delay = PROJECT_BACKOFF_BASE_SECONDS * 2 ** (failures - 3)
        _project_retry_at[p_id] = now + min(PROJECT_BACKOFF_MAX_SECONDS, delay)
    _update_failing_gauge()


def _update_failing_gauge() -> None:
    shipzen_projects_failing.set(sum(1 for n in _project_failures.values() if n >= 3))


from google.cloud import artifactregistry_v1

def delete_gar_repository(project_id: str):
    if not GCP_PROJECT or not GCP_REGION or not GAR_REGISTRY:
        logger.warning(f"GAR configuration missing. Cannot delete package for {project_id}.")
        return

    try:
        repo_id = GAR_REGISTRY.split('/')[-1]
        parent = f"projects/{GCP_PROJECT}/locations/{GCP_REGION}/repositories/{repo_id}/packages/{project_id}"
        
        client = artifactregistry_v1.ArtifactRegistryClient()
        operation = client.delete_package(name=parent)
        operation.result()  # Wait for deletion
        logger.info(f"Successfully deleted GAR package for project {project_id}")
    except Exception as e:
        logger.error(f"Failed to delete GAR package for project {project_id}: {e}")

def ensure_project_secret(project_id: str):
    if not GCP_PROJECT:
        return
    secret_id = f"shipzen-project-{project_id}"
    try:
        from google.cloud import secretmanager
        client = secretmanager.SecretManagerServiceClient()
        parent = f"projects/{GCP_PROJECT}"
        try:
            client.create_secret(
                request={
                    "parent": parent,
                    "secret_id": secret_id,
                    "secret": {"replication": {"automatic": {}}},
                }
            )
        except Exception:
            pass
        try:
            name = f"{parent}/secrets/{secret_id}/versions/latest"
            client.access_secret_version(request={"name": name})
        except Exception:
            client.add_secret_version(
                request={
                    "parent": f"{parent}/secrets/{secret_id}",
                    "payload": {"data": b"{}"},
                }
            )
            logger.info(f"Initialized Secret Manager secret {secret_id}")
    except Exception as e:
        logger.warning(f"Could not ensure secret {secret_id}: {e}")

def delete_project_secret(project_id: str):
    if not GCP_PROJECT:
        return
    secret_id = f"shipzen-project-{project_id}"
    try:
        from google.cloud import secretmanager
        client = secretmanager.SecretManagerServiceClient()
        name = f"projects/{GCP_PROJECT}/secrets/{secret_id}"
        client.delete_secret(request={"name": name})
        logger.info(f"Successfully deleted Secret Manager secret {secret_id}")
    except Exception as e:
        logger.warning(f"Could not delete secret {secret_id}: {e}")


db_pool = None
_db_pool_lock = threading.Lock()

def get_db_connection():
    global db_pool
    if db_pool is None:
        with _db_pool_lock:
            if db_pool is None:  # Re-check after acquiring lock
                db_pool = ThreadedConnectionPool(1, 20, DATABASE_URL)
    conn = db_pool.getconn()
    conn.autocommit = False
    return conn

def close_db_connection(conn):
    if db_pool:
        db_pool.putconn(conn)
    else:
        conn.close()


DB_PING_EVERY = 30  # seconds
_last_db_ping = 0.0


def _ping_database():
    """Set shipzen_database_up from a trivial query. Runs on every replica so the
    signal survives a leader change; a broken connection is discarded, not pooled."""
    global _last_db_ping
    if time.time() - _last_db_ping < DB_PING_EVERY:
        return
    _last_db_ping = time.time()
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
        conn.rollback()
        shipzen_database_up.set(1)
        close_db_connection(conn)
    except Exception as e:
        shipzen_database_up.set(0)
        logger.warning(f"Database health check failed: {e}")
        if conn is not None and db_pool is not None:
            try:
                db_pool.putconn(conn, close=True)
            except Exception:
                pass


def _wait_for_schema(max_attempts: int = 30, delay: int = 10):
    """
    Block until the schema bootstrap Job has run and the projects table exists.
    On a fresh cluster the Job runs as an ArgoCD PostSync hook — this can take
    30-60s after the controller pod starts. Without this guard the controller
    would crash-loop with 'relation "projects" does not exist'.
    """
    for attempt in range(1, max_attempts + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM projects LIMIT 1;")
            logger.info("Database schema is ready.")
            return
        except psycopg2.OperationalError as e:
            logger.warning(
                f"DB not reachable yet (attempt {attempt}/{max_attempts}): {e}")
        except psycopg2.errors.UndefinedTable:
            logger.warning(
                f"Schema not ready yet (attempt {attempt}/{max_attempts}), waiting {delay}s...")
        except Exception as e:
            logger.warning(
                f"Unexpected DB error (attempt {attempt}/{max_attempts}): {e}")
        finally:
            if conn is not None:
                try:
                    close_db_connection(conn)
                except Exception:
                    pass
        time.sleep(delay)
    raise RuntimeError(
        f"Database schema not ready after {max_attempts * delay}s — aborting")


def check_namespace_exists(namespace: str) -> bool:
    try:
        k8s_core_api.read_namespace(name=namespace)
        return True
    except ApiException as e:
        if e.status == 404:
            return False
        raise


@shipzen_reconciliation_duration_seconds.time()
def reconcile():
    logger.info("Starting reconciliation loop...")
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=DictCursor) as cur:
            # Sweeper: Fail deployments stuck in Queued or Building for over an hour
            cur.execute("""
                UPDATE deployments 
                SET state = 'Failed', last_error = 'Deployment timed out in Queued/Building state' 
                WHERE state IN ('Queued', 'Building') 
                AND updated_at < NOW() - INTERVAL '60 minutes';
            """)
            conn.commit()

            # Filter out terminated projects to prevent loop slowdown
            cur.execute("SELECT * FROM projects WHERE status != 'Terminated';")
            projects = [dict(row) for row in cur.fetchall()]
    finally:
        close_db_connection(conn)

    # 1. Fetch Global Kubernetes State (O(1) API calls instead of O(N))
    global_deps = {}
    global_svcs = {}
    global_routes = {}
    try:
        _continue = None
        while True:
            all_deps = k8s_apps_api.list_deployment_for_all_namespaces(_continue=_continue)
            for d in all_deps.items:
                global_deps.setdefault(d.metadata.namespace, {})[d.metadata.name] = d
            _continue = all_deps.metadata._continue
            if not _continue:
                break

        _continue = None
        while True:
            all_svcs = k8s_core_api.list_service_for_all_namespaces(_continue=_continue)
            for s in all_svcs.items:
                global_svcs.setdefault(s.metadata.namespace, set()).add(s.metadata.name)
            _continue = all_svcs.metadata._continue
            if not _continue:
                break

        try:
            _continue = None
            while True:
                all_routes = k8s_custom_api.list_cluster_custom_object(
                    "gateway.networking.k8s.io", "v1", "httproutes", _continue=_continue)
                for r in all_routes.get("items", []):
                    global_routes.setdefault(r['metadata']['namespace'], set()).add(r['metadata']['name'])
                _continue = all_routes.get("metadata", {}).get("continue")
                if not _continue:
                    break
        except ApiException:
            pass

        global_ext_secrets = {}
        try:
            _continue = None
            while True:
                all_secrets = k8s_custom_api.list_cluster_custom_object(
                    "external-secrets.io", "v1beta1", "externalsecrets", _continue=_continue)
                for r in all_secrets.get("items", []):
                    global_ext_secrets.setdefault(r['metadata']['namespace'], set()).add(r['metadata']['name'])
                _continue = all_secrets.get("metadata", {}).get("continue")
                if not _continue:
                    break
        except ApiException:
            pass

    except Exception as e:
        logger.error(f"Failed to fetch global K8s state: {e}")
        return

    # Prune _project_failures entries for projects no longer in the active set
    # to prevent unbounded memory growth over time.
    active_ids = {row['id'] for row in projects}
    stale_keys = [k for k in _project_failures if k not in active_ids]
    for k in stale_keys:
        del _project_failures[k]
    for k in [k for k in _project_retry_at if k not in active_ids]:
        del _project_retry_at[k]
    _update_failing_gauge()

    # Clean up GitOps folders whose project no longer exists (e.g. after a DB reset).
    gc_orphan_tenant_folders({row['namespace'] for row in projects})
    # Push template changes (quota, policies...) to projects created before them.
    refresh_tenant_manifests(projects)

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
        futures = {}
        now = time.time()
        for row in projects:
            p_id = row['id']
            if not _project_due(p_id, now):
                logger.warning(f"Backing off project {p_id} after {_project_failures[p_id]} consecutive failures")
                continue
            futures[executor.submit(_reconcile_project, dict(row), global_deps, global_svcs, global_routes, global_ext_secrets)] = p_id

        for future in concurrent.futures.as_completed(futures):
            p_id = futures[future]
            try:
                future.result()
                _record_project_result(p_id, True, time.time())
            except Exception as e:
                _record_project_result(p_id, False, time.time())
                logger.error(f"Project {p_id} failed reconciliation: {e}")


def _reconcile_project(project_data: dict, global_deps: dict, global_svcs: dict, global_routes: dict, global_ext_secrets: dict):
    project_data["_id"] = project_data.pop("id")

    # Per-project connection — failure here cannot affect other projects
    project_conn = get_db_connection()
    try:
        project = ProjectSchema(**project_data)

        with project_conn.cursor(cursor_factory=DictCursor) as project_cur:
            if project.status == ProjectStatus.PROVISIONING:
                logger.info(
                    f"Provisioning project: {project.name} ({project.namespace})")
                manifests = render_tenant(project.namespace, project.id, project.name, project.subdomain)
                commit_manifests_to_git(project.namespace, "tenant.yaml", manifests)

                if check_namespace_exists(project.namespace):
                    ensure_project_secret(project.id)
                    project_cur.execute(
                        "UPDATE projects SET status = %s WHERE id = %s;",
                        (ProjectStatus.READY.value, project.id)
                    )
                    project_conn.commit()
                    logger.info(
                        f"Project {project.name} provisioned and Ready.")
                else:
                    logger.info(
                        f"Namespace {project.namespace} not yet visible; waiting for ArgoCD sync.")

            elif project.status == ProjectStatus.TERMINATING:
                logger.info(
                    f"Terminating project: {project.name} ({project.namespace})")
                commit_manifests_to_git(project.namespace, "tenant.yaml", "", delete=True)
                
                if check_namespace_exists(project.namespace):
                    logger.info(
                        f"Namespace {project.namespace} GitOps deletion triggered. Waiting for ArgoCD sync.")
                    project_conn.commit()
                else:
                    delete_gar_repository(project.id)
                    delete_project_secret(project.id)
                    # Update status to Terminated instead of hard-deleting the row
                    # to preserve audit log foreign keys and history
                    project_cur.execute(
                        "UPDATE projects SET status = 'Terminated' WHERE id = %s;", (project.id,))
                    project_conn.commit()
                    logger.info(
                        f"Project {project.name} permanently cleaned up.")

            elif project.status == ProjectStatus.FAILED:
                # FAILED means the last sweep hit an error (GitHub API down, a bad
                # manifest, ...). It used to be a dead end: nothing ever moved a
                # project out of it, and the API refuses deploys unless Ready or
                # Provisioning. Each sweep now retries from where it should be.
                if project.deleted_at is not None:
                    recovered = ProjectStatus.TERMINATING
                elif check_namespace_exists(project.namespace):
                    recovered = ProjectStatus.READY
                else:
                    recovered = ProjectStatus.PROVISIONING
                project_cur.execute("UPDATE projects SET status = %s WHERE id = %s AND status = %s;",
                                    (recovered.value, project.id, ProjectStatus.FAILED.value))
                project_conn.commit()
                logger.info(f"Project {project.name} recovered from Failed to {recovered.value}; retrying next sweep.")

            elif project.status == ProjectStatus.READY:
                if not check_namespace_exists(project.namespace):
                    shipzen_drift_total.inc()
                    logger.warning(
                        f"Drift detected! Namespace {project.namespace} missing for Ready project.")
                    project_cur.execute(
                        "UPDATE projects SET status = %s WHERE id = %s;",
                        (ProjectStatus.PROVISIONING.value, project.id)
                    )
                    project_conn.commit()
                else:
                    reconcile_deployments(
                        project_conn, project_cur, project, global_deps, global_svcs, global_routes, global_ext_secrets)
                    sync_vanity_route(project_cur, project)

    except Exception as e:
        # Use project_data['_id'] since 'id' was popped
        logger.error(f"Error reconciling project {project_data['_id']}: {e}")
        try:
            # Fix 3: Re-use project_conn to set FAILED state and avoid Connection Pool Exhaustion Deadlock.
            # A project being deleted keeps Terminating: marking it Failed would
            # risk the FAILED recovery path above treating it as live.
            project_conn.rollback()
            with project_conn.cursor() as err_cur:
                err_cur.execute(
                    "UPDATE projects SET status = %s WHERE id = %s AND status <> %s AND deleted_at IS NULL;",
                    (ProjectStatus.FAILED.value, project_data['_id'], ProjectStatus.TERMINATING.value)
                )
            project_conn.commit()
        except Exception as rb_err:
            logger.error(f"Failed to set FAILED state: {rb_err}")
    finally:
        close_db_connection(project_conn)


def render_tenant(namespace: str, project_id: str, name: str, subdomain=None) -> str:
    """tenant.yaml for a project. The namespace's slug and vanity labels are
    what the Kyverno hostname policy checks routes against."""
    return jinja_env.get_template("tenant.yaml.j2").render(
        namespace=namespace,
        project_id=project_id,
        project_slug=_k8s_slug(name),
        vanity=subdomain if valid_vanity(subdomain) else "",
        gar_registry=GAR_REGISTRY,
        gcp_project=GCP_PROJECT,
        egress_ports=TENANT_EGRESS_PORTS,
    )


# (subdomain, live deployment) last written per project, so the GitOps repo is
# only touched when something changed. Empty after a restart: one resync.
_vanity_synced: dict = {}


def sync_vanity_route(cur, project) -> None:
    """Point <subdomain>-shipzen.jeneeldumasia.codes at the project's live release.

    Written as vanity.yaml next to the releases; removed when the project has no
    vanity name or nothing live. tenant.yaml carries the name as a namespace
    label first, because the Kyverno hostname policy only admits it from there.
    """
    sub = project.subdomain if valid_vanity(project.subdomain) else None
    live = None
    if sub:
        # The release the project says is live (blue-green switch, instant
        # rollback), if it's actually up; else the newest running one.
        cur.execute(
            "SELECT deployment_id FROM deployments WHERE project_id = %s AND kind = 'production' AND state = 'Running' "
            "AND replicas > 0 ORDER BY (deployment_id = %s) DESC, created_at DESC LIMIT 1;",
            (project.id, project.live_deployment_id or ""))
        row = cur.fetchone()
        live = row[0] if row else None
    state = (sub, live)
    if _vanity_synced.get(project.id) == state:
        return
    try:
        commit_manifests_to_git(project.namespace, "tenant.yaml",
                                render_tenant(project.namespace, project.id, project.name, sub))
        if sub and live:
            manifest = jinja_env.get_template("vanity-route.yaml.j2").render(
                namespace=project.namespace,
                project_slug=_k8s_slug(project.name),
                hostname=vanity_hostname(sub),
                live_deployment=live,
            )
            commit_manifests_to_git(project.namespace, "vanity.yaml", manifest)
            logger.info(f"Vanity hostname {vanity_hostname(sub)} -> release {live}")
        else:
            commit_manifests_to_git(project.namespace, "vanity.yaml", "", delete=True)
        _vanity_synced[project.id] = state
    except Exception as e:
        logger.warning(f"Vanity route sync failed for {project.namespace}: {e}")


def promote_release(conn, cur, project, d_id: str) -> None:
    """Blue-green switch: this release is now the live one.

    The previous ones keep running for RELEASE_GRACE_MINUTES (scaled to 0
    afterwards, at the top of a later sweep), so the stable URL never points at
    a release that's already gone, and a rollback meanwhile is instant.
    Previews are never touched.
    """
    cur.execute("UPDATE projects SET live_deployment_id = %s WHERE id = %s;", (d_id, project.id))
    cur.execute(
        "UPDATE deployments SET scale_down_after = NOW() + make_interval(mins => %s) "
        "WHERE project_id = %s AND deployment_id != %s AND kind = 'production' AND state = 'Running' "
        "AND replicas > 0 AND scale_down_after IS NULL;",
        (RELEASE_GRACE_MINUTES, project.id, d_id))
    # Keep the newest KEEP_RELEASES scaled-down releases as rollback targets;
    # older ones become Superseded, and the orphan cleanup removes their
    # Deployment, Service, HTTPRoute, ExternalSecret and GitOps file (task 22).
    cur.execute(
        """UPDATE deployments SET state = 'Superseded'
           WHERE deployment_id IN (
               SELECT deployment_id FROM deployments
               WHERE project_id = %s AND kind = 'production' AND state = 'Running' AND replicas = 0
               ORDER BY created_at DESC OFFSET %s);""",
        (project.id, KEEP_RELEASES))
    conn.commit()
    shipzen_deployment_success_total.inc()


def preview_url(project, d_id: str) -> str:
    return f"https://{d_id[:8]}-{_k8s_slug(project.name)}-shipzen.jeneeldumasia.codes"


def announce_preview(conn, project, d_id: str, db_dep: dict) -> None:
    """Email the team and comment the preview URL on the pull request (once each)."""
    url = preview_url(project, d_id)
    pr = db_dep.get('pr_number')
    notify_deployment(conn, _redis_client, d_id, "preview", f"Pull request #{pr}\nPreview: {url}")
    try:
        if not _redis_client.set(f"shipzen:pr-comment:{d_id}", "1", nx=True, ex=7 * 24 * 3600):
            return
        sha = (db_dep.get('commit_sha') or "")[:7]
        body = f"**ShipZen preview** is ready: {url}" + (f"\n\nBuilt from `{sha}`." if sha else "")
        if not comment_on_pull_request(db_dep['repo_url'], pr, body):
            logger.info(f"Could not comment on PR #{pr} (the GitHub App may lack Pull requests: write)")
    except Exception as e:
        logger.warning(f"Preview comment for {d_id} failed: {type(e).__name__}")


SCALING_ANNOTATION = "shipzen.jeneeldumasia.codes/scaling"


def release_scaling(project, d_id: str, db_dep: dict) -> dict:
    """Size and instance count for one release.

    The live release runs the project's size and min..max instances (HPA when
    max > min); other releases (new ones before promotion, previous ones in
    their grace period or scaled to 0) keep the replicas the database says.
    """
    size_name = project.instance_size if size_spec(project.instance_size) is not None else "small"
    mn, mx = project.min_instances or 1, project.max_instances or 1
    if scaling_problem(size_name, mn, mx):
        size_name, mn, mx = "small", 1, 1
    spec = size_spec(size_name)
    db_replicas = db_dep.get('replicas', 1)
    is_live = (db_dep.get('state') == 'Running' and (db_replicas or 0) > 0
               and (db_dep.get('kind') or 'production') == 'production'
               and project.live_deployment_id in (None, d_id))
    if not is_live:
        mn = mx = db_replicas if db_replicas is not None else 1
    return {
        "replicas": mn, "min_instances": mn, "max_instances": mx, "autoscale": is_live and mx > mn,
        "cpu_request": spec["cpu"], "memory_request": spec["memory"],
        "cpu_limit": spec["cpu_limit"], "memory_limit": spec["memory_limit"],
        "scaling_key": f"{size_name}:{mn}:{mx}",
    }


def reconcile_deployments(conn, cur, project, global_deps, global_svcs, global_routes, global_ext_secrets):
    """Reconciles Deployments, Services, and HTTPRoutes for a ready project namespace."""
    # Blue-green: previous releases whose grace period is over scale to 0 now
    # (never the live one, e.g. after an instant rollback made it live again).
    cur.execute(
        "UPDATE deployments SET replicas = 0, scale_down_after = NULL "
        "WHERE project_id = %s AND scale_down_after <= NOW() "
        "AND deployment_id IS DISTINCT FROM (SELECT live_deployment_id FROM projects WHERE id = %s);",
        (project.id, project.id))
    conn.commit()
    cur.execute("SELECT * FROM deployments WHERE project_id = %s;",
                (project.id,))
    db_deployments = {str(row['deployment_id']): dict(row)
                      for row in cur.fetchall()}

    try:
        k8s_dep_names = global_deps.get(project.namespace, {})
        k8s_svc_names = global_svcs.get(project.namespace, set())
        k8s_route_names = global_routes.get(project.namespace, set())

        k8s_ext_secret_names = global_ext_secrets.get(project.namespace, set())

        # 1. Missing or Drifted Deployments
        for d_id, db_dep in db_deployments.items():
            if db_dep['state'] in ['Running', 'Verifying', 'Deploying']:
                if pinned_image(db_dep) is None:
                    logger.warning(f"Release {d_id} is {db_dep['state']} but has no image; not rendering it.")
                    continue
                k8s_dep = k8s_dep_names.get(d_id)
                drifted = False
                
                scaling = release_scaling(project, d_id, db_dep)
                if k8s_dep:
                    # Check for deep configuration drift
                    k8s_replicas = k8s_dep.spec.replicas if k8s_dep.spec.replicas is not None else 1
                    k8s_image = k8s_dep.spec.template.spec.containers[0].image if k8s_dep.spec.template.spec.containers else None
                    k8s_scaling = (k8s_dep.metadata.annotations or {}).get(SCALING_ANNOTATION)
                    # With an HPA the replica count is the HPA's to set.
                    replicas_off = not scaling["autoscale"] and k8s_replicas != scaling["replicas"]
                    if replicas_off or k8s_scaling != scaling["scaling_key"] or k8s_image != pinned_image(db_dep):
                        drifted = True
                
                # Handle deployments without a Kubernetes Deployment
                if not k8s_dep:
                    if db_dep['state'] in ("Building", "Queued", "Verifying", "Failed"):
                        continue
                    # If state is Deploying or Running but no K8s Deployment exists, drift reconciliation below will create it.

                missing_resources = (
                    not k8s_dep or
                    f"{d_id}-svc" not in k8s_svc_names or
                    f"{d_id}-route" not in k8s_route_names or
                    f"{d_id}-secrets" not in k8s_ext_secret_names
                )
                
                if missing_resources or drifted:
                    shipzen_drift_total.inc()
                    logger.warning(
                        f"Drift: Deployment {d_id} is missing or drifted in K8s. Reconciling...")
                    ensure_project_secret(project.id)
                    template = jinja_env.get_template("app-deployment.yaml.j2")
                    manifests = template.render(
                        deployment_name=d_id,
                        deployment_id=d_id,
                        namespace=project.namespace,
                        project_id=project.id,
                        project_name=_k8s_slug(project.name),
                        image_uri=pinned_image(db_dep),
                        port=_safe_port(db_dep.get('port')),
                        health_check_path=_safe_health_path(db_dep.get('health_check_path')),
                        **scaling,
                    )
                    commit_manifests_to_git(project.namespace, f"{d_id}.yaml", manifests)
                    
                    if not k8s_dep:
                        continue  # Can't check replicas yet
                
                if k8s_dep:
                    k8s_dep = k8s_dep_names[d_id]
                    ready_replicas = k8s_dep.status.ready_replicas or 0
                    is_progressing = any(c.type == 'Progressing' and c.status == 'True' and c.reason != 'NewReplicaSetAvailable' for c in (k8s_dep.status.conditions or []))

                    # A previous release that the controller itself scaled to 0 (when a
                    # newer one went live) has no ready pods by design. Treating it as a
                    # crash loop marked every superseded release Failed, which also left
                    # Rollback with nothing to roll back to.
                    intentionally_scaled_down = (db_dep.get('replicas') or 0) == 0
                    if ready_replicas > 0:
                        # Count consecutive down sweeps only: two short restarts
                        # days apart used to add up and mark a healthy release Failed.
                        _deployment_failures.pop(d_id, None)
                    if ready_replicas == 0 and db_dep['state'] == 'Running' and not intentionally_scaled_down:
                        _deployment_failures[d_id] = _deployment_failures.get(d_id, 0) + 1
                        if _deployment_failures[d_id] >= 2 and not is_progressing:
                            shipzen_drift_total.inc()
                            logger.warning(
                                f"Drift: Deployment {d_id} is failing in K8s (CrashLoopBackOff).")
                            cur.execute(
                                "UPDATE deployments SET state = %s, last_error = %s WHERE deployment_id = %s "
                                "AND state = 'Running';",
                                ('Failed', 'Kubernetes Deployment Failed/CrashLoopBackOff', d_id)
                            )
                            if cur.rowcount == 0:
                                continue  # changed since this sweep read it
                            conn.commit()
                            notify_deployment(conn, _redis_client, d_id, "down",
                                              "The app's instances keep crashing. Check the logs on the deployment page.")
                            try:
                                _redis_client.publish(f"shipzen:status:{d_id}", json.dumps(
                                    {"state": "Failed", "last_error": "Kubernetes Deployment Failed/CrashLoopBackOff"}))
                            except Exception as pub_e:
                                logger.warning(
                                    f"Failed to publish to Redis: {pub_e}")
                    elif ready_replicas == 0 and db_dep['state'] in ['Deploying', 'Verifying']:
                        _deployment_failures.pop(d_id, None)
                        import datetime
                        time_since_update = (datetime.datetime.now(datetime.timezone.utc) - db_dep['updated_at'].astimezone(datetime.timezone.utc)).total_seconds()
                        if time_since_update > 300:
                            shipzen_drift_total.inc()
                            logger.warning(f"Drift: Deployment {d_id} timed out in {db_dep['state']} state.")
                            cur.execute(
                                "UPDATE deployments SET state = %s, last_error = %s WHERE deployment_id = %s "
                                "AND state IN ('Deploying', 'Verifying');",
                                ('Failed', 'Deployment timed out / CrashLoopBackOff', d_id)
                            )
                            if cur.rowcount == 0:
                                continue  # cancelled or changed since this sweep read it
                            conn.commit()
                            notify_deployment(conn, _redis_client, d_id, "failed",
                                              "The new release didn't become ready within 5 minutes "
                                              "(it crashed or never answered its health check).")
                            try:
                                _redis_client.publish(f"shipzen:status:{d_id}", json.dumps(
                                    {"state": "Failed", "last_error": "Deployment timed out / CrashLoopBackOff"}))
                            except Exception as pub_e:
                                logger.warning(f"Failed to publish to Redis: {pub_e}")
                    elif ready_replicas > 0 and db_dep['state'] in ['Deploying', 'Verifying']:
                        _deployment_failures.pop(d_id, None)
                        logger.info(
                            f"Deployment {d_id} is now Running (Ready Replicas: {ready_replicas})")
                        # Only from where this sweep saw it: a deploy cancelled since
                        # (now Failed) must not go live, or overwrite its cancellation.
                        cur.execute(
                            "UPDATE deployments SET state = %s, last_error = NULL WHERE deployment_id = %s "
                            "AND state IN ('Deploying', 'Verifying');",
                            ('Running', d_id)
                        )
                        if cur.rowcount == 0:
                            logger.info(f"Deployment {d_id} changed (cancelled?) since this sweep read it; "
                                        "not making it live.")
                            continue
                        if (db_dep.get('kind') or 'production') == 'preview':
                            # A pull request preview never becomes the live release;
                            # it replaces the PR's previous preview instead.
                            cur.execute(
                                "UPDATE deployments SET state = 'Superseded' WHERE project_id = %s "
                                "AND kind = 'preview' AND pr_number = %s AND deployment_id != %s "
                                "AND state = 'Running';", (project.id, db_dep.get('pr_number'), d_id))
                            conn.commit()
                            shipzen_deployment_success_total.inc()
                            announce_preview(conn, project, d_id, db_dep)
                        else:
                            promote_release(conn, cur, project, d_id)
                            notify_deployment(conn, _redis_client, d_id, "live")
                        try:
                            _redis_client.publish(f"shipzen:status:{d_id}", json.dumps(
                                {"state": "Running", "last_error": None}))
                        except Exception as pub_e:
                            logger.warning(
                                f"Failed to publish to Redis: {pub_e}")

        # 2. Orphan Resources Cleanup
        # States that indicate a live or in-flight deployment — never garbage collect these.
        _LIVE_STATES = {'Running', 'Verifying', 'Deploying', 'Queued', 'Building'}
        for k8s_name in k8s_dep_names.keys():
            if k8s_name not in db_deployments or db_deployments[k8s_name]['state'] not in _LIVE_STATES:
                shipzen_drift_total.inc()
                logger.warning(
                    f"Drift: Orphan Deployment {k8s_name} found in K8s. Cleaning up via GitOps...")
                commit_manifests_to_git(project.namespace, f"{k8s_name}.yaml", "", delete=True)
                try:
                    k8s_core_api.delete_namespaced_service(
                        name=f"{k8s_name}-svc", namespace=project.namespace)
                    k8s_custom_api.delete_namespaced_custom_object(
                        group="gateway.networking.k8s.io",
                        version="v1",
                        namespace=project.namespace,
                        plural="httproutes",
                        name=f"{k8s_name}-route"
                    )
                except ApiException:
                    pass

        # 3. Update active_deployments metric
        running_count = sum(
            1 for d_id, db_dep in db_deployments.items()
            if db_dep['state'] == 'Running' and d_id in k8s_dep_names and (k8s_dep_names[d_id].status.ready_replicas or 0) > 0
        )
        shipzen_active_deployments.labels(
            namespace=project.namespace).set(running_count)

    except Exception as e:
        logger.error(f"Error reconciling deployments for {project.name}: {e}")


def reconcile_single_project_by_id(project_id: str, global_deps: dict = None, global_svcs: dict = None, global_routes: dict = None, global_ext_secrets: dict = None):
    """Targeted reconciliation for a single project triggered by real-time events."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=DictCursor) as cur:
            cur.execute("SELECT * FROM projects WHERE id = %s AND status != 'Terminated';", (project_id,))
            row = cur.fetchone()
            if not row:
                return
            project_data = dict(row)
    finally:
        close_db_connection(conn)

    namespace = project_data.get("namespace", "default")
    # If any listing fails, skip this event: reconciling against a partial view
    # (an empty list looks like "nothing exists") could recreate or remove
    # objects wrongly. The next full sweep, every few seconds, covers it.
    try:
        if global_deps is None:
            global_deps = {}
            for d in k8s_apps_api.list_namespaced_deployment(namespace=namespace).items:
                global_deps.setdefault(namespace, {})[d.metadata.name] = d
        if global_svcs is None:
            global_svcs = {}
            for s in k8s_core_api.list_namespaced_service(namespace=namespace).items:
                global_svcs.setdefault(namespace, set()).add(s.metadata.name)
        if global_routes is None:
            global_routes = {}
            routes = k8s_custom_api.list_namespaced_custom_object(
                "gateway.networking.k8s.io", "v1", namespace, "httproutes")
            for r in routes.get("items", []):
                global_routes.setdefault(namespace, set()).add(r['metadata']['name'])
        if global_ext_secrets is None:
            global_ext_secrets = {}
            secrets = k8s_custom_api.list_namespaced_custom_object(
                "external-secrets.io", "v1beta1", namespace, "externalsecrets")
            for r in secrets.get("items", []):
                global_ext_secrets.setdefault(namespace, set()).add(r['metadata']['name'])
    except ApiException as e:
        if e.status != 404:
            logger.warning(f"Event for project {project_id} skipped; could not read {namespace}: {e.status} {e.reason}")
            return
    except Exception as e:
        logger.warning(f"Event for project {project_id} skipped; could not read {namespace}: {e}")
        return
    # A 404 means that kind isn't installed: treat it as having none.
    global_deps, global_svcs, global_routes, global_ext_secrets = (
        x if x is not None else {} for x in (global_deps, global_svcs, global_routes, global_ext_secrets))

    _reconcile_project(project_data, global_deps, global_svcs, global_routes, global_ext_secrets)
    logger.info(f"Targeted event-driven reconciliation finished for project {project_id}")


# ── Health check ──────────────────────────────────────────────────────────────
# Liveness used to hit the Prometheus metrics server, which answers 200 even if
# the reconcile loop is hung (e.g. on a stuck network call), so a wedged leader
# kept its lease and passed every probe. /healthz checks the loop itself.
LOOP_STALE_SECONDS = 300         # one loop pass (incl. a full sweep) normally takes seconds
RECONCILE_STALE_SECONDS = 600    # leader normally finishes a full sweep every ~15 s
_health = {"loop_tick": 0.0, "last_reconcile": 0.0, "leader": False}


def _health_status():
    now = time.time()
    if not _health["loop_tick"]:
        return 503, "starting"
    if now - _health["loop_tick"] > LOOP_STALE_SECONDS:
        return 503, f"main loop stalled for {int(now - _health['loop_tick'])}s"
    if _health["leader"] and _health["last_reconcile"] and now - _health["last_reconcile"] > RECONCILE_STALE_SECONDS:
        return 503, f"leader has not completed a reconcile for {int(now - _health['last_reconcile'])}s"
    return 200, "ok"


def start_health_server(port: int = 8081):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            code, msg = _health_status() if self.path == "/healthz" else (404, "not found")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(msg.encode())

    server = HTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    logger.info(f"Health server on :{port}/healthz")


def main():
    start_metrics_server(port=9090)
    start_health_server(port=8081)
    _wait_for_schema()

    elector = LeaderElector()
    elector.start()

    # Start event listener thread for real-time Redis pub/sub
    event_thread = threading.Thread(target=event_listener_loop, args=(elector,), daemon=True)
    event_thread.start()

    def handle_shutdown(signum, frame):
        logger.info("Shutdown signal received. Stepping down and releasing lease...")
        elector.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_shutdown)
    signal.signal(signal.SIGINT, handle_shutdown)

    last_full_reconcile = 0.0
    standby_logged = False

    logger.info("ShipZen Controller started. Entering Leader Election & Event Loop.")

    while True:
        try:
            is_leader = elector.is_leader
            if is_leader:
                if standby_logged:
                    logger.info("Promoted to Leader! Running active reconciliation.")
                    standby_logged = False

                # 1. Drain immediate event-driven workqueue items
                while not _work_queue.empty():
                    try:
                        p_id = _work_queue.get_nowait()
                        reconcile_single_project_by_id(p_id)
                        _work_queue.task_done()
                    except queue.Empty:
                        break
                    except Exception as q_err:
                        logger.error(f"Error processing workqueue item {p_id}: {q_err}")

                # 2. Periodic full cluster self-healing sweep
                now = time.time()
                if now - last_full_reconcile >= RECONCILIATION_INTERVAL:
                    reconcile()
                    last_full_reconcile = time.time()
                    _health["last_reconcile"] = last_full_reconcile
            else:
                # Drain the queue to prevent memory leak in case we just lost leadership
                while not _work_queue.empty():
                    try:
                        _work_queue.get_nowait()
                        _work_queue.task_done()
                    except queue.Empty:
                        break
                        
                if not standby_logged:
                    logger.info("Pod is currently in Standby (follower mode). Active leader holds lease.")
                    standby_logged = True

            _ping_database()
            _health["loop_tick"] = time.time()
            _health["leader"] = elector.is_leader
            time.sleep(2)
        except Exception as loop_e:
            logger.error(f"Error in controller main loop: {loop_e}")
            time.sleep(5)


if __name__ == "__main__":
    main()
