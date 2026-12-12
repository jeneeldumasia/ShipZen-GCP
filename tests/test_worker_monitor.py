"""worker.monitor_job: follows a build Job to the end and finishes the deployment.

Kubernetes, crane, Google auth and the database are stubbed, so these run
without a cluster. The clock is fake, so the polling loops finish at once.
"""
import contextlib
import json
import types
from unittest.mock import MagicMock, patch

import pytest
from kubernetes.client.rest import ApiException

from _component import load

DIGEST = "sha256:" + "a" * 64
IMAGE = "us-central1-docker.pkg.dev/proj/shipzen-builds/app:abc123"


@pytest.fixture
def worker():
    return load("worker")


class FakeClock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _container(name):
    return types.SimpleNamespace(name=name)


def _pod(digest_message=DIGEST):
    terminated = types.SimpleNamespace(message=digest_message)
    status = types.SimpleNamespace(name="kaniko", state=types.SimpleNamespace(terminated=terminated))
    return types.SimpleNamespace(
        spec=types.SimpleNamespace(init_containers=[_container("clone")], containers=[_container("kaniko")]),
        status=types.SimpleNamespace(container_statuses=[status]),
    )


def _job(succeeded=None, failed=None):
    return types.SimpleNamespace(status=types.SimpleNamespace(succeeded=succeeded, failed=failed))


class Env:
    """Stubs for one monitor_job call; inspect the attributes afterwards."""

    def __init__(self, worker, *, job, logs, pod=None, pods=("build-pod",), ports=None, copy_rc=0):
        self.worker = worker
        self.sql = []
        self.published = []
        self.clock = FakeClock()
        self.core = MagicMock()
        self.core.list_namespaced_pod.return_value = types.SimpleNamespace(
            items=[types.SimpleNamespace(metadata=types.SimpleNamespace(name=p)) for p in pods])
        self.core.read_namespaced_pod.return_value = pod or _pod()
        self.core.read_namespaced_pod_log.side_effect = lambda name, namespace, container, **kw: logs.get(container, "")
        self.batch = MagicMock()
        if isinstance(job, Exception):
            self.batch.read_namespaced_job.side_effect = job
        else:
            self.batch.read_namespaced_job.return_value = job
        self.ports = ports
        self.copy_rc = copy_rc
        self.commands = []
        self.kept = []
        self.seq = 0
        self.redis = MagicMock()
        self.redis.incrby.side_effect = self._incrby
        pipe = self.redis.pipeline.return_value
        pipe.publish.side_effect = lambda channel, entry: self.published.append(json.loads(entry)["line"])
        pipe.rpush.side_effect = lambda key, *entries: self.kept.extend(json.loads(e) for e in entries)
        self.state = MagicMock()
        self.record_build = MagicMock()
        self.add_note = MagicMock()

    def _incrby(self, key, amount):
        self.seq += amount
        return self.seq

    def _run(self, argv, **kwargs):
        self.commands.append(argv[:2])
        if argv[:2] == ["crane", "copy"]:
            return types.SimpleNamespace(returncode=self.copy_rc, stdout="", stderr="denied")
        if argv[:2] == ["crane", "config"]:
            config = {"config": {"ExposedPorts": {f"{p}/tcp": {} for p in self.ports or []}}}
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(config), stderr="")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def _db(self):
        cur = MagicMock()
        cur.execute.side_effect = lambda sql, params=None: self.sql.append((sql, params))
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur

        @contextlib.contextmanager
        def get():
            yield conn
        return get

    def run(self, **kwargs):
        w = self.worker
        creds = MagicMock(token="worker-token")
        with patch.object(w, "core_v1", self.core), patch.object(w, "batch_v1", self.batch), \
                patch.object(w, "_redis_client", self.redis), patch.object(w, "time", self.clock), \
                patch.object(w.subprocess, "run", side_effect=self._run), \
                patch.object(w.google.auth, "default", return_value=(creds, "proj")), \
                patch.object(w, "get_db_connection", self._db()), \
                patch.object(w, "record_build", self.record_build), patch.object(w, "add_note", self.add_note):
            return w.monitor_job("job-1", "dep-1", IMAGE, self.state, project_id="p1", **kwargs)

    def states(self):
        return [c.args[1] for c in self.state.update_state.call_args_list]


def test_a_successful_build_is_promoted_pinned_and_handed_to_deploying(worker):
    env = Env(worker, job=_job(succeeded=1), ports=[3000],
              logs={"clone": "Cloning into /workspace\n", "kaniko": "Step 1/3\nPushing image\n"})
    env.run()

    assert env.states() == [worker.DeploymentState.BUILDING, "Deploying"]
    env.record_build.assert_called_once_with("dep-1", "logs/dep-1/build.log", "Success")
    # The image is copied out of staging by digest, and the deployment pinned to it.
    assert ["crane", "copy"] in env.commands
    assert ("UPDATE deployments SET image_digest = %s WHERE deployment_id = %s;", (DIGEST, "dep-1")) in env.sql
    assert ("UPDATE deployments SET port = %s WHERE deployment_id = %s;", (3000, "dep-1")) in env.sql
    # Every container's log goes out live, each under its own heading.
    assert env.published == ["── clone ──", "Cloning into /workspace", "── kaniko ──", "Step 1/3", "Pushing image"]
    # ...and is kept, numbered, for pages opened halfway through.
    assert [e["n"] for e in env.kept] == [1, 2, 3, 4, 5]
    assert [e["line"] for e in env.kept] == env.published
    env.batch.delete_namespaced_job.assert_called_once()


