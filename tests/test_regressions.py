"""Regression tests for bugs found in the October 2026 review and live testing.

Each test names the bug it pins. Tests that need PostgreSQL skip when it isn't
reachable at DATABASE_URL; everything else runs with no external services.
"""
import asyncio
import datetime
import inspect
import time
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import pytest
import yaml

from _component import ROOT, load, postgres_available

api = load("api")
worker = load("worker")
controller = load("controller")

needs_pg = pytest.mark.skipif(not postgres_available(), reason="PostgreSQL not reachable at DATABASE_URL")


# ── API ──────────────────────────────────────────────────────────────────────

def test_project_name_cannot_inject_yaml():
    """A quote/newline/--- in a project name used to add objects to GitOps YAML."""
    evil = 'demo"\n---\nkind: ClusterRoleBinding'
    with pytest.raises(Exception):
        api.CreateProjectRequest(name=evil, namespace="demo-ns")
    assert api.CreateProjectRequest(name="My App 2", namespace="demo-ns").name == "My App 2"


def test_restart_targets_the_deployment_the_controller_creates():
    """Restart patched '<id[:8]>-<name>'; the controller names Deployments by full id."""
    src = inspect.getsource(api.restart_deployment)
    assert "deployment_name = deployment_id" in src


def test_rate_limit_key_ignores_spoofable_headers():
    def req(headers):
        return NS(headers=headers, client=NS(host="10.0.0.5"), scope={"client": ("10.0.0.5", 1)})
    with patch.object(api, "get_remote_address", lambda r: "10.0.0.5"):
        a = api._user_id_or_ip(req({"CF-Connecting-IP": "1.2.3.4", "Authorization": "Bearer aaa"}))
        b = api._user_id_or_ip(req({"CF-Connecting-IP": "1.2.3.4", "Authorization": "Bearer bbb",
                                    "X-Forwarded-For": "9.9.9.9"}))
    assert a == b == "ip:1.2.3.4"  # rotating tokens or faking XFF no longer changes the bucket


def test_rate_limits_are_shared_through_redis(monkeypatch):
    # In memory, each uvicorn worker in each replica had its own counters, so a
    # client got (replicas x workers) times every limit.
    rl = api._user_id_or_ip.__globals__  # the ratelimit module's namespace
    assert api.app.state.limiter._storage_uri.startswith("redis://")
    monkeypatch.setenv("REDIS_HOST", "redis-master")
    monkeypatch.setenv("REDIS_PORT", "6379")
    monkeypatch.setenv("REDIS_PASSWORD", "p@ss/w:rd")
    assert rl["_storage_uri"]() == "redis://:p%40ss%2Fw%3Ard@redis-master:6379"
    monkeypatch.delenv("REDIS_PASSWORD")
    assert rl["_storage_uri"]() == "redis://redis-master:6379"


def test_every_http_route_is_rate_limited():
    from fastapi.routing import APIRoute
    from _component import all_routes
    limited = set(api.app.state.limiter._route_limits)
    unlimited = [r.path for r in all_routes(api.app)
                 if isinstance(r, APIRoute) and r.path != "/metrics"
                 and f"{r.endpoint.__module__}.{r.endpoint.__name__}" not in limited]
    assert unlimited == []


def test_metrics_endpoint_is_internal_only():
    from fastapi.testclient import TestClient
    client = TestClient(api.app)
    assert client.get("/metrics", headers={"CF-Connecting-IP": "1.2.3.4"}).status_code == 404
    r = client.get("/metrics")
    assert r.status_code == 200 and "shipzen_api_requests_total" in r.text


