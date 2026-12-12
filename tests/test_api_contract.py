"""Contract tests for the ShipZen API: what each endpoint does, seen over HTTP.

They pin down current behaviour (status codes, who may do what, what lands in
the database) so the API can be reorganised internally and checked against
them. They deliberately don't depend on where code lives: dependencies are
stubbed by name in whichever API module holds them (see `_stub`), and
authentication is replaced with FastAPI's dependency override.

Needs Docker (a throwaway Postgres container), like test_core.py.
"""
import hashlib
import hmac
import json
import os
import types
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import psycopg2
import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient

from _component import ROOT, all_routes, load
from _docker import is_docker_running

api = load("api")
app = api.app


# ── Route table: every endpoint still exists (no Docker needed) ──────────────

EXPECTED_ROUTES = {
    ("GET", "/metrics"), ("GET", "/healthz"),
    ("POST", "/projects"), ("GET", "/projects"), ("GET", "/projects/{project_id}"),
    ("DELETE", "/projects/{project_id}"), ("POST", "/projects/analyze"),
    ("PUT", "/projects/{project_id}/subdomain"),
    ("GET", "/projects/{project_id}/members"), ("POST", "/projects/{project_id}/members"),
    ("DELETE", "/projects/{project_id}/members/{target_user_id}"),
    ("PUT", "/projects/{project_id}/members/{target_user_id}"),
    ("PUT", "/projects/{project_id}/branch"),
    ("PUT", "/projects/{project_id}/owner"),
    ("POST", "/projects/{project_id}/deployments"), ("GET", "/projects/{project_id}/deployments"),
    ("GET", "/projects/{project_id}/deployments/{deployment_id}"),
    ("POST", "/projects/{project_id}/deployments/{deployment_id}/cancel"),
    ("POST", "/projects/{project_id}/deployments/{deployment_id}/restart"),
    ("POST", "/projects/{project_id}/deployments/{deployment_id}/redeploy"),
    ("POST", "/projects/{project_id}/env/apply"),
    ("GET", "/projects/{project_id}/deployments/{deployment_id}/runtime-logs"),
    ("GET", "/projects/{project_id}/metrics"),
    ("PUT", "/projects/{project_id}/scaling"),
    ("PUT", "/users/me/notifications"),
    ("GET", "/projects/{project_id}/subdomain/status"),
    ("POST", "/projects/{project_id}/rollback"), ("GET", "/projects/{project_id}/rollback"),
    ("WS", "/ws/projects/{project_id}/deployments/{deployment_id}/status"),
    ("WS", "/ws/projects/{project_id}/deployments/{deployment_id}/logs"),
    ("GET", "/projects/{project_id}/deployments/{deployment_id}/logs/stream"),
    ("GET", "/projects/{project_id}/deployments/{deployment_id}/builds"),
    ("GET", "/projects/{project_id}/deployments/{deployment_id}/builds/{build_id}/logs"),
    ("GET", "/projects/{project_id}/audit"), ("GET", "/audit"),
    ("GET", "/projects/{project_id}/env"), ("PUT", "/projects/{project_id}/env"),
    ("POST", "/projects/{project_id}/env/import"),
    ("DELETE", "/projects/{project_id}/env/{key}"),
    ("GET", "/projects/{project_id}/secrets"), ("POST", "/projects/{project_id}/secrets"),
    ("DELETE", "/projects/{project_id}/secrets/{key}"),
    ("GET", "/github/branches"),
    ("POST", "/webhooks/github/{project_id}"), ("POST", "/webhooks/github-app"),
    ("GET", "/users/me"), ("POST", "/ws-tickets"),
    ("GET", "/admin/users"), ("PUT", "/admin/users/{user_id}/role"),
    ("GET", "/admin/audit-logs"), ("GET", "/admin/deployments"),
    ("POST", "/admin/system/restart"), ("GET", "/admin/metrics"), ("GET", "/admin/summary"),
    ("GET", "/platform/status"), ("PUT", "/admin/platform/announcement"),
    ("PUT", "/admin/platform/deploy-freeze"), ("PUT", "/admin/users/{user_id}/suspension"),
    ("GET", "/admin/cost"),
    ("GET", "/admin/invitations"), ("POST", "/admin/invitations"),
    ("DELETE", "/admin/invitations/{invitation_id}"),
}


def _routes():
    found = set()
    for r in all_routes(app):
        if isinstance(r, APIWebSocketRoute):
            found.add(("WS", r.path))
        elif isinstance(r, APIRoute):
            found |= {(m, r.path) for m in r.methods if m != "HEAD"}
    return found


def test_route_table_is_unchanged():
    assert _routes() == EXPECTED_ROUTES


# ── Fixtures ─────────────────────────────────────────────────────────────────

def _api_module_dicts():
    """Globals of every API-code module reachable from the routes.

    Lets tests stub a dependency by name without knowing which module defines
    it, so they keep working when code moves between modules.
    """
    seen, out, todo = set(), [], []
    for r in all_routes(app):
        fn = getattr(r, "endpoint", None)
        if fn is not None:
            todo.append(fn)
    for dep in app.dependency_overrides:  # nothing yet, kept for completeness
        todo.append(dep)
    api_dir = str(ROOT / "api")
    while todo:
        obj = todo.pop()
        fn = getattr(obj, "__wrapped__", obj)
        g = getattr(fn, "__globals__", None)
        code = getattr(fn, "__code__", None)
        if g is None or code is None or not code.co_filename.startswith(api_dir):
            continue
        if id(g) not in seen:
            seen.add(id(g))
            out.append(g)
            for v in list(g.values()):
                if isinstance(v, types.FunctionType):
                    todo.append(v)
                elif isinstance(v, type):
                    todo.extend(m for m in vars(v).values() if isinstance(m, types.FunctionType))
    return out


def _find(name):
    for g in _api_module_dicts():
        if name in g:
            return g[name]
    raise LookupError(name)


class _Stubs:
    def __init__(self):
        self._saved = []

    def set(self, name, value):
        hit = False
        for g in _api_module_dicts():
            if name in g:
                self._saved.append((g, name, g[name]))
                g[name] = value
                hit = True
        assert hit, f"no API module defines {name}"

    def restore(self):
        for g, name, value in reversed(self._saved):
            g[name] = value


class FakeSecretManager:
    """Just enough of SecretManagerServiceClient for the env/secrets endpoints."""

    def __init__(self):
        self.data = {}

    @staticmethod
    def _sid(name):
        return name.split("/secrets/")[1].split("/")[0]

    def create_secret(self, request):
        sid = request["secret_id"]
        if sid in self.data:
            raise Exception("409 AlreadyExists")
        self.data[sid] = None

    def access_secret_version(self, request):
        value = self.data.get(self._sid(request["name"]))
        if value is None:
            raise Exception("404 NotFound")
        return SimpleNamespace(payload=SimpleNamespace(data=value))

    def add_secret_version(self, request):
        self.data[self._sid(request["parent"])] = request["payload"]["data"]

    def delete_secret(self, request):
        self.data.pop(self._sid(request["name"]), None)

    def keys(self, project_id):
        raw = self.data.get(f"shipzen-project-{project_id}")
        return set(json.loads(raw)) if raw else set()


def _sql(query, params=()):
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


REPO_IDS = {"o/r": 1, "o/other": 2}
USERS = {"owner": "user", "editor": "user", "viewer": "user", "stranger": "user", "admin": "admin"}


@pytest.fixture
def env(postgres_container):
    if not is_docker_running():
        pytest.skip("Docker daemon is not running")
    _sql("ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_append_only;")
    _sql("TRUNCATE TABLE audit_logs, outbox_events, builds, deployments, project_members, "
         "projects, users, platform_settings RESTART IDENTITY CASCADE;")
    _sql("ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_append_only;")
    for uid, role in USERS.items():
        _sql("INSERT INTO users (id, email, role) VALUES (%s, %s, %s)", (uid, f"{uid}@example.com", role))

    stubs = _Stubs()
    stubs.set("DATABASE_URL", os.environ["DATABASE_URL"])
    stubs.set("db_pool", None)
    sm = FakeSecretManager()
    stubs.set("_sm_client", sm)
    stubs.set("GCP_PROJECT", "test-project")
    stubs.set("_redis_client", MagicMock())
    # GitHub repository access: by default every repository is readable;
    # "id" comes from REPO_IDS so tests can name different repositories.
    access = {"deny": set()}

    def fake_check_repo_access(user, repo_url):
        if not repo_url.startswith("https://github.com/"):
            return None
        if repo_url in access["deny"]:
            raise HTTPException(status_code=403, detail="You don't have access")
        full = repo_url.split("github.com/", 1)[1].removesuffix(".git")
        return {"id": REPO_IDS.get(full, 1), "full_name": full, "private": True}
    stubs.set("check_repo_access", fake_check_repo_access)
    app.state.limiter.enabled = False

    user_cls = _find("User")
    who = {"id": "owner"}
    get_current_user = _find("get_current_user")
    app.dependency_overrides[get_current_user] = lambda: user_cls(user_id=who["id"], role=USERS[who["id"]])

    state = SimpleNamespace(client=TestClient(app), sm=sm, stubs=stubs, access=access,
                            as_user=lambda uid: who.update(id=uid))
    try:
        yield state
    finally:
        app.dependency_overrides.clear()
        app.state.limiter.enabled = True
        stubs.restore()


