"""worker.process_message: from a queue message to a build Job.

The clone is real (a small git repository made in a temp folder), so builder
detection, shipzen.yaml overrides and package.json handling run as they do in
production. Kubernetes, the registry secret, the database and monitor_job are
stubbed.
"""
import contextlib
import json
import pathlib
import subprocess
import types
from unittest.mock import MagicMock, patch

import pytest

from _component import load

IMAGE = "us-central1-docker.pkg.dev/proj/shipzen-builds/app:abc123"
MESSAGE_ID = "1700000000000-0"


@pytest.fixture
def worker():
    return load("worker")


def make_repo(path, files, branch="main"):
    """A git repository with one commit holding `files` ({relative path: text})."""
    path.mkdir()
    for rel, text in files.items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(git[:3] + ["init", "-q", "-b", branch], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "first"], check=True)
    return str(path)


class Env:
    """Stubs for one process_message call; inspect the attributes afterwards."""

    def __init__(self, worker, *, deployment=None, deleted=False, bound=None, retry=None):
        self.worker = worker
        self.deployment = {"deployment_id": "dep-12345678", "project_id": "p1", "state": "Queued",
                           **(deployment or {})} if deployment is not False else None
        self.deleted = deleted
        self.bound = bound
        self.retry = retry
        self.queue = MagicMock()
        self.state = MagicMock()
        self.state.get_deployment.return_value = self.deployment
        self.core = MagicMock()
        self.jobs = []
        self.monitored = []
        self.notes = []
        self.sql = []
        self.overrides = None

    def _db(self):
        cur = MagicMock()
        cur.execute.side_effect = lambda sql, params=None: self.sql.append((sql, params))
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur

        @contextlib.contextmanager
        def get():
            yield conn
        return get

    def _monitor(self, job_name, *args, **kwargs):
        self.monitored.append((job_name, kwargs.get("allow_retry")))
        return self.retry if len(self.monitored) == 1 else None

    def run(self, data):
        w = self.worker
        real_dockerfile = w.DockerfileBuilder.generate_job_manifest
        real_buildpacks = w.BuildpacksBuilder.generate_job_manifest
        env = self

        def spy(real):
            def generate(self_, deployment_id, repo_url, branch, image_uri, overrides):
                env.overrides = dict(overrides)
                env.builder = type(self_).__name__
                return real(self_, deployment_id, repo_url, branch, image_uri, overrides)
            return generate

        with patch.object(w, "core_v1", self.core), \
                patch.object(w, "project_is_deleted", return_value=self.deleted), \
                patch.object(w, "bound_repo_mismatch", return_value=self.bound), \
                patch.object(w, "record_commit"), \
                patch.object(w, "create_registry_secret", return_value="registry-dep-1234"), \
                patch.object(w, "create_build_job", side_effect=self.jobs.append), \
                patch.object(w, "monitor_job", side_effect=self._monitor), \
                patch.object(w, "add_note", side_effect=lambda d, n: self.notes.append(n)), \
                patch.object(w, "get_db_connection", self._db()), \
                patch.object(w.DockerfileBuilder, "generate_job_manifest", spy(real_dockerfile)), \
                patch.object(w.BuildpacksBuilder, "generate_job_manifest", spy(real_buildpacks)):
            w.process_message(self.queue, self.state, MESSAGE_ID, data)

    def failed_with(self):
        calls = [c.args for c in self.state.update_state.call_args_list if c.args[1] == "Failed"]
        return calls[-1][2] if calls else None


def message(repo, **extra):
    return {"deployment_id": "dep-12345678", "repo_url": repo, "branch": "main",
            "image_name": IMAGE, **extra}


# ── Messages that never reach a build ────────────────────────────────────────

def test_an_incomplete_message_fails_the_deployment_and_goes_to_the_dlq(worker):
    env = Env(worker)
    env.run({"deployment_id": "dep-12345678", "repo_url": "https://github.com/o/r"})
    assert "incomplete" in env.failed_with()
    env.queue.add_to_dlq.assert_called_once()
    assert env.jobs == []


def test_a_bad_branch_name_fails_without_cloning(worker):
    env = Env(worker)
    env.run(message("https://github.com/o/r", branch="main; rm -rf /"))
    assert "branch name" in env.failed_with()
    env.queue.add_to_dlq.assert_called_once()
    assert env.jobs == []


@pytest.mark.parametrize("state", ["Deploying", "Running"])
def test_a_redelivered_message_for_a_deployment_past_building_is_acked(worker, state):
    env = Env(worker, deployment={"state": state})
    env.run(message("https://github.com/o/r"))
    env.queue.ack_message.assert_called_once_with(MESSAGE_ID)
    env.state.update_state.assert_not_called()
    assert env.jobs == []


def test_a_deployment_cancelled_while_queued_is_not_built(worker):
    env = Env(worker, deployment={"state": "Failed", "last_error": "Cancelled by user"})
    env.run(message("https://github.com/o/r"))
    env.queue.ack_message.assert_called_once_with(MESSAGE_ID)
    env.state.update_state.assert_not_called()
    assert env.jobs == []


