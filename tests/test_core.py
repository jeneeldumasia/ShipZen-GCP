import pytest
from unittest.mock import patch, MagicMock, AsyncMock
import os
import threading
import psycopg2

from _docker import is_docker_running

pytestmark = pytest.mark.skipif(not is_docker_running(), reason="Docker daemon is not running")

# Set test environment variables BEFORE importing application code
os.environ["STREAM_NAME"] = "test_stream"
os.environ["CONSUMER_GROUP"] = "test_group"

# postgres_container / redis_container are session fixtures in conftest.py.

@pytest.fixture(autouse=True)
def setup_db(postgres_container):
    # Truncate tables before each test to ensure a clean state.
    # Env vars live in GCP Secret Manager, not in a table: truncate the tables
    # that exist.
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    with conn.cursor() as cur:
        # Disable the append-only trigger on audit_logs so we can clean it up.
        cur.execute("ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_append_only;")
        cur.execute(
            "TRUNCATE TABLE audit_logs, outbox_events, builds, deployments, "
            "project_members, projects, users RESTART IDENTITY CASCADE;"
        )
        cur.execute("ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_append_only;")
    conn.close()

# --- 1. Deployment State Machine Transitions ---
def test_deployment_state_machine(postgres_container):
    from worker.state_machine import StateMachine, DeploymentState
    
    # Setup test data
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("INSERT INTO users (id, email, role) VALUES ('user1', 'test@test.com', 'admin')")
        cur.execute("INSERT INTO projects (id, owner_id, name, namespace) VALUES ('proj1', 'user1', 'p1', 'ns1')")
        cur.execute("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state) VALUES ('dep1', 'proj1', 'http://repo', 80, 'Queued')")
    conn.close()

    sm = StateMachine()
    
    # Test Queued -> Deploying
    sm.update_state('dep1', DeploymentState.DEPLOYING)
    deployment = sm.get_deployment('dep1')
    assert deployment["state"] == DeploymentState.DEPLOYING
    
    # Test Deploying -> Running
    sm.update_state('dep1', DeploymentState.RUNNING)
    deployment = sm.get_deployment('dep1')
    assert deployment["state"] == DeploymentState.RUNNING

# --- 2. Rollback Flow End-to-End ---
def test_rollback_skips_build(redis_container, postgres_container):
    # Load worker/main.py with its own sibling modules (metrics, config, ...);
    # a plain package import picked up the controller's same-named modules.
    from _component import load
    worker = load("worker")
    process_message = worker.process_message

    # Setup test data
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("INSERT INTO users (id, email, role) VALUES ('user1', 'test@test.com', 'admin') ON CONFLICT DO NOTHING")
        cur.execute("INSERT INTO projects (id, owner_id, name, namespace) VALUES ('proj2', 'user1', 'p2', 'ns2')")
        cur.execute("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state) VALUES ('dep2', 'proj2', 'http://repo', 80, 'Queued')")
    conn.close()

    payload = {
        "deployment_id": "dep2",
        "repo_url": "http://repo",
        "is_rollback": "true",
        "image_name": "us-central1-docker.pkg.dev/p/shipzen-builds/app:abc123"
    }
    
    mock_queue = MagicMock()
    
    sm = worker.StateMachine()
    sm._redis = MagicMock()  # status pub/sub isn't under test

    # The actual regression guard: ensure subprocess.run (used for git clone and crane) is NOT called!
    with patch.object(worker.subprocess, "run") as mock_sub:
        process_message(mock_queue, sm, "msg-123", payload)
        mock_sub.assert_not_called()
        
    deployment = sm.get_deployment('dep2')
    # Rollback should skip BUILD and immediately go to DEPLOYING
    assert deployment["state"] == "Deploying"

@pytest.mark.parametrize("project_state", ["gone", "deleting"])
def test_deploy_of_a_deleted_project_is_skipped(redis_container, postgres_container, project_state):
    """A queued deploy whose project was deleted is acked without cloning or building."""
    from _component import load
    worker = load("worker")

    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("INSERT INTO users (id, email, role) VALUES ('user1', 'test@test.com', 'admin') ON CONFLICT DO NOTHING")
        cur.execute("INSERT INTO projects (id, owner_id, name, namespace) VALUES ('proj9', 'user1', 'p9', 'ns9')")
        cur.execute("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state) "
                    "VALUES ('dep9', 'proj9', 'https://github.com/o/r', 80, 'Queued')")
        if project_state == "gone":
            cur.execute("DELETE FROM projects WHERE id = 'proj9'")  # cascades to the deployment
        else:
            cur.execute("UPDATE projects SET status = 'Terminating', deleted_at = NOW() WHERE id = 'proj9'")
    conn.close()

    payload = {"deployment_id": "dep9", "repo_url": "https://github.com/o/r", "project_id": "proj9",
               "image_name": "us-central1-docker.pkg.dev/p/shipzen-builds/app:abc123"}
    queue = MagicMock()
    sm = worker.StateMachine()
    sm._redis = MagicMock()

    with patch.object(worker.subprocess, "run") as run, \
            patch.object(worker, "get_github_app_token") as token:
        worker.process_message(queue, sm, "msg-9", payload)
        run.assert_not_called()
        token.assert_not_called()

    queue.ack_message.assert_called_once_with("msg-9")
    queue.add_to_dlq.assert_not_called()
    if project_state == "deleting":
        assert sm.get_deployment("dep9")["state"] == "Queued"