def _make_project(env, name="Demo", namespace=None):
    env.as_user("owner")
    ns = namespace or f"demo-{uuid.uuid4().hex[:8]}"
    r = env.client.post("/projects", json={"name": name, "namespace": ns,
                                           "repo_url": "https://github.com/o/r", "branch": "main"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    _sql("UPDATE projects SET status = 'Ready' WHERE id = %s", (pid,))
    _sql("INSERT INTO project_members (project_id, user_id, role) VALUES (%s, 'editor', 'editor'), (%s, 'viewer', 'viewer')",
         (pid, pid))
    return pid


# ── Projects ─────────────────────────────────────────────────────────────────

def test_create_project_makes_caller_owner_and_hides_webhook_secret(env):
    env.as_user("owner")
    r = env.client.post("/projects", json={"name": "My App", "namespace": "my-app"})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "Provisioning" and "webhook_secret" not in body
    assert _sql("SELECT role FROM project_members WHERE project_id = %s AND user_id = 'owner'", (body["id"],)) == [("owner",)]
    assert f"shipzen-project-{body['id']}" in env.sm.data  # an (empty) env-var secret exists
    assert _sql("SELECT action FROM audit_logs WHERE resource_id = %s", (body["id"],)) == [("CREATE",)]


@pytest.mark.parametrize("payload", [
    {"name": "ok", "namespace": "Bad_NS"},
    {"name": "ok", "namespace": "kube-system"},
    {"name": "ok", "namespace": "shipzen-anything"},
    {"name": 'evil"\n---', "namespace": "fine-ns"},
])
def test_create_project_rejects_invalid_input(env, payload):
    assert env.client.post("/projects", json=payload).status_code == 422


def test_create_project_duplicate_namespace_conflicts(env):
    _make_project(env, namespace="taken-ns")
    r = env.client.post("/projects", json={"name": "Other", "namespace": "taken-ns"})
    assert r.status_code == 409


def test_project_visibility(env):
    pid = _make_project(env)
    for uid in ("owner", "editor", "viewer", "admin"):
        env.as_user(uid)
        assert env.client.get(f"/projects/{pid}").status_code == 200, uid
        assert pid in [p["id"] for p in env.client.get("/projects").json()], uid
    env.as_user("stranger")
    assert env.client.get(f"/projects/{pid}").status_code == 403
    assert env.client.get("/projects").json() == []


def test_only_owner_or_admin_can_delete_project(env):
    pid = _make_project(env)
    for uid in ("editor", "viewer"):
        env.as_user(uid)
        assert env.client.delete(f"/projects/{pid}").status_code == 403, uid
    env.as_user("owner")
    assert env.client.delete(f"/projects/{pid}").status_code == 202
    assert _sql("SELECT status FROM projects WHERE id = %s", (pid,)) == [("Terminating",)]
    assert f"shipzen-project-{pid}" not in env.sm.data
    env.as_user("owner")
    assert env.client.get(f"/projects/{pid}").status_code == 403  # soft-deleted projects disappear


# ── Members ──────────────────────────────────────────────────────────────────

def test_members_are_managed_by_owner_only(env):
    pid = _make_project(env)
    env.as_user("editor")
    assert env.client.get(f"/projects/{pid}/members").status_code == 403
    assert env.client.post(f"/projects/{pid}/members", json={"email": "stranger@example.com", "role": "viewer"}).status_code == 403

    env.as_user("owner")
    roles = {m["user_id"]: m["role"] for m in env.client.get(f"/projects/{pid}/members").json()}
    assert roles == {"owner": "owner", "editor": "editor", "viewer": "viewer"}
    r = env.client.post(f"/projects/{pid}/members", json={"email": "stranger@example.com", "role": "viewer"})
    assert r.status_code == 201 and r.json()["role"] == "viewer"
    assert env.client.post(f"/projects/{pid}/members", json={"email": "stranger@example.com", "role": "viewer"}).status_code == 409
    assert env.client.post(f"/projects/{pid}/members", json={"email": "nobody@example.com", "role": "viewer"}).status_code == 404
    assert env.client.post(f"/projects/{pid}/members", json={"email": "x@example.com", "role": "owner"}).status_code == 422


def test_adding_a_member_ignores_capitals_in_the_email(env):
    pid = _make_project(env)
    env.as_user("owner")
    r = env.client.post(f"/projects/{pid}/members", json={"email": "  Stranger@Example.COM ", "role": "viewer"})
    assert r.status_code == 201 and r.json()["user_id"] == "stranger"


def test_owners_change_a_members_role_in_place(env):
    pid = _make_project(env)
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/members/viewer", json={"role": "editor"}).status_code == 403

    env.as_user("owner")
    assert env.client.put(f"/projects/{pid}/members/viewer", json={"role": "owner"}).status_code == 422
    assert env.client.put(f"/projects/{pid}/members/owner", json={"role": "viewer"}).status_code == 403
    assert env.client.put(f"/projects/{pid}/members/stranger", json={"role": "viewer"}).status_code == 404

    r = env.client.put(f"/projects/{pid}/members/viewer", json={"role": "editor"})
    assert r.status_code == 200 and r.json() == {"user_id": "viewer", "email": "viewer@example.com", "role": "editor"}
    assert _sql("SELECT role FROM project_members WHERE project_id = %s AND user_id = 'viewer'", (pid,)) == [("editor",)]
    assert env.client.put(f"/projects/{pid}/members/viewer", json={"role": "editor"}).status_code == 200  # no change
    entries = _sql("SELECT details FROM audit_logs WHERE project_id = %s AND action = 'UPDATE_MEMBER_ROLE'", (pid,))
    assert [e[0] for e in entries] == [{"email": "viewer@example.com", "from": "viewer", "role": "editor"}]


def test_owners_hand_a_project_to_another_member(env):
    pid = _make_project(env)
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/owner", json={"user_id": "editor"}).status_code == 403

    env.as_user("owner")
    assert env.client.put(f"/projects/{pid}/owner", json={"user_id": "owner"}).status_code == 409
    assert env.client.put(f"/projects/{pid}/owner", json={"user_id": "stranger"}).status_code == 404  # not a member
    _sql("UPDATE users SET suspended_at = NOW() WHERE id = 'viewer'")
    assert env.client.put(f"/projects/{pid}/owner", json={"user_id": "viewer"}).status_code == 409
    _sql("UPDATE users SET suspended_at = NULL WHERE id = 'viewer'")

    r = env.client.put(f"/projects/{pid}/owner", json={"user_id": "viewer"})
    assert r.status_code == 200 and r.json() == {"owner_id": "viewer", "email": "viewer@example.com"}
    assert dict(_sql("SELECT user_id, role FROM project_members WHERE project_id = %s", (pid,))) == {
        "owner": "editor", "editor": "editor", "viewer": "owner"}
    assert _sql("SELECT owner_id FROM projects WHERE id = %s", (pid,)) == [("viewer",)]
    assert _sql("SELECT details FROM audit_logs WHERE project_id = %s AND action = 'TRANSFER_OWNERSHIP'",
                (pid,)) == [({"email": "viewer@example.com", "from_user_id": "owner"},)]

    # The previous owner is now an editor: no more member management.
    assert env.client.get(f"/projects/{pid}/members").status_code == 403
    env.as_user("viewer")
    assert env.client.get(f"/projects/{pid}/members").status_code == 200


def test_member_removal_rules(env):
    pid = _make_project(env)
    env.as_user("owner")
    assert env.client.delete(f"/projects/{pid}/members/owner").status_code == 403  # yourself
    env.as_user("admin")
    assert env.client.delete(f"/projects/{pid}/members/owner").status_code == 403  # the owner
    env.as_user("owner")
    assert env.client.delete(f"/projects/{pid}/members/viewer").status_code == 200
    assert env.client.delete(f"/projects/{pid}/members/viewer").status_code == 404


# ── Deployments ──────────────────────────────────────────────────────────────

def test_deploy_requires_write_access_and_queues_through_outbox(env):
    pid = _make_project(env)
    body = {"repo_url": "https://github.com/o/r", "branch": "main", "port": 3000}
    env.as_user("viewer")
    assert env.client.post(f"/projects/{pid}/deployments", json=body).status_code == 403
    env.as_user("stranger")
    assert env.client.post(f"/projects/{pid}/deployments", json=body).status_code == 403

    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/deployments", json=body)
    assert r.status_code == 202
    dep = r.json()
    assert dep["state"] == "Queued" and dep["port"] == 3000 and dep["replicas"] == 1
    assert dep["image_uri"].endswith(f"shipzen-builds/{pid}:{dep['deployment_id']}")
    (payload,) = _sql("SELECT payload FROM outbox_events")[0]
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    assert payload["deployment_id"] == dep["deployment_id"] and payload["branch"] == "main"

    # One in-flight deployment per project.
    assert env.client.post(f"/projects/{pid}/deployments", json=body).status_code == 409


@pytest.mark.parametrize("body", [
    {"repo_url": "file:///etc/passwd"},
    {"repo_url": "https://github.com/o/r\nx"},
    {"repo_url": "https://github.com/o/r", "port": 0},
])
def test_deploy_rejects_invalid_input(env, body):
    pid = _make_project(env)
    env.as_user("owner")
    assert env.client.post(f"/projects/{pid}/deployments", json=body).status_code == 422


def test_deployment_listing_and_lookup(env):
    pid = _make_project(env)
    env.as_user("owner")
    dep = env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/r"}).json()
    env.as_user("viewer")
    listed = env.client.get(f"/projects/{pid}/deployments").json()
    assert [d["deployment_id"] for d in listed] == [dep["deployment_id"]]
    assert env.client.get(f"/projects/{pid}/deployments/{dep['deployment_id']}").status_code == 200
    assert env.client.get(f"/projects/{pid}/deployments/nope").status_code == 404
    assert env.client.get(f"/projects/{pid}/deployments?cursor=garbage").status_code == 400


def test_cancel(env):
    pid = _make_project(env)
    env.as_user("owner")
    dep = env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/r"}).json()
    did = dep["deployment_id"]
    env.as_user("viewer")
    assert env.client.post(f"/projects/{pid}/deployments/{did}/cancel").status_code == 403
    env.as_user("editor")
    redis = MagicMock()
    env.stubs.set("_redis_client", redis)
    assert env.client.post(f"/projects/{pid}/deployments/{did}/cancel").status_code == 202
    assert _sql("SELECT state, last_error FROM deployments WHERE deployment_id = %s", (did,)) == [("Failed", "Cancelled by user")]
    # An open deployment page hears about it at once.
    redis.publish.assert_any_call(f"shipzen:status:{did}",
                                  json.dumps({"state": "Failed", "last_error": "Cancelled by user"}))
    assert env.client.post(f"/projects/{pid}/deployments/{did}/cancel").status_code == 400


def test_rollback(env):
    pid = _make_project(env)
    env.as_user("owner")
    assert env.client.get(f"/projects/{pid}/rollback").status_code == 404
    assert env.client.post(f"/projects/{pid}/rollback").status_code == 409  # nothing to roll back to
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, created_at)
            VALUES ('old', %s, 'https://github.com/o/r', 'img:old', 0, 8080, 'Running', NOW() - INTERVAL '1 hour'),
                   ('live', %s, 'https://github.com/o/r', 'img:live', 1, 8080, 'Running', NOW())""", (pid, pid))
    env.as_user("viewer")
    target = env.client.get(f"/projects/{pid}/rollback").json()  # viewers may see it, not use it
    assert target["deployment_id"] == "old" and target["instant"] is False
    assert env.client.post(f"/projects/{pid}/rollback").status_code == 403
    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/rollback")
    assert r.status_code == 202
    new = r.json()["deployment_id"]
    assert _sql("SELECT image_uri, replicas, state FROM deployments WHERE deployment_id = %s", (new,)) == [("img:old", 1, "Queued")]


def test_restart_patches_the_kubernetes_deployment(env):
    pid = _make_project(env)
    apps = MagicMock()
    env.stubs.set("apps_v1", apps)
    _sql("INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state) "
         "VALUES ('dep1', %s, 'https://github.com/o/r', 'img', 1, 8080, 'Running')", (pid,))
    env.as_user("viewer")
    assert env.client.post(f"/projects/{pid}/deployments/dep1/restart").status_code == 403
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/deployments/dep1/restart").status_code == 200
    kwargs = apps.patch_namespaced_deployment.call_args.kwargs
    assert kwargs["name"] == "dep1"
    assert "kubectl.kubernetes.io/restartedAt" in kwargs["body"]["spec"]["template"]["metadata"]["annotations"]


# ── Env vars and secrets ─────────────────────────────────────────────────────

def test_env_vars(env):
    pid = _make_project(env)
    env.as_user("viewer")
    assert env.client.put(f"/projects/{pid}/env", json={"key": "API_KEY", "value": "x"}).status_code == 403
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/env", json={"key": "API_KEY", "value": "s3cret"}).status_code == 200
    assert env.client.put(f"/projects/{pid}/env", json={"key": "bad-key", "value": "x"}).status_code == 422
    env.as_user("viewer")
    r = env.client.get(f"/projects/{pid}/env")
    assert r.status_code == 200 and r.json() == {"keys": ["API_KEY"]}
    assert "s3cret" not in r.text
    env.as_user("editor")
    assert env.client.delete(f"/projects/{pid}/env/API_KEY").status_code == 200
    assert env.sm.keys(pid) == set()


def test_a_pasted_env_file_is_imported_in_one_change(env):
    pid = _make_project(env)
    url = f"/projects/{pid}/env/import"
    env.as_user("viewer")
    assert env.client.post(url, json={"vars": {"A": "1"}}).status_code == 403
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/env", json={"key": "KEEP", "value": "k"}).status_code == 200
    assert env.client.put(f"/projects/{pid}/env", json={"key": "DB_URL", "value": "old"}).status_code == 200
    r = env.client.post(url, json={"vars": {"DB_URL": "postgres://x", "API_KEY": "s3cret"}})
    assert r.status_code == 200 and r.json() == {"added": ["API_KEY"], "updated": ["DB_URL"]}
    assert json.loads(env.sm.data[f"shipzen-project-{pid}"]) == {
        "KEEP": "k", "DB_URL": "postgres://x", "API_KEY": "s3cret"}
    # Bad names are refused as a whole, naming them; nothing is saved.
    r = env.client.post(url, json={"vars": {"GOOD": "1", "bad-name": "2", "1X": "3"}})
    assert r.status_code == 422 and "1X, bad-name" in r.text
    assert env.client.post(url, json={"vars": {}}).status_code == 422
    assert env.sm.keys(pid) == {"KEEP", "DB_URL", "API_KEY"}
    # The audit entry names the keys, never the values.
    details = _sql("SELECT details FROM audit_logs WHERE action = 'IMPORT_ENV'")
    assert details == [({"added": ["API_KEY"], "updated": ["DB_URL"]},)]


def test_variables_past_the_secret_size_limit_are_refused_clearly(env):
    pid = _make_project(env)
    env.as_user("editor")
    big = "x" * (30 * 1024)
    assert env.client.put(f"/projects/{pid}/env", json={"key": "A", "value": big}).status_code == 200
    assert env.client.put(f"/projects/{pid}/env", json={"key": "B", "value": big}).status_code == 200
    r = env.client.put(f"/projects/{pid}/env", json={"key": "C", "value": big})
    assert r.status_code == 413 and "64 KB" in r.json()["detail"]
    assert env.client.post(f"/projects/{pid}/secrets", json={"key": "C", "value": big}).status_code == 413
    assert env.client.post(f"/projects/{pid}/env/import", json={"vars": {"C": big}}).status_code == 413
    assert env.sm.keys(pid) == {"A", "B"}


def test_secrets_share_the_env_store_and_are_masked(env):
    pid = _make_project(env)
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/secrets", json={"key": "DB_PASS", "value": "hunter2"}).status_code == 200
    env.as_user("viewer")
    r = env.client.get(f"/projects/{pid}/secrets")
    assert r.json() == {"secrets": [{"key": "DB_PASS", "value": "********"}]}
    assert env.client.get(f"/projects/{pid}/env").json() == {"keys": ["DB_PASS"]}
    assert env.client.delete(f"/projects/{pid}/secrets/DB_PASS").status_code == 403
    env.as_user("editor")
    assert env.client.delete(f"/projects/{pid}/secrets/DB_PASS").status_code == 200
    assert env.sm.keys(pid) == set()


# ── Audit, users, admin ──────────────────────────────────────────────────────

def test_audit_log_visibility(env):
    pid = _make_project(env)
    env.as_user("viewer")
    actions = [a["action"] for a in env.client.get(f"/projects/{pid}/audit").json()]
    assert "CREATE" in actions
    env.as_user("stranger")
    assert env.client.get(f"/projects/{pid}/audit").status_code == 403
    assert env.client.get("/audit").json() == []


def test_users_me(env):
    env.as_user("admin")
    assert env.client.get("/users/me").json() == {
        "user_id": "admin", "email": "admin@example.com", "role": "admin", "is_admin": True,
        "email_notifications": True}


@pytest.mark.parametrize("method,path", [
    ("get", "/admin/users"), ("get", "/admin/audit-logs"), ("get", "/admin/deployments"),
])
def test_admin_endpoints(env, method, path):
    env.as_user("owner")
    assert getattr(env.client, method)(path).status_code == 403
    env.as_user("admin")
    assert getattr(env.client, method)(path).status_code == 200


def test_admin_role_changes(env):
    env.as_user("owner")
    assert env.client.put("/admin/users/viewer/role", json={"role": "admin"}).status_code == 403
    env.as_user("admin")
    assert env.client.put("/admin/users/viewer/role", json={"role": "superuser"}).status_code == 400
    assert env.client.put("/admin/users/ghost/role", json={"role": "admin"}).status_code == 404
    assert env.client.put("/admin/users/viewer/role", json={"role": "admin"}).status_code == 200
    assert _sql("SELECT role FROM users WHERE id = 'viewer'") == [("admin",)]


# ── Platform operations ──────────────────────────────────────────────────────

def test_announcement_is_set_by_admins_and_seen_by_everyone(env):
    env.as_user("owner")
    assert env.client.get("/platform/status").json() == {
        "announcement": None, "deploys_paused": False, "pause_reason": None}
    assert env.client.put("/admin/platform/announcement", json={"message": "hi"}).status_code == 403

    env.as_user("admin")
    r = env.client.put("/admin/platform/announcement", json={"message": " Upgrade at 6pm ", "level": "warning"})
    assert r.status_code == 200
    assert env.client.put("/admin/platform/announcement", json={"message": "x", "level": "loud"}).status_code == 422
    env.as_user("viewer")
    a = env.client.get("/platform/status").json()["announcement"]
    assert (a["message"], a["level"]) == ("Upgrade at 6pm", "warning")

    env.as_user("admin")
    assert env.client.put("/admin/platform/announcement", json={"message": ""}).status_code == 200
    assert env.client.get("/platform/status").json()["announcement"] is None
    assert [r[0] for r in _sql("SELECT action FROM audit_logs ORDER BY id")] == [
        "SET_ANNOUNCEMENT", "CLEAR_ANNOUNCEMENT"]


def test_deploy_freeze_blocks_new_deploys(env):
    pid = _make_project(env)
    body = {"repo_url": "https://github.com/o/r", "branch": "main", "port": 3000}
    env.as_user("editor")
    assert env.client.put("/admin/platform/deploy-freeze", json={"paused": True}).status_code == 403

    env.as_user("admin")
    r = env.client.put("/admin/platform/deploy-freeze", json={"paused": True, "reason": "DB upgrade"})
    assert r.json() == {"deploys_paused": True, "pause_reason": "DB upgrade"}
    env.as_user("editor")
    assert env.client.get("/platform/status").json()["pause_reason"] == "DB upgrade"
    r = env.client.post(f"/projects/{pid}/deployments", json=body)
    assert r.status_code == 423 and "DB upgrade" in r.json()["detail"]
    assert _sql("SELECT count(*) FROM deployments") == [(0,)]

    env.as_user("admin")
    env.client.put("/admin/platform/deploy-freeze", json={"paused": False})
    env.as_user("editor")
    assert env.client.get("/platform/status").json()["deploys_paused"] is False
    assert env.client.post(f"/projects/{pid}/deployments", json=body).status_code == 202


def test_suspension(env):
    pid = _make_project(env)
    body = {"repo_url": "https://github.com/o/r", "branch": "main", "port": 3000}
    env.as_user("owner")
    assert env.client.put("/admin/users/viewer/suspension", json={"suspended": True}).status_code == 403

    env.as_user("admin")
    assert env.client.put("/admin/users/admin/suspension", json={"suspended": True}).status_code == 400
    assert env.client.put("/admin/users/ghost/suspension", json={"suspended": True}).status_code == 404
    _sql("UPDATE users SET role = 'admin' WHERE id = 'stranger'")
    assert env.client.put("/admin/users/stranger/suspension", json={"suspended": True}).status_code == 409

    r = env.client.put("/admin/users/owner/suspension", json={"suspended": True, "reason": "abuse"})
    assert r.json() == {"user_id": "owner", "suspended": True, "reason": "abuse"}
    users = {u["id"]: u for u in env.client.get("/admin/users").json()}
    assert users["owner"]["suspended_reason"] == "abuse" and users["owner"]["suspended_at"]
    assert users["editor"]["suspended_at"] is None

    # The owner's projects can't deploy, even when an editor asks.
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/deployments", json=body).status_code == 403

    env.as_user("admin")
    env.client.put("/admin/users/owner/suspension", json={"suspended": False})
    assert _sql("SELECT suspended_at, suspended_reason FROM users WHERE id = 'owner'") == [(None, None)]
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/deployments", json=body).status_code == 202
    assert [r[0] for r in _sql("SELECT action FROM audit_logs WHERE resource_type = 'user' ORDER BY id")] == [
        "SUSPEND_USER", "UNSUSPEND_USER"]


def test_suspended_users_are_refused_at_sign_in():
    user_cls, refuse = _find("User"), _find("_refuse_suspended")
    assert refuse(user_cls(user_id="a")).user_id == "a"
    with pytest.raises(HTTPException) as e:
        refuse(user_cls(user_id="a", suspended=True))
    assert e.value.status_code == 403


def _node(name, machine, created, pool="tenant", spot=False):
    labels = {"node.kubernetes.io/instance-type": machine, "cloud.google.com/gke-nodepool": pool}
    if spot:
        labels["cloud.google.com/gke-spot"] = "true"
    return SimpleNamespace(metadata=SimpleNamespace(name=name, labels=labels, creation_timestamp=created))


def test_session_cost(env):
    import datetime
    now = datetime.datetime(2026, 11, 4, 12, tzinfo=datetime.timezone.utc)
    h = datetime.timedelta(hours=1)
    nodes = [_node("p", "e2-standard-4", now - 3 * h, pool="platform"),
             _node("t", "e2-standard-2", now - h, spot=True),
             _node("x", "n9-mystery", now - h)]
    c = _find("session_cost")(nodes, now)
    assert c["uptime_hours"] == 3 and c["session_started"] == (now - 3 * h).isoformat()
    assert c["hourly_usd"] == round(0.1340 + 0.0670, 4)
    assert c["session_usd"] == round(0.1340 * 3 + 0.0670, 2)
    assert c["unpriced_nodes"] == ["x"] and c["teardown"]["hours_to_hard_cap"] == 9
    assert [n["name"] for n in c["nodes"]] == ["p", "t", "x"] and c["nodes"][1]["spot"] is True

    env.stubs.set("_list_nodes", lambda: nodes)
    env.as_user("owner")
    assert env.client.get("/admin/cost").status_code == 403
    env.as_user("admin")
    assert env.client.get("/admin/cost").json()["nodes"][0]["machine_type"] == "e2-standard-4"


# ── Webhooks ─────────────────────────────────────────────────────────────────

def _signed(secret, body):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_project_webhook_signature_and_branch(env):
    pid = _make_project(env)
    (secret,) = _sql("SELECT webhook_secret FROM projects WHERE id = %s", (pid,))[0]
    url = f"/webhooks/github/{pid}"
    push = {"X-GitHub-Event": "push"}

    assert env.client.post(url, content=b"{}", headers=push).status_code == 400  # no signature
    assert env.client.post(url, content=b"{}", headers={**push, "x-hub-signature-256": "sha256=bad"}).status_code == 401

    other = json.dumps({"ref": "refs/heads/dev", "repository": {"id": 1, "clone_url": "https://github.com/o/r.git"}}).encode()
    r = env.client.post(url, content=other, headers={**push, "x-hub-signature-256": _signed(secret, other)})
    assert r.status_code == 200 and "Ignored" in r.json()["message"]

    main = json.dumps({"ref": "refs/heads/main", "repository": {"id": 1, "clone_url": "https://github.com/o/r.git"}}).encode()
    r = env.client.post(url, content=main, headers={**push, "x-hub-signature-256": _signed(secret, main)})
    assert r.status_code == 200 and r.json()["deployment_id"]
    assert _sql("SELECT state FROM deployments WHERE project_id = %s", (pid,)) == [("Queued",)]

    ping = {"X-GitHub-Event": "ping", "x-hub-signature-256": "sha256=whatever"}
    assert env.client.post(url, content=b"{}", headers=ping).json() == {"message": "event ignored"}


def test_deleting_the_tracked_branch_deploys_nothing(env, monkeypatch):
    pid = _make_project(env)
    (secret,) = _sql("SELECT webhook_secret FROM projects WHERE id = %s", (pid,))[0]
    monkeypatch.setenv("GITHUB_APP_WEBHOOK_SECRET", "app-secret")
    body = json.dumps({"ref": "refs/heads/main", "deleted": True, "after": "0" * 40, "head_commit": None,
                       "repository": {"id": 1, "clone_url": "https://github.com/o/r.git",
                                      "html_url": "https://github.com/o/r"}}).encode()
    r = env.client.post(f"/webhooks/github/{pid}", content=body, headers={
        "X-GitHub-Event": "push", "x-hub-signature-256": _signed(secret, body)})
    assert r.status_code == 200 and "deleted" in r.json()["message"]
    r = env.client.post("/webhooks/github-app", content=body, headers={
        "X-GitHub-Event": "push", "x-hub-signature-256": _signed("app-secret", body)})
    assert r.status_code == 200 and "deleted" in r.json()["message"]
    assert _sql("SELECT count(*) FROM deployments WHERE project_id = %s", (pid,)) == [(0,)]
    assert _sql("SELECT count(*) FROM pending_pushes WHERE project_id = %s", (pid,)) == [(0,)]


@pytest.mark.parametrize("message", ["Fix typo in README [skip deploy]", "docs: tidy\n\n[Deploy Skip]"])
def test_a_commit_can_ask_not_to_be_deployed(env, monkeypatch, message):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state)
            VALUES ('d1', %s, 'https://github.com/o/r.git', 'img', 1, 3000, 'Building')""", (pid,))
    r = _push(env, pid, "c" * 40, message)
    assert r.status_code == 200 and "skip deploy" in r.json()["message"]
    monkeypatch.setenv("GITHUB_APP_WEBHOOK_SECRET", "app-secret")
    body = json.dumps({"ref": "refs/heads/main", "head_commit": {"id": "c" * 40, "message": message},
                       "repository": {"id": 1, "clone_url": "https://github.com/o/r.git",
                                      "html_url": "https://github.com/o/r"}}).encode()
    r = env.client.post("/webhooks/github-app", content=body, headers={
        "X-GitHub-Event": "push", "x-hub-signature-256": _signed("app-secret", body)})
    assert r.status_code == 200 and "skip deploy" in r.json()["message"]
    # Neither a new deployment nor a push saved for after the running build.
    assert _sql("SELECT count(*) FROM deployments WHERE project_id = %s", (pid,)) == [(1,)]
    assert _sql("SELECT count(*) FROM pending_pushes WHERE project_id = %s", (pid,)) == [(0,)]
    # Without the marker the same push is saved as usual.
    assert _push(env, pid, "d" * 40, "skip the deploy step in tests").status_code == 202


