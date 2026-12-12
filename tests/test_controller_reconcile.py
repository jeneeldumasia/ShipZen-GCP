"""controller.reconcile_deployments: what one sweep does for each release.

The sweep compares the database with what Kubernetes runs, re-renders
releases that are missing or have drifted, marks releases Running or Failed
from their pods, and removes what no release owns any more.
"""
import datetime
import logging
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import pytest

from _component import ROOT, load

controller = load("controller")

NOW = datetime.datetime.now(datetime.timezone.utc)
DIGEST = "sha256:" + "a" * 64


def row(d_id, state="Running", replicas=1, image="reg/app:1", digest=None, minutes_ago=0, **extra):
    return {"deployment_id": d_id, "state": state, "replicas": replicas, "image_uri": image,
            "image_digest": digest, "port": 8080, "health_check_path": "/",
            "updated_at": NOW - datetime.timedelta(minutes=minutes_ago), **extra}


class Sweep:
    """One project, its database rows and its Kubernetes objects; run() is one sweep."""

    def __init__(self, rows, live=None):
        self.project = NS(id="p1", namespace="ns", name="My App", instance_size="small",
                          min_instances=1, max_instances=1, live_deployment_id=live)
        self.rows = rows
        self.k8s = {}
        self.svcs, self.routes, self.secrets = set(), set(), set()
        self.cur = MagicMock()
        self.cur.fetchall.side_effect = lambda: [dict(r) for r in self.rows]
        self.commits = MagicMock()
        self.notify = MagicMock()
        self.announce = MagicMock()
        self.redis = MagicMock()
        self.core = MagicMock()
        self.custom = MagicMock()

    def running_in_k8s(self, d_id, ready=1, image=None, replicas=1, scaling_key=None, progressing=False):
        """A Deployment as the controller would have rendered it for this row."""
        db = next(r for r in self.rows if r["deployment_id"] == d_id)
        if scaling_key is None:
            scaling_key = controller.release_scaling(self.project, d_id, db)["scaling_key"]
        conditions = [NS(type="Progressing", status="True", reason="ReplicaSetUpdated")] if progressing else []
        self.k8s[d_id] = NS(
            metadata=NS(annotations={controller.SCALING_ANNOTATION: scaling_key}),
            spec=NS(replicas=replicas,
                    template=NS(spec=NS(containers=[NS(image=image or controller.pinned_image(db))]))),
            status=NS(ready_replicas=ready, conditions=conditions))
        self.svcs.add(f"{d_id}-svc")
        self.routes.add(f"{d_id}-route")
        self.secrets.add(f"{d_id}-secrets")

    def run(self, caplog):
        caplog.clear()
        with patch.object(controller, "commit_manifests_to_git", self.commits), \
             patch.object(controller, "ensure_project_secret", MagicMock()), \
             patch.object(controller, "notify_deployment", self.notify), \
             patch.object(controller, "announce_preview", self.announce), \
             patch.object(controller, "_redis_client", self.redis), \
             patch.object(controller, "k8s_core_api", self.core, create=True), \
             patch.object(controller, "k8s_custom_api", self.custom, create=True), \
             caplog.at_level(logging.ERROR, logger="controller"):
            controller.reconcile_deployments(
                MagicMock(), self.cur, self.project, {"ns": self.k8s}, {"ns": self.svcs},
                {"ns": self.routes}, {"ns": self.secrets})
        # The sweep catches everything; a test must not pass because it blew up early.
        errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
        assert errors == []

    def states_set(self):
        """(state, deployment_id) for each UPDATE ... SET state = %s ... WHERE deployment_id = %s."""
        return [(c.args[1][0], c.args[1][-1]) for c in self.cur.execute.call_args_list
                if c.args[0].startswith("UPDATE deployments SET state = %s")]

    def rendered(self):
        return {c.args[1]: c.args[2] for c in self.commits.call_args_list if not c.kwargs.get("delete")}