# --- 3. Webhook Handler ---
@pytest.mark.asyncio
async def test_webhook_handler_hmac_rejection(postgres_container):
    from api.main import github_webhook
    from fastapi import Request, HTTPException
    
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("INSERT INTO users (id, email, role) VALUES ('user1', 'test@test.com', 'admin') ON CONFLICT DO NOTHING")
        cur.execute("INSERT INTO projects (id, owner_id, name, namespace, webhook_secret) VALUES ('proj3', 'user1', 'p3', 'ns3', 'mysecret')")
    conn.close()

    from starlette.datastructures import Headers
    mock_request = MagicMock(spec=Request)
    mock_request.headers = Headers({
        "x-github-event": "push",
        "x-hub-signature-256": "sha256=invalid_signature_here"
    })
    mock_request.body = AsyncMock(return_value=b'{"repository": {"clone_url": "http://repo"}}')
    
    with pytest.raises(HTTPException) as exc:
        await github_webhook(mock_request, "proj3")
    
    # Wait, actual handler raises 401 for invalid signature, test asserted 403
    assert exc.value.status_code == 401
    assert "Invalid signature" in exc.value.detail

# --- 4. get_or_create_user Concurrent Inserts ---
def test_get_or_create_user_concurrent(postgres_container):
    from api.database import get_or_create_user
    
    results = []
    
    def worker():
        try:
            user = get_or_create_user("concurrent_user_1", "concurrent@test.com")
            results.append(user)
        except Exception as e:
            results.append(e)

    # Spawn multiple threads to trigger a race condition (UniqueViolation)
    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # All threads should have received a valid user dict, no Exceptions!
    for res in results:
        assert isinstance(res, dict)
        assert res["id"] == "concurrent_user_1"

# --- 5. Env Var Endpoints (Secret ID uses project ID, not project name) ---
def test_env_var_secret_id_uses_project_id():
    """
    Regression guard: the Secrets Manager secret key must be built from the
    project UUID, not from the human-readable project name, so two projects
    named "My Project" don't collide.
    """
    from api.main import put_env_var, PutEnvVarRequest
    from api.auth import User

    mock_user = User(user_id="user1", role="admin")

    captured = {}

    def fake_access_secret_version(**kwargs):
        raise Exception("NotFound")

    def fake_create_secret(**kwargs):
        captured["secret_id"] = kwargs.get("request", {}).get("secret_id")
        return MagicMock()

    # put_env_var stores values through secret_store; patch the client there.
    # Unwrap the rate-limit decorator to reach the router module's globals.
    secret_store = put_env_var.__wrapped__.__globals__["save_env"].__globals__
    mock_sm = MagicMock()
    with patch.dict(secret_store, {"_sm_client": mock_sm}):
        mock_sm.access_secret_version.side_effect = fake_access_secret_version
        mock_sm.create_secret.side_effect = fake_create_secret
        mock_sm.add_secret_version.return_value = MagicMock()

        mock_project = {"id": "proj4", "namespace": "ns4", "name": "My Project"}
        from fastapi import Request
        mock_request = MagicMock(spec=Request)

        body = PutEnvVarRequest(key="MY_VAR", value="myval")
        put_env_var(mock_request, "proj4", body, mock_project, mock_user)

    # THE REGRESSION GUARD: secret path must contain the UUID, NOT the name
    assert captured.get("secret_id") == "shipzen-project-proj4", (
        f"Expected 'shipzen-project-proj4' but got {captured.get('secret_id')!r}"
    )

# --- 6. Analyze Repo Branch Validation ---
@pytest.mark.asyncio
async def test_analyze_repo_branch_validation():
    """Branch names with spaces / special chars must be rejected with HTTP 400."""
    from api.main import analyze_repo
    from api.auth import User
    from fastapi import HTTPException, Request

    mock_user = User(user_id="user1", role="admin")
    mock_request = MagicMock(spec=Request)

    class MockBody:
        repo_url = "https://github.com/test/test.git"
        branch = "invalid branch name with spaces!"

    with pytest.raises(HTTPException) as exc:
        await analyze_repo(mock_request, MockBody(), mock_user)

    assert exc.value.status_code == 400
    assert "Invalid branch name" in exc.value.detail


@pytest.mark.parametrize("payload, error", [
    ({"deployment_id": "dep11", "repo_url": "https://github.com/o/r"}, "incomplete"),
    ({"deployment_id": "dep11", "repo_url": "https://github.com/o/r", "branch": "main; rm -rf /",
      "image_name": "us-central1-docker.pkg.dev/p/shipzen-builds/app:abc"}, "branch name"),
])
def test_a_message_that_cant_be_built_fails_its_deployment(redis_container, postgres_container, payload, error):
    """Left Queued, it blocked the project's next deploys until the hourly sweep."""
    from _component import load
    worker = load("worker")

    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("INSERT INTO users (id, email, role) VALUES ('user1', 'test@test.com', 'admin') ON CONFLICT DO NOTHING")
        cur.execute("INSERT INTO projects (id, owner_id, name, namespace) VALUES ('proj11', 'user1', 'p11', 'ns11') "
                    "ON CONFLICT DO NOTHING")
        cur.execute("DELETE FROM deployments WHERE deployment_id = 'dep11'")
        cur.execute("INSERT INTO deployments (deployment_id, project_id, repo_url, port, state) "
                    "VALUES ('dep11', 'proj11', 'https://github.com/o/r', 80, 'Queued')")
    conn.close()

    queue = MagicMock()
    sm = worker.StateMachine()
    sm._redis = MagicMock()
    with patch.object(worker.subprocess, "run") as run:
        worker.process_message(queue, sm, "msg-11", payload)
        run.assert_not_called()

    queue.add_to_dlq.assert_called_once_with("msg-11", payload)
    dep = sm.get_deployment("dep11")
    assert dep["state"] == "Failed" and error in dep["last_error"]
