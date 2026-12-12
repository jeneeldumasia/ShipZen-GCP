"""controller.sync_vanity_route: the project's stable address follows its live release.

The GitOps commit is stubbed; the templates are the real ones.
"""
import logging
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import pytest
import yaml

from _component import ROOT, load

controller = load("controller")


@pytest.fixture(autouse=True)
def _templates(monkeypatch):
    monkeypatch.chdir(ROOT / "controller")  # templates/ is found relative to the working directory
    controller._vanity_synced.clear()


def project(subdomain="myapp", live="dep-live"):
    return NS(id="p1", namespace="ns-a", name="My App", subdomain=subdomain, live_deployment_id=live)


def cursor(running):
    """A cursor whose query for the live release returns `running` (an id or None)."""
    cur = MagicMock()
    cur.fetchone.return_value = (running,) if running else None
    return cur


def sync(proj, running, commit=None):
    commit = commit or MagicMock()
    with patch.object(controller, "commit_manifests_to_git", commit):
        controller.sync_vanity_route(cursor(running), proj)
    return commit


def files(commit):
    return {c.args[1]: (c.args[2], c.kwargs.get("delete", False)) for c in commit.call_args_list}


def test_the_vanity_route_points_at_the_live_release():
    written = files(sync(project(), "dep-live"))
    route = yaml.safe_load(written["vanity.yaml"][0])
    assert route["spec"]["hostnames"] == ["myapp-shipzen.jeneeldumasia.codes"]
    assert route["spec"]["rules"][0]["backendRefs"][0]["name"] == "dep-live-svc"
    # The namespace carries the name first, so the Kyverno hostname policy admits the route.
    assert 'vanity: "myapp"' in written["tenant.yaml"][0]


def test_nothing_live_removes_the_route_but_keeps_the_name_on_the_namespace():
    written = files(sync(project(), None))
    assert written["vanity.yaml"] == ("", True)
    assert 'vanity: "myapp"' in written["tenant.yaml"][0]


@pytest.mark.parametrize("subdomain", [None, "bad--name"])
def test_no_valid_name_removes_the_route(subdomain):
    written = files(sync(project(subdomain=subdomain), "dep-live"))
    assert written["vanity.yaml"] == ("", True)
    assert 'vanity: ""' in written["tenant.yaml"][0]


def test_an_unchanged_project_is_not_committed_again():
    sync(project(), "dep-live")
    assert sync(project(), "dep-live").call_count == 0
    # A new live release is a change.
    assert "vanity.yaml" in files(sync(project(live="dep-next"), "dep-next"))


def test_a_failed_commit_is_retried_on_the_next_sweep(caplog):
    failing = MagicMock(side_effect=RuntimeError("git push rejected"))
    with caplog.at_level(logging.WARNING):
        sync(project(), "dep-live", commit=failing)
    assert "Vanity route sync failed for ns-a" in caplog.text
    assert "vanity.yaml" in files(sync(project(), "dep-live"))
