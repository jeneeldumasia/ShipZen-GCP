"""controller._reconcile_project: how one sweep moves a project through its life.

Provisioning -> Ready once ArgoCD has made the namespace; Terminating -> Terminated
once the namespace is gone and its registry repo and secret are deleted; Failed is
retried from where the project should be; a Ready project whose namespace vanished
goes back to Provisioning. Any error marks the project Failed, except one being deleted.
"""
import datetime
import logging
from unittest.mock import MagicMock, patch

import pytest

from _component import load

controller = load("controller")


class Sweep:
    def __init__(self, status, namespace_exists=True, deleted=False):
        self.data = {"id": "p1", "name": "My App", "namespace": "ns-p1", "status": status,
                     "deleted_at": datetime.datetime.now(datetime.timezone.utc) if deleted else None}
        self.namespace_exists = namespace_exists
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.mocks = {name: MagicMock() for name in (
            "commit_manifests_to_git", "ensure_project_secret", "delete_gar_repository",
            "delete_project_secret", "reconcile_deployments", "sync_vanity_route", "close_db_connection")}
        self.mocks["render_tenant"] = MagicMock(return_value="tenant-yaml")

    def run(self, caplog=None):
        patches = [patch.object(controller, name, mock) for name, mock in self.mocks.items()]
        patches.append(patch.object(controller, "get_db_connection", return_value=self.conn))
        patches.append(patch.object(controller, "check_namespace_exists", return_value=self.namespace_exists))
        for p in patches:
            p.start()
        try:
            controller._reconcile_project(dict(self.data), {}, {}, {}, {})
        finally:
            for p in patches:
                p.stop()
        self.mocks["close_db_connection"].assert_called_once_with(self.conn)

    def updates(self):
        return [(c.args[0].split(" WHERE")[0], c.args[1]) for c in self.cur.execute.call_args_list
                if c.args[0].startswith("UPDATE projects")]


def test_a_new_project_is_ready_once_its_namespace_exists():
    s = Sweep("Provisioning")
    s.run()
    s.mocks["commit_manifests_to_git"].assert_called_once_with("ns-p1", "tenant.yaml", "tenant-yaml")
    s.mocks["ensure_project_secret"].assert_called_once_with("p1")
    assert s.updates() == [("UPDATE projects SET status = %s", ("Ready", "p1"))]


def test_a_new_project_waits_for_argocd_to_make_its_namespace():
    s = Sweep("Provisioning", namespace_exists=False)
    s.run()
    s.mocks["commit_manifests_to_git"].assert_called_once()
    s.mocks["ensure_project_secret"].assert_not_called()
    assert s.updates() == []


def test_a_deleted_project_keeps_its_registry_and_secret_until_the_namespace_is_gone():
    s = Sweep("Terminating")
    s.run()
    s.mocks["commit_manifests_to_git"].assert_called_once_with("ns-p1", "tenant.yaml", "", delete=True)
    s.mocks["delete_gar_repository"].assert_not_called()
    s.mocks["delete_project_secret"].assert_not_called()
    assert s.updates() == []


def test_a_deleted_project_is_cleaned_up_and_kept_as_terminated():
    s = Sweep("Terminating", namespace_exists=False)
    s.run()
    s.mocks["delete_gar_repository"].assert_called_once_with("p1")
    s.mocks["delete_project_secret"].assert_called_once_with("p1")
    assert s.updates() == [("UPDATE projects SET status = 'Terminated'", ("p1",))]


@pytest.mark.parametrize("namespace_exists, deleted, expected", [
    (True, False, "Ready"),
    (False, False, "Provisioning"),
    (True, True, "Terminating"),
])
def test_a_failed_project_is_retried_from_where_it_should_be(namespace_exists, deleted, expected):
    s = Sweep("Failed", namespace_exists=namespace_exists, deleted=deleted)
    s.run()
    assert s.updates() == [("UPDATE projects SET status = %s", (expected, "p1", "Failed"))]


def test_a_ready_project_whose_namespace_vanished_is_provisioned_again():
    s = Sweep("Ready", namespace_exists=False)
    s.run()
    s.mocks["reconcile_deployments"].assert_not_called()
    assert s.updates() == [("UPDATE projects SET status = %s", ("Provisioning", "p1"))]


def test_a_ready_project_has_its_releases_and_vanity_route_reconciled():
    s = Sweep("Ready")
    s.run()
    s.mocks["reconcile_deployments"].assert_called_once()
    s.mocks["sync_vanity_route"].assert_called_once()
    assert s.updates() == []


def test_an_error_marks_the_project_failed_but_never_a_deleted_one(caplog):
    s = Sweep("Ready")
    s.mocks["reconcile_deployments"].side_effect = RuntimeError("GitHub is down")
    with caplog.at_level(logging.ERROR, logger="controller"):
        s.run()
    s.conn.rollback.assert_called_once()
    failed = [c.args for c in s.cur.execute.call_args_list if "status <> %s AND deleted_at IS NULL" in c.args[0]]
    assert failed == [(failed[0][0], ("Failed", "p1", "Terminating"))]
    assert any("GitHub is down" in r.getMessage() for r in caplog.records)