@pytest.fixture(autouse=True)
def _fresh_counters(monkeypatch):
    monkeypatch.chdir(ROOT / "controller")  # templates/ is found relative to the working directory
    controller._deployment_failures.clear()
    yield
    controller._deployment_failures.clear()


def test_a_release_that_stays_down_for_two_sweeps_is_marked_failed(caplog):
    s = Sweep([row("d1")], live="d1")
    s.running_in_k8s("d1", ready=0)
    s.run(caplog)
    assert s.states_set() == []  # one sweep could be a pod restarting
    s.run(caplog)
    assert s.states_set() == [("Failed", "d1")]
    assert s.notify.call_args.args[2:4] == ("d1", "down")
    s.redis.publish.assert_called_once()


def test_separate_short_outages_do_not_add_up_to_a_failure(caplog):
    """The count of down sweeps was never reset once pods came back, so two
    brief restarts days apart marked a healthy release Failed."""
    s = Sweep([row("d1")], live="d1")
    s.running_in_k8s("d1", ready=0)
    s.run(caplog)
    s.running_in_k8s("d1", ready=1)
    s.run(caplog)
    s.running_in_k8s("d1", ready=0)
    s.run(caplog)
    assert s.states_set() == []
    s.notify.assert_not_called()


def test_a_rollout_in_progress_is_not_called_a_crash(caplog):
    s = Sweep([row("d1")], live="d1")
    s.running_in_k8s("d1", ready=0, progressing=True)
    for _ in range(3):
        s.run(caplog)
    assert s.states_set() == []


def test_a_previous_release_scaled_to_zero_is_not_called_a_crash(caplog):
    s = Sweep([row("old", replicas=0), row("new")], live="new")
    s.running_in_k8s("old", ready=0, replicas=0)
    s.running_in_k8s("new", ready=1)
    for _ in range(3):
        s.run(caplog)
    assert s.states_set() == []


def test_a_new_release_with_ready_pods_goes_live(caplog):
    s = Sweep([row("old"), row("new", state="Deploying")], live="old")
    s.running_in_k8s("old")
    s.running_in_k8s("new", ready=1)
    s.run(caplog)
    assert s.states_set() == [("Running", "new")]
    sql = [c.args for c in s.cur.execute.call_args_list]
    assert ("UPDATE projects SET live_deployment_id = %s WHERE id = %s;", ("new", "p1")) in sql
    assert s.notify.call_args.args[2:4] == ("new", "live")
    s.announce.assert_not_called()


def test_a_release_cancelled_during_the_sweep_does_not_go_live(caplog):
    s = Sweep([row("old"), row("new", state="Deploying")], live="old")
    s.running_in_k8s("old")
    s.running_in_k8s("new", ready=1)
    s.cur.rowcount = 0   # the guarded UPDATE found it Failed: cancelled after the sweep read it
    s.run(caplog)
    sql = [c.args for c in s.cur.execute.call_args_list]
    assert any("AND state IN ('Deploying', 'Verifying')" in q for q, *_ in sql)
    assert not any(q.startswith("UPDATE projects SET live_deployment_id") for q, *_ in sql)
    s.notify.assert_not_called()
    s.redis.publish.assert_not_called()


@pytest.mark.parametrize("state, ready, minutes_ago, sweeps", [
    ("Deploying", 0, 6, 1),   # timed out
    ("Running", 0, 0, 2),     # crash loop
])
def test_a_release_that_changed_during_the_sweep_is_not_marked_failed(caplog, state, ready, minutes_ago, sweeps):
    s = Sweep([row("d1", state=state, minutes_ago=minutes_ago)])
    s.running_in_k8s("d1", ready=ready)
    s.cur.rowcount = 0
    for _ in range(sweeps):
        s.run(caplog)
    assert s.states_set()          # it tried, with a guard on the state it read
    s.notify.assert_not_called()
    s.redis.publish.assert_not_called()