# ── Repository access and project binding ────────────────────────────────

def test_project_creation_refuses_a_repo_the_user_cannot_read(env):
    env.access["deny"].add("https://github.com/someone/private")
    env.as_user("owner")
    r = env.client.post("/projects", json={"name": "x", "namespace": "x-ns",
                                           "repo_url": "https://github.com/someone/private"})
    assert r.status_code == 403
    assert _sql("SELECT count(*) FROM projects") == [(0,)]


def test_project_records_the_repo_it_is_bound_to(env):
    pid = _make_project(env)
    assert _sql("SELECT github_repo_id, github_repo_full_name FROM projects WHERE id = %s", (pid,)) == [(1, "o/r")]


def test_deploy_refuses_a_repo_the_user_cannot_read(env):
    pid = _make_project(env)
    env.access["deny"].add("https://github.com/someone/private")
    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/someone/private"})
    assert r.status_code == 403
    assert _sql("SELECT count(*) FROM deployments") == [(0,)]


def test_deploy_must_use_the_projects_repo(env):
    pid = _make_project(env)  # bound to o/r
    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/other"})
    assert r.status_code == 403 and "o/r" in r.json()["detail"]


def test_first_github_deploy_binds_an_unbound_project(env):
    env.as_user("owner")
    r = env.client.post("/projects", json={"name": "Loose", "namespace": "loose-ns"})
    pid = r.json()["id"]
    _sql("UPDATE projects SET status = 'Ready' WHERE id = %s", (pid,))
    assert env.client.post(f"/projects/{pid}/deployments",
                           json={"repo_url": "https://github.com/o/other", "branch": "dev"}).status_code == 202
    assert _sql("SELECT github_repo_id, repo_url, branch FROM projects WHERE id = %s", (pid,)) == [
        (2, "https://github.com/o/other", "dev")]