def test_a_build_without_exposed_ports_keeps_the_port_it_has(worker):
    env = Env(worker, job=_job(succeeded=1), ports=[], logs={"kaniko": "done\n"})
    env.run()
    assert env.states()[-1] == "Deploying"
    assert not [sql for sql, _ in env.sql if "SET port" in sql]


def test_a_build_that_reports_no_digest_fails_the_deployment(worker):
    env = Env(worker, job=_job(succeeded=1), pod=_pod(digest_message="not-a-digest"), logs={})
    env.run()
    assert env.states()[-1] == "Failed"
    assert "didn't report the digest" in env.state.update_state.call_args.args[2]
    assert ["crane", "copy"] not in env.commands
    env.record_build.assert_called_once_with("dep-1", "logs/dep-1/build.log", "Failed")


def test_a_failed_copy_out_of_staging_fails_the_deployment(worker):
    env = Env(worker, job=_job(succeeded=1), copy_rc=1, logs={})
    env.run()
    assert env.states()[-1] == "Failed"
    assert "Copying the built image failed" in env.state.update_state.call_args.args[2]
    assert not [sql for sql, _ in env.sql if "image_digest" in sql]


def test_a_failed_build_explains_what_went_wrong(worker):
    log = "npm ERR! code E404\nnpm ERR! 404 Not Found - GET https://registry.npmjs.org/nope\n"
    env = Env(worker, job=_job(failed=1), logs={"kaniko": log})
    result = env.run()

    assert result is None
    assert env.states()[-1] == "Failed"
    error = env.state.update_state.call_args.args[2]
    assert error.startswith("A dependency couldn't be found")
    assert "Last build output:" in error
    note = env.add_note.call_args.args[1]
    assert note["code"] == "dependency_resolution"
    env.record_build.assert_called_once_with("dep-1", "logs/dep-1/build.log", "Failed")


def test_a_failure_with_a_known_fix_is_handed_back_for_one_retry(worker):
    log = "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory\n"
    env = Env(worker, job=_job(failed=1), logs={"kaniko": log})
    result = env.run(allow_retry=True)

    assert result is not None and result.code == "node_heap"
    assert "Failed" not in env.states()  # the caller retries with result.retry_env


def test_a_failed_build_with_no_log_still_says_the_build_failed(worker):
    env = Env(worker, job=_job(failed=1), logs={})
    env.run()
    assert env.state.update_state.call_args.args[1:] == ("Failed", "Build step failed.")


def test_a_job_that_disappears_counts_as_failed(worker):
    env = Env(worker, job=ApiException(status=404), logs={})
    env.run()
    assert env.states()[-1] == "Failed"


def test_a_pod_that_never_starts_fails_after_five_minutes(worker):
    env = Env(worker, job=_job(succeeded=1), pods=(), logs={})
    env.run()
    assert env.clock.now - 1_000_000.0 >= 300
    assert env.state.update_state.call_args.args[1:] == ("Failed", "Timed out waiting for Pod to be created")
    env.batch.delete_namespaced_job.assert_called_once()


def test_a_build_that_never_finishes_stops_after_an_hour(worker):
    env = Env(worker, job=_job(), logs={})
    env.run()
    assert env.clock.now - 1_000_000.0 >= 3600
    assert env.states()[-1] == "Failed"


def test_credentials_in_build_output_are_redacted_before_they_go_out(worker):
    env = Env(worker, job=_job(failed=1),
              logs={"kaniko": "cloning https://user:ghp_" + "x" * 36 + "@github.com/o/r\n"})
    env.run()
    assert env.published and all("ghp_" not in line for line in env.published)
    assert env.kept and all("ghp_" not in e["line"] for e in env.kept)


def test_a_cancelled_build_is_stopped_and_left_cancelled(worker):
    """The API can't delete build Jobs, so the worker watches for Cancel itself."""
    log = "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory\n"
    env = Env(worker, job=_job(), logs={"kaniko": log})   # still running
    env.state.get_deployment.return_value = {"state": "Failed", "last_error": "Cancelled by user"}
    result = env.run(allow_retry=True)

    assert result is None                       # no automatic-fix retry either
    assert env.states() == [worker.DeploymentState.BUILDING]   # nothing after: it stays cancelled
    assert ["crane", "copy"] not in env.commands
    env.record_build.assert_called_once_with("dep-1", "logs/dep-1/build.log", "Failed")
    env.batch.delete_namespaced_job.assert_called_once()
    env.batch.read_namespaced_job.assert_not_called()


def test_a_running_build_keeps_going_when_not_cancelled(worker):
    env = Env(worker, job=_job(succeeded=1), logs={"kaniko": "done\n"})
    env.state.get_deployment.return_value = {"state": "Building"}
    env.run()
    assert env.states()[-1] == "Deploying"