def test_a_preview_with_ready_pods_replaces_the_pull_requests_last_preview(caplog):
    s = Sweep([row("prev", kind="preview", pr_number=7),
               row("pr", state="Deploying", kind="preview", pr_number=7)], live=None)
    s.running_in_k8s("prev")
    s.running_in_k8s("pr", ready=1)
    s.run(caplog)
    assert ("Running", "pr") in s.states_set()
    sql = " ".join(c.args[0] for c in s.cur.execute.call_args_list)
    assert "kind = 'preview' AND pr_number = %s" in sql
    assert "live_deployment_id" not in sql.replace("IS DISTINCT FROM (SELECT live_deployment_id", "")
    s.announce.assert_called_once()


def test_a_new_release_that_never_gets_ready_fails_after_five_minutes(caplog):
    s = Sweep([row("d1", state="Deploying", minutes_ago=6)])
    s.running_in_k8s("d1", ready=0)
    s.run(caplog)
    assert s.states_set() == [("Failed", "d1")]
    assert s.notify.call_args.args[2:4] == ("d1", "failed")


def test_a_new_release_gets_five_minutes_to_become_ready(caplog):
    s = Sweep([row("d1", state="Deploying", minutes_ago=1)])
    s.running_in_k8s("d1", ready=0)
    s.run(caplog)
    assert s.states_set() == []


def test_a_release_missing_from_kubernetes_is_rendered_pinned_to_its_digest(caplog):
    s = Sweep([row("d1", state="Deploying", digest=DIGEST)])
    s.run(caplog)
    manifest = s.rendered()["d1.yaml"]
    assert f"reg/app:1@{DIGEST}" in manifest
    assert "namespace: ns" in manifest


def test_a_release_whose_route_is_gone_is_rendered_again(caplog):
    s = Sweep([row("d1")], live="d1")
    s.running_in_k8s("d1")
    s.routes.discard("d1-route")
    s.run(caplog)
    assert "d1.yaml" in s.rendered()


def test_a_release_running_another_image_is_rendered_again(caplog):
    s = Sweep([row("d1", digest=DIGEST)], live="d1")
    s.running_in_k8s("d1", image="reg/app:1")  # the tag, not the pinned digest
    s.run(caplog)
    assert f"reg/app:1@{DIGEST}" in s.rendered()["d1.yaml"]


def test_a_release_with_a_changed_size_is_rendered_again(caplog):
    s = Sweep([row("d1")], live="d1")
    s.running_in_k8s("d1", scaling_key="small:1:1")
    s.project.instance_size = "medium"
    s.run(caplog)
    assert "d1.yaml" in s.rendered()


def test_a_release_in_step_with_the_database_is_left_alone(caplog):
    s = Sweep([row("d1", digest=DIGEST)], live="d1")
    s.running_in_k8s("d1")
    s.run(caplog)
    s.commits.assert_not_called()


def test_a_release_without_an_image_is_never_rendered(caplog):
    s = Sweep([row("d1", state="Deploying", image=None)])
    s.run(caplog)
    s.commits.assert_not_called()


@pytest.mark.parametrize("db_rows", [[], [row("gone", state="Superseded")], [row("gone", state="Failed")]])
def test_objects_no_live_release_owns_are_removed(caplog, db_rows):
    s = Sweep(db_rows)
    s.k8s["gone"] = NS(metadata=NS(annotations={}), spec=NS(replicas=0, template=NS(spec=NS(containers=[]))),
                       status=NS(ready_replicas=0, conditions=[]))
    s.run(caplog)
    s.commits.assert_called_once_with("ns", "gone.yaml", "", delete=True)
    s.core.delete_namespaced_service.assert_called_once_with(name="gone-svc", namespace="ns")
    assert s.custom.delete_namespaced_custom_object.call_args.kwargs["name"] == "gone-route"