def test_a_project_made_in_the_ui_auto_deploys_pushes_to_its_branch(env, monkeypatch):
    """Projects created in the UI have no repo_url; the first deploy binds them, and the
    GitHub App's pushes to the chosen branch must then find and deploy them."""
    env.as_user("owner")
    pid = env.client.post("/projects", json={"name": "Ui", "namespace": "ui-ns"}).json()["id"]
    _sql("UPDATE projects SET status = 'Ready' WHERE id = %s", (pid,))
    assert env.client.post(f"/projects/{pid}/deployments",
                           json={"repo_url": "https://github.com/o/other", "branch": "dev"}).status_code == 202
    _sql("UPDATE deployments SET state = 'Running' WHERE project_id = %s", (pid,))

    monkeypatch.setenv("GITHUB_APP_WEBHOOK_SECRET", "app-secret")

    def push(branch):
        body = json.dumps({"ref": f"refs/heads/{branch}", "head_commit": {"id": "e" * 40, "message": "m"},
                           "repository": {"id": 2, "clone_url": "https://github.com/o/other.git",
                                          "html_url": "https://github.com/o/other"}}).encode()
        return env.client.post("/webhooks/github-app", content=body, headers={
            "X-GitHub-Event": "push", "x-hub-signature-256": _signed("app-secret", body)})

    assert push("main").json()["message"].startswith("No matching project")
    assert len(push("dev").json()["deployment_ids"]) == 1


def test_editors_choose_the_auto_deploy_branch(env):
    pid = _make_project(env)
    env.as_user("viewer")
    assert env.client.put(f"/projects/{pid}/branch", json={"branch": "dev"}).status_code == 403
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/branch", json={"branch": "../etc"}).status_code == 422
    r = env.client.put(f"/projects/{pid}/branch", json={"branch": "release/2.0"})
    assert r.status_code == 200 and r.json() == {"branch": "release/2.0"}
    assert env.client.get(f"/projects/{pid}").json()["branch"] == "release/2.0"
    assert env.client.put(f"/projects/{pid}/branch", json={"branch": "release/2.0"}).status_code == 200
    entries = _sql("SELECT details FROM audit_logs WHERE project_id = %s AND action = 'SET_BRANCH'", (pid,))
    assert [e[0] for e in entries] == [{"branch": "release/2.0", "from": "main"}]


def test_switching_branch_drops_a_saved_push_from_the_old_one(env):
    pid = _make_project(env)
    _sql("INSERT INTO pending_pushes (project_id, repo_url, branch, commit_sha) "
         "VALUES (%s, 'https://github.com/o/r.git', 'main', %s)", (pid, "e" * 40))
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/branch", json={"branch": "main"}).status_code == 200
    assert _sql("SELECT count(*) FROM pending_pushes WHERE project_id = %s", (pid,)) == [(1,)]
    assert env.client.put(f"/projects/{pid}/branch", json={"branch": "dev"}).status_code == 200
    assert _sql("SELECT count(*) FROM pending_pushes WHERE project_id = %s", (pid,)) == [(0,)]


def test_project_webhook_deploys_after_a_manual_deploy_without_dot_git(env):
    """The UI deploys https://github.com/o/r; GitHub's push says https://github.com/o/r.git."""
    pid = _make_project(env)
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/r"}).status_code == 202
    _sql("UPDATE deployments SET state = 'Running' WHERE project_id = %s", (pid,))
    (secret,) = _sql("SELECT webhook_secret FROM projects WHERE id = %s", (pid,))[0]
    body = json.dumps({"ref": "refs/heads/main", "head_commit": {"id": "c" * 40, "message": "m"},
                       "repository": {"id": 1, "clone_url": "https://github.com/O/R.git"}}).encode()
    r = env.client.post(f"/webhooks/github/{pid}", content=body, headers={
        "X-GitHub-Event": "push", "x-hub-signature-256": _signed(secret, body)})
    assert r.status_code == 200 and r.json()["deployment_id"], r.text


def test_github_app_push_finds_a_bound_project_whatever_its_url_looks_like(env, monkeypatch):
    pid = _make_project(env)  # bound to repository id 1
    _sql("UPDATE projects SET repo_url = 'https://github.com/O/R/' WHERE id = %s", (pid,))
    monkeypatch.setenv("GITHUB_APP_WEBHOOK_SECRET", "app-secret")
    body = json.dumps({"ref": "refs/heads/main", "head_commit": {"id": "d" * 40, "message": "m"},
                       "repository": {"id": 1, "clone_url": "https://github.com/o/r.git",
                                      "html_url": "https://github.com/o/r"}}).encode()
    r = env.client.post("/webhooks/github-app", content=body, headers={
        "X-GitHub-Event": "push", "x-hub-signature-256": _signed("app-secret", body)})
    assert r.status_code == 200 and len(r.json()["deployment_ids"]) == 1, r.text


def test_project_webhook_ignores_pushes_from_another_repo(env):
    pid = _make_project(env)  # bound to repo id 1
    (secret,) = _sql("SELECT webhook_secret FROM projects WHERE id = %s", (pid,))[0]
    body = json.dumps({"ref": "refs/heads/main", "repository": {"id": 99, "clone_url": "https://github.com/o/r.git"}}).encode()
    r = env.client.post(f"/webhooks/github/{pid}", content=body,
                        headers={"X-GitHub-Event": "push", "x-hub-signature-256": _signed(secret, body)})
    assert r.status_code == 403


# ── Deploy limits ────────────────────────────────────────────────────────

def test_monthly_deploy_limit_per_project(env):
    pid = _make_project(env)
    env.stubs.set("MAX_DEPLOYS_PER_PROJECT_PER_MONTH", 1)
    env.as_user("owner")
    first = env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/r"})
    assert first.status_code == 202
    _sql("UPDATE deployments SET state = 'Running'")
    second = env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/r"})
    assert second.status_code == 429 and "this month" in second.json()["detail"]


def test_active_deploys_per_user_limit(env):
    p1 = _make_project(env, name="One")
    p2 = _make_project(env, name="Two")
    env.stubs.set("MAX_ACTIVE_DEPLOYS_PER_USER", 1)
    env.as_user("owner")
    assert env.client.post(f"/projects/{p1}/deployments", json={"repo_url": "https://github.com/o/r"}).status_code == 202
    r = env.client.post(f"/projects/{p2}/deployments", json={"repo_url": "https://github.com/o/r"})
    assert r.status_code == 429 and "in progress" in r.json()["detail"]


# ── Vanity subdomains ────────────────────────────────────────────────────────

def test_vanity_subdomain_set_change_remove(env):
    pid = _make_project(env)
    env.as_user("editor")
    r = env.client.put(f"/projects/{pid}/subdomain", json={"subdomain": "MyApp"})
    assert r.status_code == 200
    assert r.json()["subdomain"] == "myapp"
    assert r.json()["vanity_url"] == "https://myapp-shipzen.jeneeldumasia.codes"
    assert _sql("SELECT action FROM audit_logs WHERE action = 'SET_SUBDOMAIN'") == [("SET_SUBDOMAIN",)]
    r = env.client.put(f"/projects/{pid}/subdomain", json={"subdomain": None})
    assert r.status_code == 200 and r.json()["subdomain"] is None and r.json()["vanity_url"] is None


def test_vanity_subdomain_rules(env):
    pid = _make_project(env)
    env.as_user("viewer")
    assert env.client.put(f"/projects/{pid}/subdomain", json={"subdomain": "myapp"}).status_code == 403
    env.as_user("owner")
    for bad in ("ab", "-app", "app-", "my--app", "my_app", "grafana", "argocd", "abcdefgh-store", "1app"):
        assert env.client.put(f"/projects/{pid}/subdomain", json={"subdomain": bad}).status_code == 422, bad


def test_vanity_subdomain_is_unique_among_live_projects(env):
    p1 = _make_project(env, name="One")
    p2 = _make_project(env, name="Two")
    env.as_user("owner")
    assert env.client.put(f"/projects/{p1}/subdomain", json={"subdomain": "shop"}).status_code == 200
    assert env.client.put(f"/projects/{p2}/subdomain", json={"subdomain": "shop"}).status_code == 409
    # Once the first project is deleted, the name is free again.
    assert env.client.delete(f"/projects/{p1}").status_code == 202
    assert env.client.put(f"/projects/{p2}/subdomain", json={"subdomain": "shop"}).status_code == 200


# ── Blue-green: instant rollback within the grace period ─────────────────────

def test_rollback_within_grace_period_is_instant(env):
    pid = _make_project(env)
    # 'old' just stopped being live: still running (replicas 1), grace period set.
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state,
                                     created_at, scale_down_after)
            VALUES ('old', %s, 'https://github.com/o/r', 'img:old', 1, 8080, 'Running',
                    NOW() - INTERVAL '5 minutes', NOW() + INTERVAL '5 minutes'),
                   ('new', %s, 'https://github.com/o/r', 'img:new', 1, 8080, 'Running', NOW(), NULL)""",
         (pid, pid))
    _sql("UPDATE projects SET live_deployment_id = 'new' WHERE id = %s", (pid,))
    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/rollback")
    assert r.status_code == 202
    assert r.json()["instant"] is True and r.json()["deployment_id"] == "old"
    assert _sql("SELECT live_deployment_id FROM projects WHERE id = %s", (pid,)) == [("old",)]
    # No new release was created; the one we left now has its own grace period.
    assert _sql("SELECT count(*) FROM deployments WHERE project_id = %s", (pid,)) == [(2,)]
    assert _sql("SELECT scale_down_after IS NOT NULL FROM deployments WHERE deployment_id = 'new'") == [(True,)]
    assert _sql("SELECT scale_down_after FROM deployments WHERE deployment_id = 'old'") == [(None,)]


# ── Commit-aware deploys, redeploy, apply env ────────────────────────────────

def test_manual_deploy_records_branch_and_trigger(env):
    pid = _make_project(env)
    env.as_user("editor")
    dep = env.client.post(f"/projects/{pid}/deployments",
                          json={"repo_url": "https://github.com/o/r", "branch": "dev"}).json()
    assert dep["branch"] == "dev" and dep["triggered_by"] == "user:editor"
    listed = env.client.get(f"/projects/{pid}/deployments").json()[0]
    for field in ("commit_sha", "commit_message", "commit_author", "commit_url", "branch", "triggered_by", "created_at"):
        assert field in listed


def test_triggered_by_cannot_be_set_by_the_caller(env):
    pid = _make_project(env)
    env.as_user("editor")
    dep = env.client.post(f"/projects/{pid}/deployments?triggered_by=push",
                          json={"repo_url": "https://github.com/o/r"}).json()
    assert dep["triggered_by"] == "user:editor"


def test_redeploy_builds_the_same_repo_branch_and_port_again(env):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, branch)
            VALUES ('src', %s, 'https://github.com/o/r', 'img', 1, 3000, 'Running', 'dev')""", (pid,))
    env.as_user("viewer")
    assert env.client.post(f"/projects/{pid}/deployments/src/redeploy").status_code == 403
    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/deployments/src/redeploy")
    assert r.status_code == 202
    new = r.json()
    assert (new["repo_url"], new["port"], new["branch"], new["triggered_by"]) == (
        "https://github.com/o/r", 3000, "dev", "redeploy:editor")
    assert env.client.post(f"/projects/{pid}/deployments/nope/redeploy").status_code == 404


