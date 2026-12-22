"""Observability (roadmap item 48): Prometheus metrics, JSON logs and OpenTelemetry traces.

Metrics      UT_METRICS=on serves GET /metrics (Prometheus text format); off by default because the labels name
             your integrations. UT_METRICS_TOKEN, when set, must be sent as "Authorization: Bearer <token>".
             Counters and histograms are added up across the web processes of an instance (prometheus_client
             multiprocess mode, in UT_METRICS_DIR); figures read from the database (failed, waiting for retry,
             dead letters, repairs, background jobs) are the same on every instance.
JSON logs    UT_LOG_FORMAT=json: one JSON object per line with time, level, logger, message, and the message id,
             integration and trace id when there is one.
Traces       OTEL_EXPORTER_OTLP_ENDPOINT (e.g. http://otel-collector.internal:4318) switches tracing on: a span per message
             (parley.message) with child spans for transform and delivery, joined to the caller's trace when it
             sends a W3C traceparent header, and passed on to the target in the same header. OTEL_SERVICE_NAME
             (default parley) and the other standard OTEL_* settings apply.
Nothing here leaves the network unless you point it somewhere.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import time
from typing import Any

log = logging.getLogger("ut.observe")
_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar("parley_log_ctx", default={})
_stages: contextvars.ContextVar[dict | None] = contextvars.ContextVar("parley_stages", default=None)


# ================================================================== logs
def bind(**kv) -> None:
    """Add message_id / integration to every log line of this message."""
    _ctx.set({**_ctx.get(), **{k: v for k, v in kv.items() if v is not None}})


class JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        out = {"time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(r.created)) + f".{int(r.msecs):03d}Z",
               "level": r.levelname, "logger": r.name, "message": r.getMessage(), **_ctx.get()}
        tid = trace_id()
        if tid:
            out["trace_id"] = tid
        if r.exc_info:
            out["error"] = self.formatException(r.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def setup_logging() -> None:
    fmt = os.getenv("UT_LOG_FORMAT", "text").lower()
    level = os.getenv("UT_LOG_LEVEL", "INFO").upper()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if fmt == "json" else
                         logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):   # uvicorn's own lines in the same format
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True


# ================================================================== metrics
def metrics_on() -> bool:
    return os.getenv("UT_METRICS", "off").lower() in ("on", "1", "true")


_m: dict[str, Any] = {}


def _metrics() -> dict:
    """Created on first use, after UT_METRICS_DIR (PROMETHEUS_MULTIPROC_DIR) is set."""
    if _m or not metrics_on():
        return _m
    d = os.getenv("UT_METRICS_DIR")
    if d:
        os.makedirs(d, exist_ok=True)
        os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", d)
    from prometheus_client import Counter, Histogram
    buckets = (.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30, 60)
    _m.update(
        messages=Counter("parley_messages", "Messages processed, by integration and outcome",
                         ["integration", "outcome"]),
        seconds=Histogram("parley_message_seconds", "Time to process a message (receive to reply)",
                          ["integration"], buckets=buckets),
        stage=Histogram("parley_stage_seconds", "Time per processing stage (validation, mapping, delivery...)",
                        ["stage"], buckets=buckets),
        http=Counter("parley_http_requests", "API and ingest requests, by route and status class",
                     ["method", "route", "status"]),
        http_seconds=Histogram("parley_http_request_seconds", "API and ingest request time", ["route"],
                               buckets=buckets),
    )
    return _m


def record_message(integration: str, outcome: str, seconds: float, stages: dict | None) -> None:
    m = _metrics()
    if not m:
        return
    m["messages"].labels(integration, outcome).inc()
    m["seconds"].labels(integration).observe(seconds)
    for stage, ms in (stages or {}).items():
        m["stage"].labels(stage).observe(ms / 1000)


def record_http(method: str, route: str, status: int, seconds: float) -> None:
    m = _metrics()
    if not m:
        return
    m["http"].labels(method, route, f"{status // 100}xx").inc()
    m["http_seconds"].labels(route).observe(seconds)


class _DbCollector:
    """Figures from the database at scrape time: the same on every instance."""

    def collect(self):
        from prometheus_client.core import GaugeMetricFamily
        from sqlalchemy import func, select
        from . import jobs
        from .db import JobState, Message, RepairRequest, SessionLocal
        try:
            with SessionLocal() as db:
                by_status = dict(db.execute(select(Message.status, func.count()).where(
                    Message.status.in_(("failed", "retry_scheduled", "dead", "awaiting_review")))
                    .group_by(Message.status)).all())
                repairs = db.scalar(select(func.count()).select_from(RepairRequest)
                                    .where(RepairRequest.status == "pending")) or 0
                states = db.query(JobState).all()
            g = GaugeMetricFamily("parley_messages_open", "Messages that need attention, by status", labels=["status"])
            for s in ("failed", "retry_scheduled", "dead", "awaiting_review"):
                g.add_metric([s], by_status.get(s, 0))
            yield g
            yield GaugeMetricFamily("parley_repairs_pending", "Message repairs waiting for approval", value=repairs)
            from .db import QueueItem
            with SessionLocal() as db2:
                db_rows = db2.execute(select(QueueItem.integration_id, QueueItem.status, func.count(),
                                             func.min(QueueItem.enqueued_at))
                                      .where(QueueItem.status != "waiting")      # dependency waits: flows
                                      .group_by(QueueItem.integration_id, QueueItem.status)).all()
            qw = GaugeMetricFamily("parley_queue_messages", "Messages in the queue, by integration and state "
                                   "(waiting, in_progress)", labels=["integration", "state"])
            qa = GaugeMetricFamily("parley_queue_oldest_seconds", "How long the oldest queued message has waited",
                                   labels=["integration"])
            import datetime as _dt
            oldest: dict[str, float] = {}
            for iid, st_, n, first in db_rows:
                qw.add_metric([iid, "waiting" if st_ == "ready" else "in_progress"], n)
                if first is not None:
                    first = first.replace(tzinfo=_dt.timezone.utc) if first.tzinfo is None else first
                    age = (_dt.datetime.now(_dt.timezone.utc) - first).total_seconds()
                    oldest[iid] = max(oldest.get(iid, 0), age)
            for iid, age in oldest.items():
                qa.add_metric([iid], age)
            yield qw
            yield qa
            st = jobs.status()
            import socket
            yield GaugeMetricFamily("parley_jobs_lease_held", "1 if a Parley process runs the background jobs "
                                    "(0 for longer than the lease time: nobody does)", value=1 if st["leader"] else 0)
            yield GaugeMetricFamily("parley_jobs_leader_here", "1 if the process running the background jobs is on "
                                    "this host", value=1 if (st["leader"] or "").split(":")[0] == socket.gethostname()
                                    else 0)
            ok = GaugeMetricFamily("parley_job_last_success_timestamp_seconds",
                                   "When each background job last finished without error", labels=["job"])
            fails = GaugeMetricFamily("parley_job_failures", "Failed runs of each background job", labels=["job"])
            for s in states:
                if s.last_ok and s.last_finished:
                    ok.add_metric([s.name], s.last_finished.timestamp())
                fails.add_metric([s.name], s.failures or 0)
            yield ok
            yield fails
        except Exception:  # noqa: BLE001 - a scrape must not fail because the database is briefly away
            log.exception("metrics: database figures unavailable")
            yield GaugeMetricFamily("parley_database_up", "1 if the database answered the metrics query", value=0)
            return
        yield GaugeMetricFamily("parley_database_up", "1 if the database answered the metrics query", value=1)


def render() -> tuple[bytes, str]:
    from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
    _metrics()
    if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess
        reg = CollectorRegistry()
        multiprocess.MultiProcessCollector(reg)
    else:
        reg = CollectorRegistry()
        for name in ("messages", "seconds", "stage", "http", "http_seconds"):
            if name in _m:
                reg.register(_m[name])
    reg.register(_DbCollector())
    return generate_latest(reg), CONTENT_TYPE_LATEST


# ================================================================== traces
_tracer = None


def tracing_on() -> bool:
    return bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))


def setup_tracing(exporter=None) -> None:
    """Called at start-up; exporter is for tests (an in-memory exporter)."""
    global _tracer
    if _tracer is not None or not (tracing_on() or exporter is not None):
        return
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    provider = TracerProvider(resource=Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "parley")}))
    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    else:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    _tracer = provider.get_tracer("parley")


@contextlib.contextmanager
def span(name: str, parent_headers: dict | None = None, **attrs):
    if _tracer is None:
        yield None
        return
    from opentelemetry import context, propagate
    from opentelemetry.trace import Status, StatusCode
    ctx = propagate.extract(parent_headers) if parent_headers else context.get_current()
    with _tracer.start_as_current_span(name, context=ctx,
                                       attributes={k: v for k, v in attrs.items() if v is not None}) as s:
        try:
            yield s
        except Exception as e:
            s.set_status(Status(StatusCode.ERROR, str(e)[:200]))
            raise


def inject(headers: dict) -> dict:
    """Add traceparent (and tracestate) for the target, when tracing is on."""
    if _tracer is not None:
        from opentelemetry import propagate
        propagate.inject(headers)
    return headers


def trace_id() -> str | None:
    if _tracer is None:
        return None
    from opentelemetry import trace
    c = trace.get_current_span().get_span_context()
    return format(c.trace_id, "032x") if c.is_valid else None


def mark_failed(s, why: str) -> None:
    if s is not None:
        from opentelemetry.trace import Status, StatusCode
        s.set_status(Status(StatusCode.ERROR, why[:200]))


# ================================================================== one message
def stages_holder(stages: dict) -> None:
    """process() hands its stage timings over, so the wrapper can record them."""
    _stages.set(stages)


def observed(process):
    """Wrap pipeline.process: a span per message, metrics from its outcome, log context."""
    def wrapper(integ, raw, **kw):
        tok = _ctx.set({"integration": integ.id})
        st_tok = _stages.set(None)
        t0 = time.perf_counter()
        try:
            with span("parley.message", parent_headers=kw.get("headers"), **{
                    "parley.integration": integ.id, "parley.channel": kw.get("channel", "http"),
                    "parley.parent_message": kw.get("parent_id")}) as s:
                out = process(integ, raw, **kw)
                if s is not None:
                    s.set_attribute("parley.message_id", out.message_id or "")
                    s.set_attribute("http.response.status_code", out.http_status)
                    if not out.ok and out.http_status != 202:
                        mark_failed(s, str(out.body)[:200])
            outcome = "ok" if out.ok else ("retry_scheduled" if out.http_status == 202 else "failed")
            record_message(integ.id, outcome, time.perf_counter() - t0, _stages.get())
            return out
        finally:
            _stages.reset(st_tok)
            _ctx.reset(tok)
    wrapper.__wrapped__ = process
    return wrapper
