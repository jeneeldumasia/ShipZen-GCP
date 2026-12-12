"""api/github_access.py: the checks that stop a user from building (and so
reading) a private repository they can't see, and the safe tarball unpacking
used by repository analysis. GitHub is replaced by fakes; no network."""
import importlib.util
import io
import os
import tarfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

_spec = importlib.util.spec_from_file_location(
    "shipzen_api_github_access", Path(__file__).resolve().parent.parent / "api" / "github_access.py")
ga = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ga)

USER = SimpleNamespace(github_token="user-token")
REPO = "https://github.com/octo/app"


class FakeResponse:
    def __init__(self, status, body=None, chunks=()):
        self.status_code = status
        self._body = body
        self._chunks = chunks

    def json(self):
        return self._body

    def iter_bytes(self):
        yield from self._chunks

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.mark.parametrize("url,expected", [
    ("https://github.com/octo/app", ("octo", "app")),
    ("https://github.com/octo/app.git", ("octo", "app")),
    ("https://github.com/octo/app/", ("octo", "app")),
    ("https://github.com/octo/my.app", ("octo", "my.app")),
    ("http://github.com/octo/app", None),
    ("https://github.com.evil.io/octo/app", None),
    ("https://gitlab.com/octo/app", None),
    ("https://github.com/octo/app/tree/main", None),
    ("https://github.com/octo", None),
    ("https://github.com/octo/app\n", None),
    ("", None),
    (None, None),
])
def test_parse_github_repo(url, expected):
    assert ga.parse_github_repo(url) == expected


def test_access_check_asks_github_with_the_users_own_token(monkeypatch):
    seen = {}

    def fake_get(url, headers, timeout):
        seen.update(url=url, auth=headers["Authorization"])
        return FakeResponse(200, {"id": 42, "full_name": "octo/app", "private": True})

    monkeypatch.setattr(ga.httpx, "get", fake_get)
    assert ga.check_repo_access(USER, REPO + ".git") == {"id": 42, "full_name": "octo/app", "private": True}
    assert seen == {"url": "https://api.github.com/repos/octo/app", "auth": "Bearer user-token"}


@pytest.mark.parametrize("github_status,api_status", [(404, 403), (403, 403), (401, 401), (500, 503), (502, 503)])
def test_access_check_refuses_when_github_says_no(monkeypatch, github_status, api_status):
    monkeypatch.setattr(ga.httpx, "get", lambda *a, **k: FakeResponse(github_status))
    with pytest.raises(HTTPException) as exc:
        ga.check_repo_access(USER, REPO)
    assert exc.value.status_code == api_status


def test_access_check_fails_closed_when_github_is_unreachable(monkeypatch):
    def boom(*a, **k):
        raise httpx.ConnectTimeout("timeout")
    monkeypatch.setattr(ga.httpx, "get", boom)
    with pytest.raises(HTTPException) as exc:
        ga.check_repo_access(USER, REPO)
    assert exc.value.status_code == 503


def test_access_check_needs_a_token_outside_local_stub_auth(monkeypatch):
    monkeypatch.setattr(ga.httpx, "get", lambda *a, **k: pytest.fail("must not call GitHub"))
    no_token = SimpleNamespace(github_token=None)

    monkeypatch.setenv("ENABLE_LOCAL_STUB_AUTH", "false")
    with pytest.raises(HTTPException) as exc:
        ga.check_repo_access(no_token, REPO)
    assert exc.value.status_code == 403

    # The local stub sign-in is honoured only outside production.
    monkeypatch.setenv("ENABLE_LOCAL_STUB_AUTH", "true")
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(HTTPException):
        ga.check_repo_access(no_token, REPO)
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert ga.check_repo_access(no_token, REPO) is None


def test_other_hosts_are_not_checked(monkeypatch):
    # Cloned anonymously, so only public code; nothing to ask GitHub.
    monkeypatch.setattr(ga.httpx, "get", lambda *a, **k: pytest.fail("must not call GitHub"))
    assert ga.check_repo_access(USER, "https://gitlab.com/octo/app") is None