def test_push_webhook_records_the_pushed_commit(env):
    pid = _make_project(env)
    (secret,) = _sql("SELECT webhook_secret FROM projects WHERE id = %s", (pid,))[0]
    body = json.dumps({
        "ref": "refs/heads/main",
        "repository": {"id": 1, "clone_url": "https://github.com/o/r.git"},
        "head_commit": {"id": "a" * 40, "message": "Fix login", "author": {"name": "Jeneel"},
                        "url": "https://github.com/o/r/commit/" + "a" * 40},
    }).encode()
    r = env.client.post(f"/webhooks/github/{pid}", content=body,
                        headers={"X-GitHub-Event": "push", "x-hub-signature-256": _signed(secret, body)})
    assert r.status_code == 200
    assert _sql("SELECT commit_sha, commit_message, commit_author, triggered_by, branch FROM deployments "
                "WHERE project_id = %s", (pid,)) == [("a" * 40, "Fix login", "Jeneel", "push", "main")]


def _push(env, pid, sha, message="change"):
    (secret,) = _sql("SELECT webhook_secret FROM projects WHERE id = %s", (pid,))[0]
    body = json.dumps({
        "ref": "refs/heads/main",
        "repository": {"id": 1, "clone_url": "https://github.com/o/r.git"},
        "head_commit": {"id": sha, "message": message, "author": {"name": "Jeneel"}},
    }).encode()
    return env.client.post(f"/webhooks/github/{pid}", content=body,
                           headers={"X-GitHub-Event": "push", "x-hub-signature-256": _signed(secret, body)})


def _deploys(pid):
    return _sql("SELECT state, commit_sha FROM deployments WHERE project_id = %s ORDER BY created_at", (pid,))


def test_a_push_during_a_build_deploys_when_the_build_finishes(env):
    pid = _make_project(env)
    assert _push(env, pid, "a" * 40).status_code == 200
    _sql("UPDATE deployments SET state = 'Building' WHERE project_id = %s", (pid,))

    # Two more pushes while it builds: the newest one is kept, nothing is dropped.
    for sha in ("b" * 40, "c" * 40):
        r = _push(env, pid, sha, message=f"commit {sha[0]}")
        assert r.status_code == 202 and "when the current deployment finishes" in r.json()["message"]
    assert _deploys(pid) == [("Building", "a" * 40)]
    assert _sql("SELECT commit_sha, commit_message FROM pending_pushes WHERE project_id = %s", (pid,)) == [
        ("c" * 40, "commit c")]
    env.as_user("viewer")
    waiting = env.client.get(f"/projects/{pid}").json()["pending_push"]
    assert (waiting["commit_sha"], waiting["commit_message"]) == ("c" * 40, "commit c")

    start = _find("start_pending_pushes_once")
    assert start() == 0  # still building
    _sql("UPDATE deployments SET state = 'Running' WHERE project_id = %s", (pid,))
    assert start() == 1
    assert _deploys(pid) == [("Running", "a" * 40), ("Queued", "c" * 40)]
    assert _sql("SELECT count(*) FROM pending_pushes") == [(0,)]
    assert _sql("SELECT count(*) FROM outbox_events") == [(2,)]
    assert start() == 0
    assert env.client.get(f"/projects/{pid}").json()["pending_push"] is None


def test_a_push_while_the_deploy_is_still_queued_joins_it(env):
    pid = _make_project(env)
    _push(env, pid, "a" * 40)
    # The worker hasn't cloned yet, so the queued build will include this push.
    r = _push(env, pid, "b" * 40, message="newer")
    assert r.status_code == 202 and "queued deployment will include" in r.json()["message"]
    assert _sql("SELECT state, commit_sha, commit_message FROM deployments WHERE project_id = %s", (pid,)) == [
        ("Queued", "b" * 40, "newer")]
    assert _sql("SELECT count(*) FROM pending_pushes") == [(0,)]


def test_a_redelivered_push_is_not_saved_again(env):
    pid = _make_project(env)
    _push(env, pid, "a" * 40)
    _sql("UPDATE deployments SET state = 'Building' WHERE project_id = %s", (pid,))
    r = _push(env, pid, "a" * 40)
    assert r.status_code == 202 and "already deploying" in r.json()["message"]
    assert _sql("SELECT count(*) FROM pending_pushes") == [(0,)]


def test_two_pushes_at_the_same_moment_dont_fail(env):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, commit_sha)
            VALUES ('d1', %s, 'https://github.com/o/r.git', 'img', 1, 8080, 'Building', %s)""", (pid, "a" * 40))
    # The other delivery's deployment wasn't visible when this one looked.
    real = _find("handle_push_while_in_flight")
    calls = []

    def first_sees_nothing(*args):
        calls.append(1)
        return None if len(calls) == 1 else real(*args)

    env.stubs.set("handle_push_while_in_flight", first_sees_nothing)
    r = _push(env, pid, "b" * 40)
    assert r.status_code == 202 and "when the current deployment finishes" in r.json()["message"]
    assert _sql("SELECT commit_sha FROM pending_pushes WHERE project_id = %s", (pid,)) == [("b" * 40,)]
    assert _sql("SELECT count(*) FROM deployments") == [(1,)]


def test_saved_pushes_follow_deploy_limits_and_deleted_projects(env):
    paused, gone = _make_project(env, name="Paused"), _make_project(env, name="Gone")
    for pid in (paused, gone):
        _push(env, pid, "a" * 40)
        _sql("UPDATE deployments SET state = 'Building' WHERE project_id = %s", (pid,))
        _push(env, pid, "b" * 40)
    assert _sql("SELECT count(*) FROM pending_pushes") == [(2,)]
    _sql("UPDATE deployments SET state = 'Failed'")
    _sql("UPDATE projects SET deleted_at = NOW() WHERE id = %s", (gone,))
    _sql("INSERT INTO platform_settings (key, value) VALUES ('deploy_freeze', '{\"paused\": true}')")

    assert _find("start_pending_pushes_once")() == 0
    assert _sql("SELECT count(*) FROM pending_pushes") == [(0,)]
    assert _sql("SELECT count(*) FROM deployments WHERE state = 'Queued'") == [(0,)]


def test_github_app_push_during_a_build_is_saved(env, monkeypatch):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, commit_sha)
            VALUES ('d1', %s, 'https://github.com/o/r.git', 'img', 1, 3000, 'Deploying', %s)""", (pid, "a" * 40))
    monkeypatch.setenv("GITHUB_APP_WEBHOOK_SECRET", "app-secret")
    body = json.dumps({"ref": "refs/heads/main", "head_commit": {"id": "b" * 40, "message": "m"},
                       "repository": {"id": 1, "clone_url": "https://github.com/o/r.git",
                                      "html_url": "https://github.com/o/r"}}).encode()
    r = env.client.post("/webhooks/github-app", content=body, headers={
        "X-GitHub-Event": "push", "x-hub-signature-256": _signed("app-secret", body)})
    assert r.status_code == 200 and r.json()["deployment_ids"] == []
    assert _sql("SELECT commit_sha FROM pending_pushes WHERE project_id = %s", (pid,)) == [("b" * 40,)]
    _sql("UPDATE deployments SET state = 'Running'")
    assert _find("start_pending_pushes_once")() == 1
    assert _sql("SELECT port, commit_sha, triggered_by FROM deployments WHERE state = 'Queued'") == [
        (3000, "b" * 40, "push")]


def test_apply_env_needs_a_running_release(env):
    pid = _make_project(env)
    env.as_user("viewer")
    assert env.client.post(f"/projects/{pid}/env/apply").status_code == 403
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/env/apply").status_code == 409


def test_env_endpoints_survive_a_missing_secret_and_report_an_unreachable_store(env, monkeypatch):
    pid = _make_project(env)
    env.sm.data.pop(f"shipzen-project-{pid}")  # e.g. created before Secret Manager was set up
    env.as_user("editor")
    assert env.client.get(f"/projects/{pid}/env").json() == {"keys": []}
    assert env.client.get(f"/projects/{pid}/secrets").json() == {"secrets": []}
    assert env.client.delete(f"/projects/{pid}/env/A").status_code == 200
    assert env.client.delete(f"/projects/{pid}/secrets/A").status_code == 404
    assert env.client.put(f"/projects/{pid}/env", json={"key": "A", "value": "1"}).status_code == 200
    assert env.sm.keys(pid) == {"A"}

    def down(request):
        raise Exception("503 Unavailable")
    monkeypatch.setattr(env.sm, "access_secret_version", down)
    before = _sql("SELECT count(*) FROM audit_logs WHERE project_id = %s", (pid,))
    for method, path, body in (("get", "env", None), ("get", "secrets", None), ("put", "env", {"key": "B", "value": "2"}),
                               ("post", "secrets", {"key": "B", "value": "2"}), ("delete", "env/A", None),
                               ("delete", "secrets/A", None)):
        kwargs = {"json": body} if body else {}
        r = getattr(env.client, method)(f"/projects/{pid}/{path}", **kwargs)
        assert r.status_code == 500, (method, path)
        assert "503" not in r.text  # the store's own error stays in the log
    assert _sql("SELECT count(*) FROM audit_logs WHERE project_id = %s", (pid,)) == before
    assert env.sm.keys(pid) == {"A"}


def _running_release(pid, dep, replicas=1, live=False):
    _sql("INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state) "
         "VALUES (%s, %s, 'https://github.com/o/r', 'img', %s, 8080, 'Running')", (dep, pid, replicas))
    if live:
        _sql("UPDATE projects SET live_deployment_id = %s WHERE id = %s", (dep, pid))


def test_apply_env_refreshes_the_secret_then_restarts_the_live_release(env, monkeypatch):
    import kubernetes.client
    import time
    pid = _make_project(env)
    calls = []
    custom = MagicMock()
    custom.patch_namespaced_custom_object.side_effect = lambda **kw: calls.append(("refresh", kw))
    apps = MagicMock()
    apps.patch_namespaced_deployment.side_effect = lambda **kw: calls.append(("restart", kw))
    monkeypatch.setattr(kubernetes.client, "CustomObjectsApi", lambda: custom)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    env.stubs.set("apps_v1", apps)
    # The live release wins over a newer one, and a release on standby is never touched.
    _running_release(pid, "dep-live", live=True)
    _running_release(pid, "dep-newer")
    _running_release(pid, "dep-standby", replicas=0)
    ns = _sql("SELECT namespace FROM projects WHERE id = %s", (pid,))[0][0]

    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/env/apply")
    assert r.status_code == 200 and r.json()["deployment_id"] == "dep-live"
    assert [c[0] for c in calls] == ["refresh", "restart"]
    refresh, restart = calls[0][1], calls[1][1]
    assert (refresh["name"], refresh["namespace"], refresh["plural"]) == ("dep-live-secrets", ns, "externalsecrets")
    assert "force-sync" in refresh["body"]["metadata"]["annotations"]
    assert (restart["name"], restart["namespace"]) == ("dep-live", ns)
    assert "kubectl.kubernetes.io/restartedAt" in restart["body"]["spec"]["template"]["metadata"]["annotations"]
    assert _sql("SELECT action, resource_id FROM audit_logs WHERE project_id = %s AND action = 'APPLY_ENV'",
                (pid,)) == [("APPLY_ENV", "dep-live")]


def test_apply_env_reports_a_cluster_failure_and_logs_nothing(env, monkeypatch):
    import kubernetes.client
    pid = _make_project(env)
    custom = MagicMock()
    custom.patch_namespaced_custom_object.side_effect = RuntimeError("cluster down")
    monkeypatch.setattr(kubernetes.client, "CustomObjectsApi", lambda: custom)
    apps = MagicMock()
    env.stubs.set("apps_v1", apps)
    _running_release(pid, "dep1")
    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/env/apply")
    assert r.status_code == 500 and "redeploy" in r.json()["detail"]
    apps.patch_namespaced_deployment.assert_not_called()
    assert _sql("SELECT count(*) FROM audit_logs WHERE action = 'APPLY_ENV'") == [(0,)]


# ── Runtime logs and metrics ─────────────────────────────────────────────────