@pytest.mark.parametrize("deployment, deleted", [(False, False), (None, True)])
def test_a_deleted_project_is_skipped(worker, deployment, deleted):
    env = Env(worker, deployment=deployment, deleted=deleted)
    env.run(message("https://github.com/o/r"))
    env.queue.ack_message.assert_called_once_with(MESSAGE_ID)
    env.state.update_state.assert_not_called()
    assert env.jobs == []


def test_a_rollback_skips_the_build(worker):
    env = Env(worker)
    env.run(message("https://github.com/o/r", is_rollback="true"))
    env.state.update_state.assert_called_once_with("dep-12345678", "Deploying")
    env.queue.ack_message.assert_called_once_with(MESSAGE_ID)
    assert env.jobs == []


# ── Builds ───────────────────────────────────────────────────────────────────

def test_a_repo_with_a_dockerfile_builds_with_kaniko_and_cleans_up(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {"Dockerfile": "FROM scratch\n", "README.md": "hi"})
    env = Env(worker)
    env.run(message(repo))
    assert env.builder == "DockerfileBuilder"
    assert len(env.jobs) == 1 and env.monitored == [(env.jobs[0]["metadata"]["name"], False)]
    assert env.overrides["registry_secret_name"] == "registry-dep-1234"
    env.queue.ack_message.assert_called_once_with(MESSAGE_ID)
    assert env.failed_with() is None
    # The workspace and the build secret are gone afterwards.
    assert not pathlib.Path("/tmp/workspace_dep-12345678").exists()
    env.core.delete_namespaced_secret.assert_called_once_with(name="registry-dep-1234", namespace="shipzen-build")


def test_a_spa_without_a_start_script_gets_a_static_server(worker, tmp_path):
    pkg = {"scripts": {"build": "vite build"}, "devDependencies": {"vite": "^5"}}
    repo = make_repo(tmp_path / "repo", {"package.json": json.dumps(pkg)})
    env = Env(worker)
    env.run(message(repo))
    assert env.builder == "BuildpacksBuilder"
    assert env.overrides["inject_server_js"] is True
    assert env.overrides["bp_node_run_scripts"] == "build"
    assert env.monitored[0][1] is True  # buildpacks builds may retry once with a known fix


def test_a_plain_static_site_gets_a_static_server(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {"index.html": "<h1>hi</h1>", "privacy.html": "p"})
    env = Env(worker)
    env.run(message(repo))
    assert env.builder == "BuildpacksBuilder"
    assert env.overrides["inject_server_js"] is True


def test_an_app_with_an_index_html_is_not_a_static_site(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {"index.html": "<h1>hi</h1>", "requirements.txt": "flask\n", "app.py": ""})
    env = Env(worker)
    env.run(message(repo))
    assert env.builder == "BuildpacksBuilder"
    assert "inject_server_js" not in env.overrides


def test_shipzen_yaml_sets_the_port_and_health_check(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {
        "Dockerfile": "FROM scratch\n",
        "shipzen.yaml": "port: 3000\nhealth_check_path: /healthz\n",
    })
    env = Env(worker)
    env.run(message(repo))
    assert any("SET port = %s, health_check_path = %s" in sql and params == (3000, "/healthz", "dep-12345678")
               for sql, params in env.sql)
    assert env.failed_with() is None


def test_the_build_folder_chosen_on_the_deploy_page_is_used(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {"web/Dockerfile": "FROM scratch\n", "README.md": "monorepo"})
    env = Env(worker, deployment={"build_context": "web"})
    env.run(message(repo))
    assert env.builder == "DockerfileBuilder"
    assert env.overrides["buildContext"] == "web"


def test_a_known_failure_is_retried_once_with_its_fix(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {"package.json": json.dumps({"scripts": {"start": "node ."}})})
    retry = types.SimpleNamespace(code="node_memory", retry_note="more memory for the build",
                                  retry_env={"NODE_OPTIONS": "--max-old-space-size=2048"})
    env = Env(worker, retry=retry)
    env.run(message(repo))
    first, second = (j["metadata"]["name"] for j in env.jobs)
    assert second == f"{first}-fix"
    assert env.overrides["build_env"]["NODE_OPTIONS"] == "--max-old-space-size=2048"
    assert env.notes == [{"type": "auto_fix", "code": "node_memory",
                          "message": "Automatic fix: more memory for the build."}]
    env.queue.ack_message.assert_called_once_with(MESSAGE_ID)


# ── Failures ─────────────────────────────────────────────────────────────────

def test_a_missing_branch_says_what_to_check(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {"Dockerfile": "FROM scratch\n"})
    env = Env(worker)
    env.run(message(repo, branch="nope"))
    assert env.failed_with().startswith(f"Could not clone {repo} (branch 'nope')")
    env.queue.add_to_dlq.assert_called_once()
    assert env.jobs == []
    env.core.delete_namespaced_secret.assert_not_called()


def test_a_project_bound_to_another_repository_refuses_to_build(worker, tmp_path):
    repo = make_repo(tmp_path / "repo", {"Dockerfile": "FROM scratch\n"})
    env = Env(worker, bound="o/other")
    env.run(message(repo))
    assert env.failed_with() == f"This project deploys o/other; it can't build {repo}."
    assert env.jobs == []
