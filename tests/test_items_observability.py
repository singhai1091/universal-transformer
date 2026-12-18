"""Roadmap item 48 (observability): Prometheus metrics, JSON logs and OpenTelemetry traces."""
import io
import json
import logging

import httpx
import pytest

from app import observe
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: obs-pay
name: Observed payments
source: {format: json}
target: {format: json}
outbound: {type: http, url: "https://hub.example.com/pay"}
mapping:
  fields:
    - {from: p.ref, to: o.ref}
"""


@pytest.fixture(scope="module")
def live(client):
    apply_change(client, "obs-pay", CONF)


@pytest.fixture
def target(monkeypatch, live):
    import app.connectors.http as http_conn
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setattr(http_conn, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    return seen


def test_metrics_are_off_by_default(client, monkeypatch):
    monkeypatch.delenv("UT_METRICS", raising=False)
    assert client.get("/metrics").status_code == 404


def test_metrics_with_a_token(client, monkeypatch, target):
    monkeypatch.setenv("UT_METRICS", "on")
    monkeypatch.setenv("UT_METRICS_TOKEN", "scrape-secret-for-tests")
    for _ in range(3):
        assert client.post("/api/v1/ingest/obs-pay", json={"p": {"ref": "A"}}).status_code == 200
    assert client.post("/api/v1/ingest/obs-pay", content="not json").status_code >= 400
    assert client.get("/metrics").status_code == 401
    r = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret-for-tests"})
    assert r.status_code == 200
    t = r.text
    assert 'parley_messages_total{integration="obs-pay",outcome="ok"} 3.0' in t
    assert 'parley_messages_total{integration="obs-pay",outcome="failed"} 1.0' in t
    assert 'parley_stage_seconds_count{stage="delivery"}' in t
    assert 'parley_http_requests_total{method="POST",route="/api/v1/ingest/{integration_id}",status="2xx"}' in t
    assert 'parley_messages_open{status="failed"}' in t and "parley_database_up 1.0" in t
    assert "parley_jobs_lease_held" in t and "parley_jobs_leader_here" in t and "obs-pay/" not in t        # route templates, never real paths


def test_json_logs_carry_the_message_and_integration(client, monkeypatch, target):
    monkeypatch.setenv("UT_LOG_FORMAT", "json")
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(observe.JsonFormatter())
    logging.getLogger().addHandler(h)
    try:
        r = client.post("/api/v1/ingest/obs-pay", content="not json")
    finally:
        logging.getLogger().removeHandler(h)
    lines = [json.loads(x) for x in buf.getvalue().splitlines() if x.strip()]
    failed = next(x for x in lines if "failed at" in x["message"])
    assert failed["level"] == "WARNING" and failed["integration"] == "obs-pay"
    assert failed["message_id"] == r.headers["X-Message-Id"] and failed["time"].endswith("Z")


def test_traces_join_the_callers_trace_and_reach_the_target(client, monkeypatch, target):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    exp = InMemorySpanExporter()
    monkeypatch.setattr(observe, "_tracer", None)
    observe.setup_tracing(exporter=exp)
    try:
        caller = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
        r = client.post("/api/v1/ingest/obs-pay", json={"p": {"ref": "T"}}, headers={"traceparent": caller})
        assert r.status_code == 200
    finally:
        monkeypatch.setattr(observe, "_tracer", None)
    spans = {s.name: s for s in exp.get_finished_spans()}
    msg, tr, dl = spans["parley.message"], spans["parley.transform"], spans["parley.deliver"]
    assert format(msg.context.trace_id, "032x") == "4bf92f3577b34da6a3ce929d0e0e4736"     # the caller's trace
    assert tr.parent.span_id == msg.context.span_id and dl.parent.span_id == msg.context.span_id
    assert msg.attributes["parley.message_id"] == r.headers["X-Message-Id"]
    sent = target[-1].headers["traceparent"]
    assert sent.startswith("00-4bf92f3577b34da6a3ce929d0e0e4736-") and format(dl.context.span_id, "016x") in sent


def test_nothing_is_traced_or_sent_when_off(client, target):
    assert observe._tracer is None and observe.inject({}) == {}
    client.post("/api/v1/ingest/obs-pay", json={"p": {"ref": "N"}})
    assert "traceparent" not in target[-1].headers