def test_runtime_logs_are_scoped_to_the_project_and_redacted(env):
    pid = _make_project(env, namespace="demo-logs")
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state)
            VALUES ('d1', %s, 'https://github.com/o/r', 'img', 1, 8080, 'Running')""", (pid,))
    calls = []

    def fake_logs(namespace, deployment_id, since_ns=None, limit=500, search=None):
        calls.append((namespace, deployment_id, since_ns, limit, search))
        return [{"ts": 5, "pod": "d1-x", "line": "Authorization: Bearer abcdefghijklmnop"}]
    env.stubs.set("runtime_logs", fake_logs)

    env.as_user("stranger")
    assert env.client.get(f"/projects/{pid}/deployments/d1/runtime-logs").status_code == 403
    env.as_user("viewer")
    r = env.client.get(f"/projects/{pid}/deployments/d1/runtime-logs?since=3&q=err")
    assert r.status_code == 200
    assert r.json()["last"] == 5
    assert "abcdefghijklmnop" not in r.json()["lines"][0]["line"]
    assert calls == [("demo-logs", "d1", 3, 500, "err")]
    assert env.client.get(f"/projects/{pid}/deployments/other/runtime-logs").status_code == 404
    assert env.client.get(f"/projects/{pid}/deployments/d1/runtime-logs?limit=5000").status_code == 422


def test_metrics_need_read_access_and_a_known_range(env):
    pid = _make_project(env, namespace="demo-metrics")
    env.stubs.set("project_metrics", lambda ns, r: {"range": r, "series": {"cpu_cores": [[1, 0.1]]}, "ns": ns})
    env.as_user("stranger")
    assert env.client.get(f"/projects/{pid}/metrics").status_code == 403
    env.as_user("viewer")
    r = env.client.get(f"/projects/{pid}/metrics?range=24h")
    assert r.status_code == 200 and r.json()["ns"] == "demo-metrics"
    assert env.client.get(f"/projects/{pid}/metrics?range=7d").status_code == 422


def test_observability_queries_only_use_checked_names():
    import observability_client as oc
    assert oc.log_query("demo", "d1", 'x"} or {a=~".+') == '{namespace="demo", pod=~"d1-.*"} |= `x"} or {a=~".+`'
    assert "`" not in oc.log_query("demo", "d1", "a`b").split("|=")[1].strip()[1:-1]
    for bad in ('demo"}', "Demo", "a b", ""):
        with pytest.raises(ValueError):
            oc.log_selector(bad, "d1")
        with pytest.raises(ValueError):
            oc.metric_queries(bad)


# ── Scaling ──────────────────────────────────────────────────────────────────

def test_scaling_is_validated_and_saved(env):
    pid = _make_project(env)
    url = f"/projects/{pid}/scaling"
    env.as_user("viewer")
    assert env.client.put(url, json={"instance_size": "medium", "min_instances": 1, "max_instances": 3}).status_code == 403
    env.as_user("editor")
    for bad in ({"instance_size": "huge"}, {"min_instances": 0}, {"min_instances": 3, "max_instances": 2},
                {"instance_size": "large", "max_instances": 3}, {"max_instances": 6}):
        assert env.client.put(url, json=bad).status_code == 422, bad
    r = env.client.put(url, json={"instance_size": "medium", "min_instances": 1, "max_instances": 3})
    assert r.status_code == 200
    assert (r.json()["instance_size"], r.json()["min_instances"], r.json()["max_instances"]) == ("medium", 1, 3)
    assert env.client.get(f"/projects/{pid}").json()["max_instances"] == 3


# ── Email notifications ──────────────────────────────────────────────────────

def test_users_can_turn_deploy_emails_off(env):
    env.as_user("editor")
    assert env.client.get("/users/me").json()["email_notifications"] is True
    assert env.client.put("/users/me/notifications", json={"email": False}).json() == {"email_notifications": False}
    assert env.client.get("/users/me").json()["email_notifications"] is False
    env.as_user("owner")
    assert env.client.get("/users/me").json()["email_notifications"] is True


def test_deploy_emails_go_to_owners_and_editors_who_want_them(env, monkeypatch):
    from shipzen_common import notify
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state,
                                     commit_sha, commit_message, branch)
            VALUES ('d1', %s, 'https://github.com/o/r', 'img', 1, 8080, 'Failed', %s, 'Fix login', 'main')""",
         (pid, "a" * 40))
    _sql("UPDATE users SET email_notifications = FALSE WHERE id = 'editor'")
    sent = []
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setattr(notify, "send_email", lambda to, subject, text, html: sent.append((to, subject, text)))
    monkeypatch.setattr(notify, "_in_background", lambda fn, *args: fn(*args))
    redis = MagicMock()
    redis.set.side_effect = [True, None]   # second call: already sent
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        notify.notify_deployment(conn, redis, "d1", "failed", "token ghp_abcdefghijklmnopqrstuvwxyz0123456789 bad")
        notify.notify_deployment(conn, redis, "d1", "failed", "again")
    finally:
        conn.close()
    assert len(sent) == 1
    to, subject, text = sent[0]
    assert to == ["owner@example.com"]          # viewer never, editor opted out
    assert subject == "Demo failed to deploy"
    assert "aaaaaaa: Fix login" in text and "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in text


def test_a_broken_preview_email_says_the_live_app_is_fine(env, monkeypatch):
    from shipzen_common import notify
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state,
                                     commit_sha, branch, kind, pr_number)
            VALUES ('p1', %s, 'https://github.com/o/r', 'img', 1, 8080, 'Failed', %s, 'feature', 'preview', 7)""",
         (pid, "b" * 40))
    sent = []
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setattr(notify, "send_email", lambda to, subject, text, html: sent.append((subject, text)))
    monkeypatch.setattr(notify, "_in_background", lambda fn, *args: fn(*args))
    redis = MagicMock()
    redis.set.return_value = True
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        notify.notify_deployment(conn, redis, "p1", "failed", "build broke")
        notify.notify_deployment(conn, redis, "p1", "down")
    finally:
        conn.close()
    assert [s for s, _ in sent] == ["Demo preview for PR #7 failed to deploy", "Demo preview for PR #7 is down"]
    assert all("live app is not affected" in text for _, text in sent)


def test_no_resend_key_means_no_email(monkeypatch):
    from shipzen_common import notify
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    conn = MagicMock()
    notify.notify_deployment(conn, MagicMock(), "d1", "live")
    conn.cursor.assert_not_called()


# ── Preview deploys ──────────────────────────────────────────────────────────

def _pr_event(env, monkeypatch, action="opened", number=7, head_repo_id=1, sha="b" * 40):
    monkeypatch.setenv("GITHUB_APP_WEBHOOK_SECRET", "app-secret")
    body = json.dumps({
        "action": action,
        "pull_request": {
            "number": number, "title": "Add search", "html_url": f"https://github.com/o/r/pull/{number}",
            "user": {"login": "dev"},
            "base": {"repo": {"id": 1}},
            "head": {"ref": "feature", "sha": sha, "repo": {"id": head_repo_id}},
        },
    }).encode()
    return env.client.post("/webhooks/github-app", content=body, headers={
        "X-GitHub-Event": "pull_request", "x-hub-signature-256": _signed("app-secret", body)})


def test_a_bound_project_without_a_stored_url_still_gets_previews(env, monkeypatch):
    pid = _make_project(env)
    _sql("UPDATE projects SET repo_url = NULL WHERE id = %s", (pid,))  # as the UI creates them
    r = _pr_event(env, monkeypatch)
    assert r.status_code == 200 and len(r.json()["deployment_ids"]) == 1
    assert _sql("SELECT repo_url FROM deployments WHERE project_id = %s", (pid,)) == [("https://github.com/o/r",)]


def test_migration_0019_fills_in_the_url_of_bound_projects(env):
    pid = _make_project(env)
    env.as_user("owner")
    loose = env.client.post("/projects", json={"name": "Loose", "namespace": "loose-ns"}).json()["id"]
    _sql("UPDATE projects SET repo_url = NULL WHERE id = %s", (pid,))
    _sql((ROOT / "api" / "migrations" / "0019_project_repo_url.sql").read_text())
    assert _sql("SELECT repo_url FROM projects WHERE id = %s", (pid,)) == [("https://github.com/o/r",)]
    assert _sql("SELECT repo_url FROM projects WHERE id = %s", (loose,)) == [(None,)]  # never deployed: unbound


def test_pull_request_gets_a_preview_deployment(env, monkeypatch):
    pid = _make_project(env)
    assert _sql("SELECT github_repo_id FROM projects WHERE id = %s", (pid,)) == [(1,)]
    r = _pr_event(env, monkeypatch)
    assert r.status_code == 200 and len(r.json()["deployment_ids"]) == 1
    assert _sql("SELECT kind, pr_number, branch, triggered_by, commit_sha, commit_message, state FROM deployments "
                "WHERE project_id = %s", (pid,)) == [("preview", 7, "feature", "preview", "b" * 40, "Add search", "Queued")]
    # the same PR while its preview is still building: no second build
    assert _pr_event(env, monkeypatch, action="synchronize").json()["deployment_ids"] == []


def test_fork_pull_requests_get_no_preview(env, monkeypatch):
    pid = _make_project(env)
    r = _pr_event(env, monkeypatch, head_repo_id=999)
    assert r.status_code == 200
    assert _sql("SELECT count(*) FROM deployments WHERE project_id = %s", (pid,)) == [(0,)]


def test_previews_are_capped_and_removed_when_the_pr_closes(env, monkeypatch):
    pid = _make_project(env)
    for n in (1, 2, 3):
        _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, kind, pr_number)
                VALUES (%s, %s, 'https://github.com/o/r', 'img', 1, 8080, 'Running', 'preview', %s)""", (f"p{n}", pid, n))
    assert _pr_event(env, monkeypatch, number=4).json()["deployment_ids"] == []
    _pr_event(env, monkeypatch, action="closed", number=2)
    assert _sql("SELECT state FROM deployments WHERE deployment_id = 'p2'") == [("Superseded",)]
    assert len(_pr_event(env, monkeypatch, number=4).json()["deployment_ids"]) == 1


def test_previews_dont_block_production_or_become_rollback_targets(env):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, kind, pr_number)
            VALUES ('pv', %s, 'https://github.com/o/r', 'img-preview', 1, 8080, 'Building', 'preview', 5)""", (pid,))
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/r"}).status_code == 202
    _sql("UPDATE deployments SET state = 'Running' WHERE project_id = %s", (pid,))
    assert env.client.post(f"/projects/{pid}/rollback").status_code == 409


def test_previews_cannot_be_redeployed_to_production(env):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, kind, pr_number, branch)
            VALUES ('pv', %s, 'https://github.com/o/r', 'img', 1, 8080, 'Running', 'preview', 5, 'feature')""", (pid,))
    env.as_user("editor")
    assert env.client.post(f"/projects/{pid}/deployments/pv/redeploy").status_code == 409


# ── Build folder (repo intelligence) ─────────────────────────────────────────

def test_build_folder_is_validated_kept_on_redeploy_and_copied_to_pushes(env):
    pid = _make_project(env)
    env.as_user("editor")
    url = f"/projects/{pid}/deployments"
    for bad in ("../etc", "/abs", "a b", "x;y"):
        assert env.client.post(url, json={"repo_url": "https://github.com/o/r", "build_context": bad}).status_code == 422
    r = env.client.post(url, json={"repo_url": "https://github.com/o/r", "build_context": "apps/web/"})
    assert r.status_code == 202 and r.json()["build_context"] == "apps/web"
    dep = r.json()["deployment_id"]
    _sql("UPDATE deployments SET state = 'Running' WHERE deployment_id = %s", (dep,))
    redo = env.client.post(f"/projects/{pid}/deployments/{dep}/redeploy")
    assert redo.status_code == 202 and redo.json()["build_context"] == "apps/web"
    _sql("UPDATE deployments SET state = 'Running' WHERE project_id = %s", (pid,))

    (secret,) = _sql("SELECT webhook_secret FROM projects WHERE id = %s", (pid,))[0]
    body = json.dumps({"ref": "refs/heads/main",
                       "repository": {"id": 1, "clone_url": "https://github.com/o/r"}}).encode()
    assert env.client.post(f"/webhooks/github/{pid}", content=body, headers={
        "X-GitHub-Event": "push", "x-hub-signature-256": _signed(secret, body)}).status_code == 200
    assert _sql("SELECT build_context FROM deployments WHERE project_id = %s AND triggered_by = 'push'",
                (pid,)) == [("apps/web",)]