def test_project_binding():
    bound = {"github_repo_id": 42, "github_repo_full_name": "octo/app"}
    ga.enforce_project_binding(bound, {"id": 42})
    ga.enforce_project_binding(bound, {"id": "42"})
    ga.enforce_project_binding({"github_repo_id": None}, {"id": 7})  # first use binds it
    ga.enforce_project_binding(bound, None)  # non-GitHub URL: nothing to compare
    with pytest.raises(HTTPException) as exc:
        ga.enforce_project_binding(bound, {"id": 7})
    assert exc.value.status_code == 403
    assert "octo/app" in exc.value.detail


def test_list_branches_pages_and_caps(monkeypatch):
    pages = []

    def fake_get(url, headers, params, timeout):
        pages.append(params["page"])
        start = (params["page"] - 1) * 100
        return FakeResponse(200, [{"name": f"b{n}"} for n in range(start, start + 100)])

    monkeypatch.setattr(ga.httpx, "get", fake_get)
    branches = ga.list_branches(USER, REPO)
    assert len(branches) == ga.MAX_BRANCHES
    assert pages == [1, 2, 3]


def test_list_branches_stops_at_a_short_page(monkeypatch):
    monkeypatch.setattr(ga.httpx, "get", lambda *a, **k: FakeResponse(200, [{"name": "main"}, {"name": "dev"}]))
    assert ga.list_branches(USER, REPO) == ["main", "dev"]


def test_list_branches_only_for_github():
    with pytest.raises(HTTPException) as exc:
        ga.list_branches(USER, "https://gitlab.com/octo/app")
    assert exc.value.status_code == 400


def _tarball(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, kind, data in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = data
                tar.addfile(info)
    return buf.getvalue()


def _serve(monkeypatch, status=200, body=b""):
    seen = {}

    def fake_stream(method, url, headers, timeout, follow_redirects):
        seen["url"] = url
        return FakeResponse(status, chunks=[body[i:i + 1024] for i in range(0, len(body), 1024)])

    monkeypatch.setattr(ga.httpx, "stream", fake_stream)
    return seen


def test_snapshot_unpacks_only_safe_regular_files(monkeypatch, tmp_path):
    body = _tarball([
        ("octo-app-abc/", "dir", None),
        ("octo-app-abc/package.json", "file", b'{"name": "app"}'),
        ("octo-app-abc/src/", "dir", None),
        ("octo-app-abc/src/index.js", "file", b"console.log(1)"),
        ("octo-app-abc/../../escape.txt", "file", b"nope"),
        ("octo-app-abc/link", "symlink", "/etc/passwd"),
        ("top-level-file", "file", b"no prefix dir"),
    ])
    seen = _serve(monkeypatch, body=body)
    dest = tmp_path / "snap"
    dest.mkdir()

    ga.download_snapshot(USER, REPO, "feature/x y", str(dest))

    assert seen["url"] == "https://api.github.com/repos/octo/app/tarball/feature/x%20y"
    found = sorted(str(p.relative_to(dest)) for p in dest.rglob("*"))
    assert found == ["package.json", "src", "src/index.js"]
    assert (dest / "package.json").read_bytes() == b'{"name": "app"}'
    assert not (tmp_path / "escape.txt").exists()
    assert not os.path.lexists(dest / "link")


def test_snapshot_refuses_oversized_downloads(monkeypatch, tmp_path):
    monkeypatch.setattr(ga, "MAX_SNAPSHOT_BYTES", 10)
    _serve(monkeypatch, body=b"x" * 2048)
    with pytest.raises(HTTPException) as exc:
        ga.download_snapshot(USER, REPO, "main", str(tmp_path))
    assert exc.value.status_code == 413


def test_snapshot_refuses_too_many_files(monkeypatch, tmp_path):
    monkeypatch.setattr(ga, "MAX_SNAPSHOT_FILES", 2)
    _serve(monkeypatch, body=_tarball([(f"p/f{n}", "file", b"x") for n in range(3)]))
    with pytest.raises(HTTPException) as exc:
        ga.download_snapshot(USER, REPO, "main", str(tmp_path))
    assert exc.value.status_code == 413


@pytest.mark.parametrize("github_status,api_status", [(404, 404), (403, 404), (401, 401), (500, 503)])
def test_snapshot_errors(monkeypatch, tmp_path, github_status, api_status):
    _serve(monkeypatch, status=github_status)
    with pytest.raises(HTTPException) as exc:
        ga.download_snapshot(USER, REPO, "main", str(tmp_path))
    assert exc.value.status_code == api_status