def test_github_allowlist_rejects_unlisted_users():
    auth = api.get_current_user.__globals__  # api's auth module namespace
    resp_user = MagicMock(status_code=200, json=lambda: {"id": 42, "login": "stranger"})
    resp_mail = MagicMock(status_code=200, json=lambda: [])
    client = MagicMock()
    client.get = MagicMock(side_effect=[resp_user, resp_mail])
    from fastapi.security import HTTPAuthorizationCredentials
    import sys
    import types
    no_invites = types.ModuleType("database")
    no_invites.find_access_invitation = lambda *a: None
    with patch.dict(auth, {"_http_client": client, "GITHUB_ENABLED": True,
                           "ALLOWED_GITHUB_USERS": {"jeneeldumasia"}}), \
         patch.dict(sys.modules, {"database": no_invites}):
        async def call():
            fut = asyncio.Future()
            fut.set_result(None)
            client.get.side_effect = [_awaitable(resp_user), _awaitable(resp_mail)]
            return await auth["get_current_user"](HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok-x"))
        with pytest.raises(Exception) as e:
            asyncio.run(call())
    assert getattr(e.value, "status_code", None) == 403


def _awaitable(value):
    async def _f():
        return value
    return _f()


@pytest.mark.asyncio
async def test_sse_log_stream_honours_its_deadline():
    """The 5-minute SSE cap was only checked when a message arrived."""
    # __wrapped__: the function under the rate limiter, which needs a real Request.
    resp = await api.stream_logs.__wrapped__(None, "p1", "quiet", project={})
    gen = resp.body_iterator
    real, calls = time.time, {"n": 0}

    def clock():
        calls["n"] += 1
        return real() if calls["n"] <= 2 else real() + 600

    pubsub = MagicMock()
    pubsub.subscribe = MagicMock(side_effect=lambda *a: _awaitable(None))
    pubsub.get_message = MagicMock(side_effect=lambda **k: _awaitable(None))
    pubsub.unsubscribe = MagicMock(side_effect=lambda *a: _awaitable(None))
    pubsub.close = MagicMock(side_effect=lambda *a: _awaitable(None))
    with patch.object(api._aioredis_client, "pubsub", return_value=pubsub), patch.object(api.time, "time", clock), \
            patch.object(api._aioredis_client, "lrange", side_effect=lambda *a: _awaitable([])):
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(gen.__anext__(), timeout=3)


# ── API + PostgreSQL ─────────────────────────────────────────────────────────

@pytest.fixture
def db():
    import os
    import psycopg2
    from psycopg2.extras import DictCursor
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    cur = conn.cursor(cursor_factory=DictCursor)
    cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    from _component import apply_migrations
    apply_migrations(os.environ["DATABASE_URL"])
    cur.execute("INSERT INTO users (id,email,role) VALUES ('owner','o@x','user'),('viewer','v@x','user')")
    cur.execute("INSERT INTO projects (id,owner_id,name,namespace,status) VALUES ('p1','owner','demo','demo-ns','Ready')")
    cur.execute("INSERT INTO project_members VALUES ('p1','owner','owner'),('p1','viewer','viewer')")
    yield cur
    conn.close()


def _client_as(user_id):
    from fastapi.testclient import TestClient
    auth_get_user = api.get_current_user
    api.app.dependency_overrides[auth_get_user] = lambda: NS(user_id=user_id, role="user", is_admin=False)
    return TestClient(api.app)


@needs_pg
def test_viewer_cannot_deploy(db):
    r = _client_as("viewer").post("/projects/p1/deployments", json={"repo_url": "https://github.com/x/y"})
    api.app.dependency_overrides.clear()
    assert r.status_code == 403


@needs_pg
def test_rollback_goes_to_the_previous_release(db):
    def release(dep_id, image):
        db.execute("INSERT INTO deployments (deployment_id,project_id,repo_url,image_uri,replicas,port,state) "
                   "VALUES (%s,'p1','r',%s,1,8080,'Running')", (dep_id, image))
        db.execute("UPDATE deployments SET replicas = 0 WHERE project_id='p1' AND deployment_id != %s "
                   "AND state='Running' AND replicas > 0", (dep_id,))
        time.sleep(0.02)
    release("v1", "app:v1")
    release("v2", "app:v2")
    r = _client_as("owner").post("/projects/p1/rollback")
    api.app.dependency_overrides.clear()
    db.execute("SELECT image_uri, replicas FROM deployments WHERE deployment_id=%s", (r.json()["deployment_id"],))
    assert dict(db.fetchone()) == {"image_uri": "app:v1", "replicas": 1}


@needs_pg
def test_first_user_is_not_automatically_admin(db, monkeypatch):
    database = api.get_current_user.__globals__.get("get_or_create_user") or __import__("database").get_or_create_user
    db.execute("DELETE FROM project_members; DELETE FROM projects; DELETE FROM users;")
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    monkeypatch.setenv("ADMIN_GITHUB_USERS", "jeneeldumasia")
    assert database("u1", "a@x", "someone")["role"] == "user"
    assert database("u2", "b@x", "jeneeldumasia")["role"] == "admin"


# ── Worker ───────────────────────────────────────────────────────────────────

def test_worker_releases_slot_on_rollback_messages():
    """Early returns skipped the semaphore release; 20 rollbacks froze the worker."""
    sm = MagicMock()
    sm.get_deployment.return_value = {"state": "Queued", "project_id": "p1"}
    start = worker._semaphore._value
    for i in range(25):
        worker._semaphore.acquire()
        worker._process_and_release(MagicMock(), sm, "1-0",
                                    {"deployment_id": f"d{i}", "repo_url": "r", "image_name": "i", "is_rollback": "true"})
    assert worker._semaphore._value == start


def test_worker_reads_init_container_logs():
    c = MagicMock()
    c.read_namespaced_pod.return_value = NS(spec=NS(init_containers=[NS(name="setup")], containers=[NS(name="kaniko")]))
    c.read_namespaced_pod_log.side_effect = lambda **k: {"setup": "cloning\n", "kaniko": "pushed\n"}[k["container"]]
    with patch.object(worker, "core_v1", c):
        assert worker._build_containers("pod") == ["setup", "kaniko"]
        assert worker._read_container_log("pod", "setup") == "cloning\n"


def test_crane_token_is_not_passed_on_the_command_line():
    # crane logs in through _crane_login (used by monitor_job) since builds were
    # moved to staging + digest promotion.
    src = inspect.getsource(worker._crane_login)
    assert "--password-stdin" in src and '"-p"' not in src
    assert "_crane_login(" in inspect.getsource(worker.monitor_job)


# ── Controller ───────────────────────────────────────────────────────────────

def test_superseded_release_is_not_marked_crashlooping():
    controller.commit_manifests_to_git = MagicMock()
    controller._redis_client = MagicMock()
    now = datetime.datetime.now(datetime.timezone.utc)
    rows = [{"deployment_id": "old", "state": "Running", "replicas": 0, "image_uri": "i:1", "updated_at": now},
            {"deployment_id": "new", "state": "Running", "replicas": 1, "image_uri": "i:2", "updated_at": now}]

    def k8s(img, n, ready):
        return NS(spec=NS(replicas=n, template=NS(spec=NS(containers=[NS(image=img)]))),
                  status=NS(ready_replicas=ready, conditions=[]))
    deps = {"ns": {"old": k8s("i:1", 0, 0), "new": k8s("i:2", 1, 1)}}
    names = {"ns": {"old-svc", "new-svc"}}, {"ns": {"old-route", "new-route"}}, {"ns": {"old-secrets", "new-secrets"}}
    cur = MagicMock()
    cur.fetchall.return_value = rows
    for _ in range(3):
        controller.reconcile_deployments(MagicMock(), cur, NS(id="p1", namespace="ns", name="d"), deps, *names)
    failed = [c.args[1] for c in cur.execute.call_args_list if "last_error" in c.args[0] and c.args[1][0] == "Failed"]
    assert failed == []


def test_failing_project_is_retried_with_backoff_not_dropped():
    """Three failures used to skip a project until the controller restarted."""
    controller._project_failures.clear()
    controller._project_retry_at.clear()
    t = 1000.0
    for _ in range(3):
        controller._record_project_result("p1", False, t)
    assert not controller._project_due("p1", t)
    assert controller._project_due("p1", t + controller.PROJECT_BACKOFF_BASE_SECONDS)
    for _ in range(20):
        controller._record_project_result("p1", False, t)
    assert controller._project_due("p1", t + controller.PROJECT_BACKOFF_MAX_SECONDS)
    assert controller.shipzen_projects_failing._value.get() == 1  # drives ProjectsNotReconciling
    controller._record_project_result("p1", True, t)
    assert controller._project_due("p1", t) and "p1" not in controller._project_failures
    assert controller.shipzen_projects_failing._value.get() == 0


def test_targeted_reconcile_skips_when_kubernetes_cannot_be_read():
    """A failed listing used to be swallowed, and the project was reconciled
    against an empty view, as if none of its objects existed."""
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = {"id": "p1", "namespace": "ns"}
    apps = MagicMock()
    apps.list_namespaced_deployment.side_effect = controller.ApiException(status=500, reason="boom")
    with patch.object(controller, "get_db_connection", lambda: conn), \
         patch.object(controller, "close_db_connection", lambda c: None), \
         patch.object(controller, "k8s_apps_api", apps, create=True), \
         patch.object(controller, "_reconcile_project") as rec:
        controller.reconcile_single_project_by_id("p1")
    rec.assert_not_called()


def test_project_names_are_slugged_before_rendering():
    assert controller._k8s_slug('x"\n---\nkind: Evil') == "x-kind-evil"
    assert controller._k8s_slug("My App") == "my-app"


def test_release_slug_matches_the_ui():
    """The UI rebuilds the release hostname for its app link (k8sSlug in
    ui/src/lib/api.ts); ui/src/lib/api.test.mts checks the same cases."""
    import json
    cases = json.loads((ROOT / "tests/fixtures/slug-cases.json").read_text())["cases"]
    for case in cases:
        assert controller._k8s_slug(case["name"]) == case["slug"], case["name"]


def test_orphan_gc_removes_only_unowned_folders():
    listing = {"namespaces": [{"name": n, "type": "dir"} for n in ("live", "orphan")],
               "orphan": [{"name": "tenant.yaml", "type": "file"}]}

    def fake_get(url, **k):
        return MagicMock(status_code=200, json=lambda: listing[url.rstrip("/").split("/")[-1]])
    deleted = []
    with patch.object(controller, "get_github_app_token", lambda u, write=False: "t"), \
         patch.object(controller.requests, "get", fake_get), \
         patch.object(controller, "commit_manifests_to_git", lambda ns, fn, c, delete=False: deleted.append(ns)):
        controller._orphan_gc_counter = controller.ORPHAN_GC_EVERY - 1
        controller.gc_orphan_tenant_folders({"live"})
    assert deleted == ["orphan"]


def test_controller_health_fails_when_loop_stalls():
    h = controller._health
    h.update(loop_tick=time.time(), leader=True, last_reconcile=time.time())
    assert controller._health_status()[0] == 200
    h.update(loop_tick=time.time() - controller.LOOP_STALE_SECONDS - 1)
    assert controller._health_status()[0] == 503


# ── Manifests and observability config ───────────────────────────────────────

def test_tenant_appset_cascades_deletes():
    appset = yaml.safe_load((ROOT / "infra/system/applicationset.yaml").read_text())
    assert "resources-finalizer.argocd.argoproj.io" in appset["spec"]["template"]["metadata"]["finalizers"]


def test_alert_rules_and_dashboards_only_query_exported_metrics():
    import re
    exported = set()
    for f in ["worker/metrics.py", "controller/metrics.py", *sorted(str(p.relative_to(ROOT)) for p in (ROOT / "api").glob("*.py"))]:
        exported |= set(re.findall(r"['\"](shipzen_[a-z_]+)['\"]", (ROOT / f).read_text()))
    rules = (ROOT / "infra/system/shipzen-alerts.yaml").read_text() + (ROOT / "infra/system/grafana-dashboards.yaml").read_text()
    used = {m.rstrip("_") for m in re.findall(r"\b(shipzen_[a-z_]+?)(?:_bucket|_count|_sum)?\b(?=[\[{(\s>])", rules)}
    missing = {m for m in used if m not in exported and not m.startswith("shipzen_io")}
    assert not missing, f"rules query metrics nothing exports: {missing}"


def test_grafana_dashboards_are_generated_from_source():
    """infra/system/grafana-dashboards.yaml must be the output of observability/dashboards.py."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("dashboards", ROOT / "observability/dashboards.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert (ROOT / "infra/system/grafana-dashboards.yaml").read_text() == mod.render(), \
        "run: python observability/dashboards.py"


def test_every_shipzen_alert_has_plain_language_text():
    import importlib.util
    spec = importlib.util.spec_from_file_location("dashboards", ROOT / "observability/dashboards.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rules = yaml.safe_load((ROOT / "infra/system/shipzen-alerts.yaml").read_text())
    names = {r["alert"] for g in rules["spec"]["groups"] for r in g["rules"]}
    assert names <= set(mod.PROBLEM_TEXT), f"add to PROBLEM_TEXT: {names - set(mod.PROBLEM_TEXT)}"


@pytest.mark.parametrize("gh_status,remaining,expected", [(401, "4999", 401), (403, "0", 503), (502, None, 503)])
def test_github_errors_are_not_all_reported_as_invalid_token(gh_status, remaining, expected):
    """Any non-200 from GitHub used to become 401 'Invalid GitHub token'."""
    auth = api.get_current_user.__globals__
    resp = MagicMock(status_code=gh_status, text="x", headers={"X-RateLimit-Remaining": remaining} if remaining else {})
    client = MagicMock()
    client.get = MagicMock(side_effect=lambda *a, **k: _awaitable(resp))
    from fastapi.security import HTTPAuthorizationCredentials
    with patch.dict(auth, {"_http_client": client, "GITHUB_ENABLED": True, "ALLOWED_GITHUB_USERS": set()}):
        with pytest.raises(Exception) as e:
            asyncio.run(auth["get_current_user"](HTTPAuthorizationCredentials(scheme="Bearer", credentials=f"t-{gh_status}")))
    assert getattr(e.value, "status_code", None) == expected


def test_tenant_manifests_are_refreshed_for_existing_projects(monkeypatch):
    """tenant.yaml was only rendered while Provisioning, so template changes never reached old apps."""
    monkeypatch.chdir(ROOT / "controller")  # the controller loads templates/ relative to its cwd
    g = controller.refresh_tenant_manifests.__globals__
    committed = []
    projects = [{"id": "p1", "namespace": "old-app", "status": "Ready"},
                {"id": "p2", "namespace": "new-app", "status": "Provisioning"}]
    with patch.dict(g, {"_orphan_gc_counter": g["ORPHAN_GC_EVERY"],
                        "commit_manifests_to_git": lambda ns, f, c, **k: committed.append((ns, f, c))}):
        controller.refresh_tenant_manifests(projects)
    assert [(ns, f) for ns, f, _ in committed] == [("old-app", "tenant.yaml")]
    assert "PodMonitor" not in committed[0][2]
    with patch.dict(g, {"_orphan_gc_counter": 1,
                        "commit_manifests_to_git": lambda *a, **k: committed.append(a)}):
        controller.refresh_tenant_manifests(projects)
    assert len(committed) == 1  # off-cadence sweeps do nothing


# ── December 2026 hardening ──────────────────────────────────────────────────

@pytest.mark.parametrize("name,ok", [
    ("main", True), ("feature/login", True), ("release-1.2", True), ("a_b.c", True),
    ("-x", False), ("/x", False), ("x/", False), ("a..b", False), ("a//b", False),
    ("a/.b", False), ("x.lock", False), ("a b", False), ("", False), (None, False),
])
def test_branch_names_are_validated_in_the_api(name, ok):
    from validation import valid_branch
    assert valid_branch(name) is ok


def test_api_cannot_patch_deployments_cluster_wide():
    docs = [d for d in yaml.safe_load_all((ROOT / "infra/api/rbac.yaml").read_text()) if d]
    bound = {d["roleRef"]["name"] for d in docs if d["kind"] == "ClusterRoleBinding"}
    for role in (d for d in docs if d["kind"] == "ClusterRole" and d["metadata"]["name"] in bound):
        for rule in role["rules"]:
            assert not ("deployments" in rule["resources"] and "patch" in rule["verbs"]), role["metadata"]["name"]
    tenant = (ROOT / "controller/templates/tenant.yaml.j2").read_text()
    assert "name: shipzen-api-tenant" in tenant  # tenant namespaces bind it instead


def test_worker_consumer_name_is_the_pod_name():
    dep = yaml.safe_load((ROOT / "infra/worker/deployment.yaml").read_text())
    env = {e["name"]: e for e in dep["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["HOSTNAME"]["valueFrom"]["fieldRef"]["fieldPath"] == "metadata.name"


def test_failed_project_recovers(monkeypatch):
    cur = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    g = controller._reconcile_project.__globals__
    monkeypatch.setitem(g, "get_db_connection", lambda: conn)
    monkeypatch.setitem(g, "close_db_connection", lambda c: None)
    monkeypatch.setitem(g, "check_namespace_exists", lambda ns: True)
    controller._reconcile_project({"id": "p1", "name": "demo", "namespace": "demo-ns", "status": "Failed"},
                                  {}, {}, {}, {})
    sql, params = cur.execute.call_args.args
    assert "UPDATE projects SET status" in sql and params[0] == "Ready"


def test_release_without_image_is_not_rendered():
    assert controller.pinned_image({"image_uri": None}) is None