def test_vanity_status_follows_the_route(env):
    pid = _make_project(env)
    url = f"/projects/{pid}/subdomain/status"
    routes = {"ready": False}
    env.stubs.set("_vanity_route_ready", lambda ns, host: routes["ready"])
    env.as_user("stranger")
    assert env.client.get(url).status_code == 403
    env.as_user("viewer")
    assert env.client.get(url).json() == {"state": "none", "hostname": None}
    env.as_user("owner")
    assert env.client.put(f"/projects/{pid}/subdomain", json={"subdomain": "status-demo"}).status_code == 200
    assert env.client.get(url).json()["state"] == "waiting_for_release"
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state)
            VALUES ('live1', %s, 'https://github.com/o/r', 'img', 1, 8080, 'Running')""", (pid,))
    assert env.client.get(url).json() == {"state": "pending", "hostname": "status-demo-shipzen.jeneeldumasia.codes"}
    routes["ready"] = True
    assert env.client.get(url).json()["state"] == "live"


# ── December 2026 hardening ──────────────────────────────────────────────────

def test_admins_cant_demote_themselves_or_the_last_admin(env, monkeypatch):
    env.as_user("admin")
    assert env.client.put("/admin/users/admin/role", json={"role": "user"}).status_code == 400  # yourself
    monkeypatch.setitem(USERS, "stranger", "admin")
    _sql("UPDATE users SET role = 'admin' WHERE id = 'stranger'")
    env.as_user("stranger")
    assert env.client.put("/admin/users/admin/role", json={"role": "user"}).status_code == 200  # two admins
    env.as_user("admin")  # still an admin to the auth stub; the database now has one admin
    r = env.client.put("/admin/users/stranger/role", json={"role": "user"})
    assert r.status_code == 409 and "last admin" in r.json()["detail"]


def test_queued_rollback_refuses_while_a_deploy_is_in_flight(env):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, created_at)
            VALUES ('old', %s, 'https://github.com/o/r', 'img:old', 0, 8080, 'Running', NOW() - INTERVAL '1 hour'),
                   ('live', %s, 'https://github.com/o/r', 'img:live', 1, 8080, 'Running', NOW() - INTERVAL '10 minutes'),
                   ('busy', %s, 'https://github.com/o/r', 'img:busy', 1, 8080, 'Building', NOW())""", (pid, pid, pid))
    env.as_user("editor")
    r = env.client.post(f"/projects/{pid}/rollback")
    assert r.status_code == 409 and "in progress" in r.json()["detail"]


def test_project_reports_the_callers_role(env):
    pid = _make_project(env)
    for uid, role in (("owner", "owner"), ("editor", "editor"), ("viewer", "viewer"), ("admin", "admin")):
        env.as_user(uid)
        assert env.client.get(f"/projects/{pid}").json()["my_role"] == role


def test_admin_restart_is_audited(env):
    env.stubs.set("apps_v1", MagicMock())
    env.as_user("admin")
    assert env.client.post("/admin/system/restart").status_code == 200
    assert _sql("SELECT action FROM audit_logs WHERE action = 'SYSTEM_RESTART'") == [("SYSTEM_RESTART",)]


def test_the_admin_audit_log_names_people_and_projects(env):
    pid = _make_project(env)
    env.as_user("admin")
    assert env.client.put("/admin/users/owner/suspension", json={"suspended": True}).status_code == 200
    rows = env.client.get("/admin/audit-logs").json()
    suspend = next(r for r in rows if r["action"] == "SUSPEND_USER")
    assert (suspend["user_email"], suspend["target_email"], suspend["project_name"]) == (
        "admin@example.com", "owner@example.com", None)
    create = next(r for r in rows if r["action"] == "CREATE")
    assert (create["user_email"], create["project_name"], create["target_email"]) == (
        "owner@example.com", _sql("SELECT name FROM projects WHERE id = %s", (pid,))[0][0], None)


@pytest.mark.parametrize("path", ["/admin/audit-logs", "/admin/deployments", "/audit", "/projects"])
@pytest.mark.parametrize("limit", [0, -1])
def test_list_endpoints_reject_a_limit_below_one(env, path, limit):
    env.as_user("admin")
    assert env.client.get(path, params={"limit": limit}).status_code == 422


def test_deploy_rejects_bad_branch_names(env):
    pid = _make_project(env)
    env.as_user("editor")
    for bad in ("-x", "a..b", "a b"):
        r = env.client.post(f"/projects/{pid}/deployments", json={"repo_url": "https://github.com/o/r", "branch": bad})
        assert r.status_code == 422, bad


def test_admin_metrics_reads_nodes_database_and_argocd(env):
    def node(name, cpu, ready="True"):
        return SimpleNamespace(metadata=SimpleNamespace(name=name),
                               status=SimpleNamespace(allocatable={"cpu": cpu},
                                                      conditions=[SimpleNamespace(type="Ready", status=ready)]))
    core = MagicMock()
    core.list_node.return_value.items = [node("a", "2"), node("b", "1500m")]
    custom = MagicMock()
    custom.list_cluster_custom_object.return_value = {"items": [
        {"metadata": {"name": "a"}, "usage": {"cpu": "700000000n"}},   # 700m
        {"metadata": {"name": "b"}, "usage": {"cpu": "175m"}},
    ]}
    custom.list_namespaced_custom_object.return_value = {"items": [
        {"metadata": {"name": "other"}, "status": {"sync": {"status": "OutOfSync"}}},
        {"metadata": {"name": "shipzen-platform"}, "status": {"sync": {"status": "Synced"}}},
    ]}
    env.stubs.set("k8s_client", SimpleNamespace(CoreV1Api=lambda: core, CustomObjectsApi=lambda: custom))
    redis_stub = MagicMock()
    redis_stub.info.return_value = {"keyspace_hits": 90, "keyspace_misses": 10}
    env.stubs.set("get_redis", lambda: redis_stub)

    env.as_user("owner")
    assert env.client.get("/admin/metrics").status_code == 403
    env.as_user("admin")
    m = env.client.get("/admin/metrics").json()
    assert m["nodes"] == {"total": 2, "active": 2, "cpu_usage_pct": 25}  # 875m of 3500m
    assert m["redis"] == {"hit_rate_pct": 90}
    assert m["argocd"] == {"status": "Synced"}
    # A test database is a few MB of the 10 GB default disk.
    assert m["db"]["text"].endswith(" GB of 10 GB") and m["db"]["storage_pct"] == 0

    # Nothing reachable: honest "Unknown"/"Unavailable", not made-up numbers.
    def down():
        raise RuntimeError("no cluster")
    env.stubs.set("k8s_client", SimpleNamespace(CoreV1Api=down, CustomObjectsApi=down))
    env.stubs.set("get_connection", down)
    m = env.client.get("/admin/metrics").json()
    assert m["argocd"] == {"status": "Unknown"} and m["db"]["text"] == "Unavailable"


def test_an_email_invitation_is_emailed_when_email_is_set_up(env, monkeypatch):
    from shipzen_common import notify
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda to, subject, text, html: sent.append((to, subject, text)) or True)
    env.as_user("admin")

    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    r = env.client.post("/admin/invitations", json={"email": "nokey@example.com"})
    assert r.status_code == 201 and r.json()["emailed"] is False and sent == []

    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    r = env.client.post("/admin/invitations", json={"github_login": "someone"})
    assert r.json()["emailed"] is False and sent == []  # no address to send to

    r = env.client.post("/admin/invitations", json={"email": "Friend@Example.com", "role": "admin"})
    assert r.status_code == 201 and r.json()["emailed"] is True
    (to, subject, text), = sent
    assert to == ["friend@example.com"] and subject == "You're invited to ShipZen"
    assert "as a platform admin" in text and notify.UI_URL in text and "valid until" in text

    # Resend refusing it doesn't fail the invitation; the UI then says to pass the link on.
    monkeypatch.setattr(notify, "send_email", lambda *a: False)
    r = env.client.post("/admin/invitations", json={"email": "later@example.com", "expires_in_days": None})
    assert r.status_code == 201 and r.json()["emailed"] is False


# ── Live status and logs (WebSockets) and stored build logs ──────────────────

class _FakePubSub:
    def __init__(self, redis):
        self.redis, self.channels, self.closed = redis, [], False

    async def subscribe(self, channel):
        self.channels.append(channel)

    async def listen(self):
        yield {"type": "subscribe", "data": 1}
        for channel in self.channels:
            for data in self.redis.published.get(channel, []):
                yield {"type": "message", "data": data}

    async def unsubscribe(self):
        pass

    async def close(self):
        self.closed = True


class _FakeAsyncRedis:
    """Tickets and pub/sub for the socket endpoints. listen() ends after the queued messages."""

    def __init__(self):
        self.kv, self.published, self.pubsubs = {}, {}, []

    async def set(self, key, value, ex=None):
        self.kv[key] = value

    async def getdel(self, key):
        return self.kv.pop(key, None)

    async def lrange(self, key, start, end):
        return list(self.kv.get(key, []))

    def pubsub(self):
        self.pubsubs.append(_FakePubSub(self))
        return self.pubsubs[-1]


@pytest.fixture
def live(env):
    redis = _FakeAsyncRedis()
    env.stubs.set("_aioredis_client", redis)
    pid = _make_project(env)
    _sql("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state) "
         "VALUES ('d-live', %s, 'https://github.com/o/r', 8080, 'Queued')", (pid,))
    return SimpleNamespace(env=env, redis=redis, pid=pid)


def _ticket(env):
    r = env.client.post("/ws-tickets")
    assert r.status_code == 200
    return r.json()["ticket"]


def _closed_with(ws):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect) as e:
        ws.receive_text()
    return e.value.code


def test_status_socket_sends_the_current_state_then_updates_until_it_finishes(live):
    live.redis.published["shipzen:status:d-live"] = [
        json.dumps({"state": "Building"}), json.dumps({"state": "Running", "last_error": None}),
        json.dumps({"state": "Deploying"})]
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/status") as ws:
        ws.send_text(json.dumps({"ticket": _ticket(live.env)}))
        assert ws.receive_json() == {"state": "Queued", "last_error": None}
        assert ws.receive_json() == {"state": "Building"}
        assert ws.receive_json() == {"state": "Running", "last_error": None}
        assert _closed_with(ws) == 1000  # and nothing after a final state
    assert live.redis.pubsubs[0].closed
    assert not _find("_ws_open")


@pytest.mark.parametrize("state", ["Running", "Failed", "Superseded"])
def test_status_socket_for_a_finished_deployment_sends_its_state_and_closes(live, state):
    _sql("UPDATE deployments SET state = %s WHERE deployment_id = 'd-live'", (state,))
    live.redis.published["shipzen:status:d-live"] = [json.dumps({"state": "Building"})]  # never read
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/status") as ws:
        ws.send_text(json.dumps({"ticket": _ticket(live.env)}))
        assert ws.receive_json()["state"] == state
        assert _closed_with(ws) == 1000
    assert live.redis.pubsubs[0].closed
    assert not _find("_ws_open")


def test_logs_socket_forwards_each_line(live):
    live.redis.published["shipzen:logs:d-live"] = ["Step 1/2", "Step 2/2"]
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/logs") as ws:
        ws.send_text(json.dumps({"ticket": _ticket(live.env)}))
        assert [ws.receive_text(), ws.receive_text()] == ["Step 1/2", "Step 2/2"]
    assert live.redis.pubsubs[0].closed


def _entry(n, line):
    return json.dumps({"n": n, "line": line})


def test_logs_socket_sends_the_build_so_far_then_new_lines_once(live):
    live.redis.kv["shipzen:logbuf:d-live"] = [_entry(1, "Cloning"), _entry(2, "Step 1/2")]
    # Line 2 was published after the socket subscribed and is also kept: sent once.
    live.redis.published["shipzen:logs:d-live"] = [_entry(2, "Step 1/2"), _entry(3, "Step 2/2"), "old worker line"]
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/logs") as ws:
        ws.send_text(json.dumps({"ticket": _ticket(live.env)}))
        assert [ws.receive_text() for _ in range(4)] == ["Cloning", "Step 1/2", "Step 2/2", "old worker line"]


def test_log_stream_sends_the_build_so_far_then_new_lines_once(live):
    class _Polling(_FakePubSub):
        async def get_message(self, ignore_subscribe_messages=True, timeout=1.0):
            queued = self.redis.published.get("shipzen:logs:d-live", [])
            if queued:
                return {"type": "message", "data": queued.pop(0)}
            live.env.stubs.set("time", SimpleNamespace(time=lambda: float("inf")))  # end the stream
            return None
    live.redis.pubsub = lambda: _Polling(live.redis)
    live.redis.kv["shipzen:logbuf:d-live"] = [_entry(1, "Cloning")]
    live.redis.published["shipzen:logs:d-live"] = [_entry(1, "Cloning"), _entry(2, "Step 1/2")]
    r = live.env.client.get(f"/projects/{live.pid}/deployments/d-live/logs/stream")
    assert r.status_code == 200
    assert r.text == "data: Cloning\n\ndata: Step 1/2\n\n"


