"""The API's Loki and Prometheus reads, against a fake HTTP transport."""
import importlib.util
import threading
import time

import httpx
import pytest

from _component import ROOT


@pytest.fixture
def oc(monkeypatch):
    spec = importlib.util.spec_from_file_location("shipzen_obs_client", ROOT / "api" / "observability_client.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _transport(monkeypatch, oc, handler):
    real_client = httpx.Client
    monkeypatch.setattr(oc.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(oc.httpx, "get", lambda url, **kw: real_client(
        transport=httpx.MockTransport(handler)).get(url, **kw))


def test_metrics_run_all_queries_at_once_and_clean_values(oc, monkeypatch):
    seen, active, peak = [], [0], [0]
    lock = threading.Lock()

    def handler(request):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        q = request.url.params["query"]
        seen.append(q)
        values = [[1700000000, "0.5"], [1700000060, "NaN"], [1700000120, "+Inf"]] if "cpu" in q else []
        return httpx.Response(200, json={"data": {"result": [{"values": values}] if values else []}})

    _transport(monkeypatch, oc, handler)
    out = oc.project_metrics("demo", "6h")
    assert out["step"] == 300 and out["end"] - out["start"] == 6 * 3600
    assert out["series"]["cpu_cores"] == [[1700000000, 0.5], [1700000060, None], [1700000120, None]]
    assert out["series"]["p95_ms"] == []
    assert len(seen) == 7 and all('namespace="demo"' in q or "httproute/demo/" in q for q in seen)
    assert peak[0] > 1  # in parallel, not one after another


def test_metrics_errors_and_bad_input(oc, monkeypatch):
    _transport(monkeypatch, oc, lambda request: httpx.Response(502))
    with pytest.raises(oc.ObservabilityError):
        oc.project_metrics("demo")
    with pytest.raises(ValueError):
        oc.project_metrics("demo", "7d")
    with pytest.raises(ValueError):
        oc.metric_queries('demo"} or vector(1) or {x="')


def test_runtime_logs_are_merged_oldest_first_and_capped(oc, monkeypatch):
    params = {}

    def handler(request):
        params.update(request.url.params)
        return httpx.Response(200, json={"data": {"result": [
            {"stream": {"pod": "d1-a"}, "values": [["30", "third"], ["10", "first"]]},
            {"stream": {"pod": "d1-b"}, "values": [["20", "second"]]},
        ]}})

    _transport(monkeypatch, oc, handler)
    lines = oc.runtime_logs("demo", "d1", limit=2, search="err")
    assert [(entry["line"], entry["pod"]) for entry in lines] == [("second", "d1-b"), ("third", "d1-a")]
    assert params["limit"] == "2" and params["direction"] == "backward"
    assert params["query"] == '{namespace="demo", pod=~"d1-.*"} |= `err`'

    since = oc.runtime_logs("demo", "d1", since_ns=25)
    assert params["start"] == "26" and len(since) == 3

    _transport(monkeypatch, oc, lambda request: httpx.Response(500))
    with pytest.raises(oc.ObservabilityError):
        oc.runtime_logs("demo", "d1")