def test_a_socket_ticket_works_once(live):
    ticket = _ticket(live.env)
    live.redis.published["shipzen:logs:d-live"] = ["line"]
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/logs") as ws:
        ws.send_text(json.dumps({"ticket": ticket}))
        assert ws.receive_text() == "line"
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/logs") as ws:
        ws.send_text(json.dumps({"ticket": ticket}))
        assert _closed_with(ws) == 1008


@pytest.mark.parametrize("first_message", ["not json", "[]", '{"ticket": "made-up"}', "{}"])
def test_a_socket_without_a_valid_ticket_is_refused(live, first_message):
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/status") as ws:
        ws.send_text(first_message)
        assert _closed_with(ws) == 1008
    assert not live.redis.pubsubs


def test_a_socket_for_someone_elses_project_or_a_missing_deployment_is_refused(live):
    live.env.as_user("stranger")
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/logs") as ws:
        ws.send_text(json.dumps({"ticket": _ticket(live.env)}))
        assert _closed_with(ws) == 1008
    live.env.as_user("viewer")  # members can watch
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/nope/logs") as ws:
        ws.send_text(json.dumps({"ticket": _ticket(live.env)}))
        assert _closed_with(ws) == 1008
    assert not live.redis.pubsubs


def test_a_user_with_too_many_sockets_is_asked_to_try_later(live):
    live.env.stubs.set("WS_MAX_PER_USER", 0)
    with live.env.client.websocket_connect(f"/ws/projects/{live.pid}/deployments/d-live/logs") as ws:
        ws.send_text(json.dumps({"ticket": _ticket(live.env)}))
        assert _closed_with(ws) == 1013


class _FakeBlob:
    def __init__(self, data):
        self.data = data

    def exists(self):
        return self.data is not None

    def open(self, mode):
        import io
        return io.BytesIO(self.data)


def test_builds_are_listed_and_their_stored_log_is_served(live):
    blobs = {"logs/d-live/build.log": b"--- kaniko ---\nStep 1/2\n"}
    gcs = MagicMock()
    gcs.bucket.return_value.blob.side_effect = lambda key: _FakeBlob(blobs.get(key))
    live.env.stubs.set("_gcs_client", gcs)
    _sql("INSERT INTO builds (build_id, deployment_id, gcs_log_uri, status) VALUES "
         "('b-1aaaaaaa', 'd-live', 'gs://bucket/logs/d-live/build.log', 'Failed'), "
         "('b-2aaaaaaa', 'd-live', 'gs://bucket/logs/d-live/missing.log', 'Failed'), "
         "('b-3aaaaaaa', 'd-live', 'https://elsewhere/log', 'Failed')")
    base = f"/projects/{live.pid}/deployments/d-live/builds"

    r = live.env.client.get(base)
    assert r.status_code == 200
    assert {b["build_id"] for b in r.json()} == {"b-1aaaaaaa", "b-2aaaaaaa", "b-3aaaaaaa"}

    r = live.env.client.get(f"{base}/b-1aaaaaaa/logs")
    assert r.status_code == 200 and r.text == "--- kaniko ---\nStep 1/2\n"
    assert "build-b-1aaaaa.log" in r.headers["content-disposition"]
    gcs.bucket.assert_called_with("bucket")

    assert live.env.client.get(f"{base}/b-2aaaaaaa/logs").status_code == 404
    assert live.env.client.get(f"{base}/b-3aaaaaaa/logs").status_code == 400
    assert live.env.client.get(f"{base}/nope/logs").status_code == 404

    live.env.as_user("stranger")
    assert live.env.client.get(f"{base}/b-1aaaaaaa/logs").status_code in (403, 404)


def test_build_records_go_when_their_stored_log_has_expired(live):
    _sql("INSERT INTO builds (build_id, deployment_id, gcs_log_uri, status, started_at) VALUES "
         "('b-old', 'd-live', 'gs://bucket/old.log', 'Failed', NOW() - INTERVAL '31 days'), "
         "('b-new', 'd-live', 'gs://bucket/new.log', 'Success', NOW() - INTERVAL '29 days')")
    assert api._forget_expired_build_logs_once() == 1
    assert _sql("SELECT build_id FROM builds") == [("b-new",)]


def test_the_project_counts_every_deployment_and_the_list_pages_through_them(env):
    pid = _make_project(env)
    states = ["Running"] * 3 + ["Failed"] * 20 + ["Building", "Superseded"]
    for i, state in enumerate(states):
        _sql("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state, updated_at) "
             "VALUES (%s, %s, 'https://github.com/o/r', 8080, %s, NOW() - make_interval(mins => %s))",
             (f"dep-{i:02d}", pid, state, i))
    env.as_user("viewer")
    counts = env.client.get(f"/projects/{pid}").json()["deployment_counts"]
    assert counts == {"total": 25, "running": 3, "failed": 20, "active": 1}

    # The UI's "Older deployments" link: <updated_at>|<deployment_id> of the last row.
    first = env.client.get(f"/projects/{pid}/deployments").json()
    assert [d["deployment_id"] for d in first] == [f"dep-{i:02d}" for i in range(20)]
    last = first[-1]
    older = env.client.get(f"/projects/{pid}/deployments",
                           params={"cursor": f"{last['updated_at']}|{last['deployment_id']}"}).json()
    assert [d["deployment_id"] for d in older] == [f"dep-{i:02d}" for i in range(20, 25)]


def test_the_project_list_shows_the_state_of_each_projects_newest_deployment(env):
    """A Ready project only means its namespace exists; lists show whether the app is up."""
    pid = _make_project(env)
    quiet = _make_project(env, name="Quiet", namespace="quiet-ns")
    rows = [("old", "Running", "production", 30), ("new", "Failed", "production", 10),
            ("pr", "Running", "preview", 1)]  # a preview is never the app's state
    for dep_id, state, kind, mins in rows:
        _sql("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state, kind, created_at) "
             "VALUES (%s, %s, 'https://github.com/o/r', 8080, %s, %s, NOW() - make_interval(mins => %s))",
             (dep_id, pid, state, kind, mins))
    for role in ("viewer", "admin"):  # members and admins are listed by different queries
        env.as_user(role)
        listed = {p["id"]: p for p in env.client.get("/projects").json()}
        assert listed[pid]["latest_deployment_state"] == "Failed", role
        assert listed[pid]["latest_deployment_at"], role
        assert listed[quiet]["latest_deployment_state"] is None, role


def test_project_activity_says_who_did_what_newest_first(env):
    pid = _make_project(env)
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/env", json={"key": "PORT_NAME", "value": "x"}).status_code == 200
    _sql("INSERT INTO audit_logs (project_id, user_id, action, resource_type, resource_id, details) "
         "VALUES (%s, 'webhook', 'WEBHOOK_DEPLOY', 'deployment', 'd1', '{}')", (pid,))
    env.as_user("owner")
    entries = env.client.get(f"/projects/{pid}/audit", params={"limit": 3}).json()
    assert [(e["action"], e["user_email"]) for e in entries] == [
        ("WEBHOOK_DEPLOY", None), ("UPDATE_ENV", "editor@example.com"), ("CREATE", "owner@example.com")]
    assert entries[1]["details"] == {"key": "PORT_NAME"}  # the name, never the value


def test_member_changes_are_in_the_activity_and_only_owners_see_emails(env):
    """Only owners and admins may list members, so only they see other people's emails."""
    pid = _make_project(env)
    env.as_user("owner")
    assert env.client.post(f"/projects/{pid}/members", json={"email": "stranger@example.com", "role": "viewer"}).status_code == 201
    assert env.client.delete(f"/projects/{pid}/members/stranger").status_code == 200
    entries = env.client.get(f"/projects/{pid}/audit").json()
    assert [(e["action"], e["details"]) for e in entries[:2]] == [
        ("REMOVE_MEMBER", {"email": "stranger@example.com", "role": "viewer"}),
        ("ADD_MEMBER", {"email": "stranger@example.com", "role": "viewer"})]

    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/env", json={"key": "A", "value": "x"}).status_code == 200
    seen = env.client.get(f"/projects/{pid}/audit").json()
    assert [(e["action"], e["user_email"]) for e in seen[:3]] == [
        ("UPDATE_ENV", "editor@example.com"), ("REMOVE_MEMBER", None), ("ADD_MEMBER", None)]
    assert seen[1]["details"] == {"role": "viewer"}


def test_an_earlier_release_on_standby_is_not_counted_as_running(env):
    pid = _make_project(env)
    for dep, replicas in (("dep-live", 2), ("dep-standby", 0)):
        _sql("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state, replicas) "
             "VALUES (%s, %s, 'https://github.com/o/r', 8080, 'Running', %s)", (dep, pid, replicas))
    env.as_user("viewer")
    counts = env.client.get(f"/projects/{pid}").json()["deployment_counts"]
    assert counts["total"] == 2 and counts["running"] == 1


def test_the_admin_summary_counts_the_whole_platform(env):
    pid = _make_project(env)
    for i in range(60):
        _sql("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state, replicas) "
             "VALUES (%s, %s, 'https://github.com/o/r', 8080, %s, %s)",
             (f"dep-{i:02d}", pid, "Running" if i < 2 else "Failed", 1 if i == 0 else 0))
    env.as_user("owner")
    assert env.client.get("/admin/summary").status_code == 403
    env.as_user("admin")
    summary = env.client.get("/admin/summary").json()
    users = _sql("SELECT COUNT(*) FROM users")[0][0]
    assert summary == {"projects": 1, "deployments": 60, "running": 1, "users": users}


def test_the_project_list_pages_with_offset(env):
    for i in range(3):
        _make_project(env, f"proj-{i}", f"proj-{i}-ns")
    env.as_user("owner")
    first = env.client.get("/projects?limit=2&offset=0").json()
    second = env.client.get("/projects?limit=2&offset=2").json()
    assert len(first) == 2 and len(second) == 1
    assert not {p["id"] for p in first} & {p["id"] for p in second}


def test_rollback_target_skips_releases_with_the_live_image(env):
    pid = _make_project(env)
    _sql("""INSERT INTO deployments (deployment_id, project_id, repo_url, image_uri, replicas, port, state, created_at)
            VALUES ('same', %s, 'https://github.com/o/r', 'img:live', 0, 8080, 'Running', NOW() - INTERVAL '1 hour'),
                   ('live', %s, 'https://github.com/o/r', 'img:live', 1, 8080, 'Running', NOW())""", (pid, pid))
    env.as_user("owner")
    # A redeploy of the same image is no rollback target, so the button should not show.
    assert env.client.get(f"/projects/{pid}/rollback").status_code == 404
    assert env.client.post(f"/projects/{pid}/rollback").status_code == 409


def test_the_activity_across_projects_hides_member_emails_from_non_owners(env):
    """/audit follows the project activity's rule: only the owner sees who was added."""
    pid = _make_project(env)
    env.as_user("owner")
    assert env.client.post(f"/projects/{pid}/members", json={"email": "stranger@example.com", "role": "viewer"}).status_code == 201
    mine = env.client.get("/audit").json()
    assert mine[0]["action"] == "ADD_MEMBER"
    assert mine[0]["details"] == {"email": "stranger@example.com", "role": "viewer"}
    assert "project_owner_id" not in mine[0]

    env.as_user("editor")
    seen = env.client.get("/audit").json()
    assert seen[0]["action"] == "ADD_MEMBER" and seen[0]["details"] == {"role": "viewer"}
    assert "project_owner_id" not in seen[0]

    env.as_user("admin")
    assert env.client.get("/audit").json()[0]["details"]["email"] == "stranger@example.com"


def test_the_activity_across_projects_names_people_like_the_project_activity(env):
    pid = _make_project(env)
    env.as_user("editor")
    assert env.client.put(f"/projects/{pid}/env", json={"key": "A", "value": "x"}).status_code == 200
    who = {e["action"]: e["user_email"] for e in env.client.get("/audit").json()}
    assert who == {"UPDATE_ENV": "editor@example.com", "CREATE": None}  # their own, not the owner's
    env.as_user("owner")
    who = {e["action"]: e["user_email"] for e in env.client.get("/audit").json()}
    assert who == {"UPDATE_ENV": "editor@example.com", "CREATE": "owner@example.com"}
