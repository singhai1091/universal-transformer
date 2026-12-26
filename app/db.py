"""Message store. Every request, its transformed form, the target's response and
the response returned to the caller are kept for issue analysis and resend."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import logging

from sqlalchemy import (BigInteger, Boolean, DateTime, Identity, Float, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint,
                        create_engine, event, inspect, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import settings
from .dbtypes import PortableJSON as JSON   # JSON, or a CLOB on Oracle 19c (item 10)
from .dbtypes import UTCDateTime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant: Mapped[str] = mapped_column(String(64), index=True, default="default")
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(128), index=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id"), index=True)
    channel: Mapped[str] = mapped_column(String(16), default="http")      # http | kafka | rabbitmq | resend | test
    # received -> transformed -> delivered | failed
    status: Mapped[str] = mapped_column(String(16), index=True, default="received")
    error_stage: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)

    source_format: Mapped[str | None] = mapped_column(String(8))
    target_format: Mapped[str | None] = mapped_column(String(8))
    request_payload: Mapped[str | None] = mapped_column(Text)        # as received
    request_headers: Mapped[dict | None] = mapped_column(JSON)
    transformed_payload: Mapped[str | None] = mapped_column(Text)    # as sent to the target
    target_status: Mapped[int | None] = mapped_column(Integer)
    target_response: Mapped[str | None] = mapped_column(Text)        # as returned by the target
    response_payload: Mapped[str | None] = mapped_column(Text)       # as returned to the caller

    attempts: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, onupdate=_now)
    created_by: Mapped[str | None] = mapped_column(String(128))
    payload_purged_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # scheduled delivery retries / dead letter
    retry_count: Mapped[int | None] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)
    retry_payload: Mapped[str | None] = mapped_column(Text)          # encrypted transformed payload
    retry_content_type: Mapped[str | None] = mapped_column(String(128))
    dedup_key: Mapped[str | None] = mapped_column(String(256), index=True)
    dedup_text: Mapped[str | None] = mapped_column(Text)            # normalised text for fuzzy duplicate checks
    extracted_payload: Mapped[str | None] = mapped_column(Text)     # PDF: fields read from the document (JSON)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)  # reached a final status
    lineage: Mapped[str | None] = mapped_column(Text)           # how each target value was produced (JSON)
    stage_ms: Mapped[dict | None] = mapped_column(JSON)         # time per stage: parse, mapping, delivery… (item 45)
    # replies (item 18): on an original awaiting | pending | accepted | rejected | received | overdue;
    # on a reply: reply | unmatched. reply_link_id: the latest reply (on an original) or the original (on a reply)
    reply_status: Mapped[str | None] = mapped_column(String(16), index=True)
    reply_link_id: Mapped[str | None] = mapped_column(String(36))
    reply_key: Mapped[str | None] = mapped_column(String(256))        # what the reply will quote (on an original)
    reply_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime())   # overdue after this

    __table_args__ = (Index("ix_messages_integration_created", "integration_id", "created_at"),
                      Index("ix_messages_integration_reply_key", "integration_id", "reply_key"))

    events: Mapped[list["MessageEvent"]] = relationship(
        back_populates="message", cascade="all, delete-orphan", order_by="MessageEvent.id")

    def summary(self) -> dict:
        return {
            "id": self.id, "tenant": self.tenant, "integration_id": self.integration_id,
            "correlation_id": self.correlation_id, "parent_id": self.parent_id, "channel": self.channel,
            "status": self.status, "error_stage": self.error_stage,
            "error": (self.error or "")[:300] or None,
            "source_format": self.source_format, "target_format": self.target_format,
            "target_status": self.target_status, "attempts": self.attempts, "duration_ms": self.duration_ms,
            "retry_count": self.retry_count or 0,
            "next_retry_at": self.next_retry_at.isoformat() if self.next_retry_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "end_to_end_ms": self.end_to_end_ms(),
            "created_by": self.created_by,
            "reply_status": self.reply_status, "reply_link_id": self.reply_link_id,
        }

    def end_to_end_ms(self) -> float | None:
        """Received → final status (delivered, failed…), including retries and review waits."""
        if not (self.completed_at and self.created_at):
            return None
        a, b = self.created_at, self.completed_at
        if (a.tzinfo is None) != (b.tzinfo is None):      # SQLite returns naive datetimes
            a, b = a.replace(tzinfo=None), b.replace(tzinfo=None)
        return round(max((b - a).total_seconds(), 0) * 1000, 1)

    def detail(self) -> dict:
        d = self.summary()
        d.update({
            "error": self.error,
            "request_payload": self.request_payload, "request_headers": self.request_headers,
            "transformed_payload": self.transformed_payload, "target_response": self.target_response,
            "response_payload": self.response_payload,
            "events": [{"at": e.at.isoformat(), "event": e.event, "detail": e.detail} for e in self.events],
        })
        return d


# A message is complete when it reaches a final status; waiting states (retry, review) reopen it.
FINAL_STATUSES = ("delivered", "transformed", "routed", "failed", "dead", "reviewed", "merged", "echo")
OPEN_STATUSES = ("received", "retry_scheduled", "retrying", "review", "merging", "waiting")


@event.listens_for(Message.status, "set")
def _message_status_set(target, value, oldvalue, initiator):
    if value in FINAL_STATUSES:
        target.completed_at = _now()
    elif value in OPEN_STATUSES:
        target.completed_at = None


class MessageEvent(Base):
    __tablename__ = "message_events"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    event: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str | None] = mapped_column(Text)
    message: Mapped[Message] = relationship(back_populates="events")


class IntegrationVersion(Base):
    """Audit trail of every config change made through the API/UI."""
    __tablename__ = "integration_versions"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    content: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(16), default="save")
    changed_by: Mapped[str | None] = mapped_column(String(128))       # maker
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    approved_by: Mapped[str | None] = mapped_column(String(128))      # checker
    change_id: Mapped[int | None] = mapped_column(Integer)
    git_commit: Mapped[str | None] = mapped_column(String(64))         # merge commit it came from (item 26)


class TextRule(Base):
    """A confirmed spelling for a value a target's character set can't carry (roadmap item 57.2). Both texts
    encrypted with the data key; the original found by a keyed hash."""
    __tablename__ = "text_rules"
    __table_args__ = (UniqueConstraint("scope", "original_hash", name="uq_text_rules_scope_hash"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    scope: Mapped[str] = mapped_column(String(64), index=True)           # an integration id, or * for all
    profile: Mapped[str | None] = mapped_column(String(32))
    original_hash: Mapped[str] = mapped_column(String(64), index=True)
    original: Mapped[str] = mapped_column(Text)
    replacement: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    updated_by: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Incident(Base):
    """A problem Parley found, logged as an incident with its own number (INC000001) (roadmap item 58): a failed or
    dead message, schema or API drift, a configuration not as approved, a polling source, background job or
    reconciliation in trouble, a missing secret. Where it happened, why and the likely fix; and the same incident in
    Jira, ServiceNow or a webhook when the customer chooses."""
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    number: Mapped[str | None] = mapped_column(String(16), index=True)   # INC + id
    kind: Mapped[str] = mapped_column(String(24), index=True)      # message | drift | compliance | poller | job | ...
    source_key: Mapped[str] = mapped_column(String(200), index=True)   # message:<id>, drift:<id>, job:<name>…
    severity: Mapped[str] = mapped_column(String(8), default="medium")  # high | medium | low
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)   # open | in_progress | resolved
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str | None] = mapped_column(Text)               # the error as Parley saw it
    cause: Mapped[str | None] = mapped_column(Text)
    fix: Mapped[str | None] = mapped_column(Text)
    link: Mapped[dict | None] = mapped_column(JSON)                # {screen, id, label}: where it happened
    actions: Mapped[list | None] = mapped_column(JSON)             # fix actions the cause suggests
    integration_id: Mapped[str | None] = mapped_column(String(64), index=True)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    assignee: Mapped[str | None] = mapped_column(String(128))
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    resolved_by: Mapped[str | None] = mapped_column(String(128))
    resolution: Mapped[str | None] = mapped_column(Text)
    history: Mapped[list | None] = mapped_column(JSON)             # [{at, by, event, text}]
    external: Mapped[dict | None] = mapped_column(JSON)            # jira | servicenow | webhook → {key, url, state…}


class GitPullRequest(Base):
    """A pull request in the customer's repository that Parley follows (roadmap item 26)."""
    __tablename__ = "git_pull_requests"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    pr: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    url: Mapped[str | None] = mapped_column(String(512))
    title: Mapped[str | None] = mapped_column(String(300))
    state: Mapped[str] = mapped_column(String(16), index=True, default="open")    # open | merged | closed
    origin: Mapped[str] = mapped_column(String(16), default="git")                # parley | git | export
    source: Mapped[str | None] = mapped_column(String(255))
    target: Mapped[str | None] = mapped_column(String(255))
    author: Mapped[str | None] = mapped_column(String(128))
    head_sha: Mapped[str | None] = mapped_column(String(64))
    merge_sha: Mapped[str | None] = mapped_column(String(64))
    posted: Mapped[str | None] = mapped_column(String(64))          # fingerprint of the checks last posted on it
    problems: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)


class ChangeRequest(Base):
    """Maker-checker: a proposed integration change that a second person must approve."""
    __tablename__ = "change_requests"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(16))                    # create | update | delete
    content: Mapped[str | None] = mapped_column(Text)                  # proposed YAML (None for delete)
    base_content: Mapped[str | None] = mapped_column(Text)             # live YAML when proposed
    base_hash: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending")
    # pending | approved | rejected | withdrawn | conflict
    maker: Mapped[str] = mapped_column(String(128))
    maker_comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    checker: Mapped[str | None] = mapped_column(String(128))
    checker_comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    change_set: Mapped[int | None] = mapped_column(Integer, index=True)   # one change across many (item 51)
    git_pr: Mapped[str | None] = mapped_column(String(32), index=True)    # the pull request carrying it (item 26)

    def public(self, with_content: bool = False) -> dict:
        d = {"id": self.id, "integration_id": self.integration_id, "action": self.action, "status": self.status,
             "change_set": self.change_set, "git_pr": self.git_pr,
             "maker": self.maker, "maker_comment": self.maker_comment,
             "created_at": self.created_at.isoformat() if self.created_at else None,
             "checker": self.checker, "checker_comment": self.checker_comment,
             "decided_at": self.decided_at.isoformat() if self.decided_at else None}
        if with_content:
            d.update({"content": self.content, "base_content": self.base_content})
        return d


class Spec(Base):
    """Integration specification document, versioned, with sign-off."""
    __tablename__ = "specs"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), index=True, default="draft")
    # draft | in_review | changes_requested | signed_off | superseded
    fields: Mapped[dict | None] = mapped_column(JSON)            # editable text sections
    config_text: Mapped[str | None] = mapped_column(Text)        # config the spec describes
    config_hash: Mapped[str | None] = mapped_column(String(64))
    config_source: Mapped[str | None] = mapped_column(String(32))  # live | change #N
    document: Mapped[list | None] = mapped_column(JSON)          # frozen document when sent for sign-off
    author: Mapped[str] = mapped_column(String(128))
    round: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, onupdate=_now)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    signed_off_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    gap_analysis: Mapped[dict | None] = mapped_column(JSON)     # snapshot of a format-directory comparison


class SpecSignoff(Base):
    __tablename__ = "spec_signoffs"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    spec_id: Mapped[int] = mapped_column(ForeignKey("specs.id", ondelete="CASCADE"), index=True)
    round: Mapped[int] = mapped_column(Integer, default=1)
    reviewer: Mapped[str] = mapped_column(String(128), index=True)
    decision: Mapped[str] = mapped_column(String(16), default="pending")   # pending | approved | rejected
    comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Role(Base):
    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    description: Mapped[str | None] = mapped_column(String(256))
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)   # permissions cannot be edited


class RepairRequest(Base):
    """Four-eyes message repair: an edited payload waiting for a second person before it is resent."""
    __tablename__ = "repair_requests"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), index=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    original_payload: Mapped[str | None] = mapped_column(Text)
    edited_payload: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending")
    # pending | approved | rejected | withdrawn
    maker: Mapped[str] = mapped_column(String(128))
    maker_comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    checker: Mapped[str | None] = mapped_column(String(128))
    checker_comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    result_message_id: Mapped[str | None] = mapped_column(String(36))
    result_ok: Mapped[bool | None] = mapped_column(Boolean)

    def public(self, full: bool = False) -> dict:
        d = {"id": self.id, "message_id": self.message_id, "integration_id": self.integration_id,
             "status": self.status, "maker": self.maker, "maker_comment": self.maker_comment,
             "created_at": self.created_at.isoformat() if self.created_at else None, "checker": self.checker,
             "checker_comment": self.checker_comment,
             "decided_at": self.decided_at.isoformat() if self.decided_at else None,
             "result_message_id": self.result_message_id, "result_ok": self.result_ok}
        if full:
            d.update({"original_payload": self.original_payload, "edited_payload": self.edited_payload})
        return d


class MappingMemory(Base):
    """Field pairs from approved integrations, used to improve mapping suggestions."""
    __tablename__ = "mapping_memory"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    src_key: Mapped[str] = mapped_column(String(256), index=True)
    tgt_key: Mapped[str] = mapped_column(String(256), index=True)
    src_path: Mapped[str] = mapped_column(String(512))
    tgt_path: Mapped[str] = mapped_column(String(512))
    integration_id: Mapped[str] = mapped_column(String(64))
    uses: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    integration_id: Mapped[str | None] = mapped_column(String(64))      # None = all integrations
    kind: Mapped[str] = mapped_column(String(32))     # failures | failure_rate | dead_letters | no_traffic | sla
    threshold: Mapped[float] = mapped_column(Float, default=1)
    window_minutes: Mapped[int] = mapped_column(Integer, default=15)
    min_messages: Mapped[int | None] = mapped_column(Integer, default=10)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=60)
    channels: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(128))
    last_fired_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_message: Mapped[str | None] = mapped_column(Text)

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "integration_id": self.integration_id, "kind": self.kind,
                "threshold": self.threshold, "window_minutes": self.window_minutes, "min_messages": self.min_messages,
                "cooldown_minutes": self.cooldown_minutes, "channels": self.channels, "enabled": self.enabled,
                "last_fired_at": self.last_fired_at.isoformat() if self.last_fired_at else None,
                "last_message": self.last_message}


class SlaEvent(Base):
    """An SLA turning amber or breached (roadmap item 30); one per integration, SLA, period and level."""
    __tablename__ = "sla_events"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    sla_key: Mapped[str] = mapped_column(String(120))          # delivery | arrival:<name>
    period: Mapped[str] = mapped_column(String(20), index=True)  # day (arrival) or hour (delivery)
    level: Mapped[str] = mapped_column(String(10))             # amber | breached
    text: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    alerted: Mapped[str | None] = mapped_column(Text)          # channel results


class RegressionRun(Base):
    """Roadmap item 28: stored real messages rerun through the live and the proposed configuration."""
    __tablename__ = "regression_runs"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    change_id: Mapped[int | None] = mapped_column(Integer, index=True)
    batch_id: Mapped[str | None] = mapped_column(String(36), index=True)    # runs started together
    status: Mapped[str] = mapped_column(String(12), default="running")    # queued | running | done | failed
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    progress: Mapped[dict | None] = mapped_column(JSON)       # {"done": n, "total": n} while running
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    summary: Mapped[dict | None] = mapped_column(JSON)
    results: Mapped[list | None] = mapped_column(JSON)        # messages that differ (capped)
    error: Mapped[str | None] = mapped_column(Text)

    def duration_ms(self) -> int | None:
        if not self.started_at:
            return None
        start = self.started_at if self.started_at.tzinfo else self.started_at.replace(tzinfo=timezone.utc)
        end = self.finished_at or datetime.now(timezone.utc)
        end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
        return max(0, int((end - start).total_seconds() * 1000))

    def public(self, with_results: bool = False) -> dict:
        d = {"id": self.id, "integration_id": self.integration_id, "change_id": self.change_id, "status": self.status,
             "batch_id": self.batch_id, "created_by": self.created_by,
             "created_at": self.created_at.isoformat() if self.created_at else None,
             "started_at": self.started_at.isoformat() if self.started_at else None,
             "finished_at": self.finished_at.isoformat() if self.finished_at else None,
             "duration_ms": self.duration_ms(), "progress": self.progress,
             "summary": self.summary or {}, "error": self.error}
        if with_results:
            d["results"] = self.results or []
        return d


class RegressionCase(Base):
    """A saved test message for an integration: its input and the output it must keep producing."""
    __tablename__ = "regression_cases"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    payload: Mapped[str] = mapped_column(Text)
    expected: Mapped[dict | None] = mapped_column(JSON)       # {"ok", "stage", "error", "values" | "routes"}
    source_message_id: Mapped[str | None] = mapped_column(String(36))
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)

    def public(self) -> dict:
        return {"id": self.id, "integration_id": self.integration_id, "name": self.name,
                "source_message_id": self.source_message_id, "created_by": self.created_by,
                "created_at": self.created_at.isoformat() if self.created_at else None,
                "expected_ok": bool((self.expected or {}).get("ok"))}


class BusinessMetric(Base):
    """Business measures taken from a processed message (roadmap item 31): one row per kind and currency."""
    __tablename__ = "business_metrics"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(36), index=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    tenant: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(40), index=True)         # e.g. Payments, Invoices, Orders
    currency: Mapped[str | None] = mapped_column(String(3))
    count: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[float | None] = mapped_column(Numeric(24, 6))
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)


class FormatEntry(Base):
    """One version of a message format in the customer's own format directory."""
    __tablename__ = "format_entries"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    key: Mapped[str] = mapped_column(String(200), index=True)        # family + version
    family: Mapped[str] = mapped_column(String(160), index=True)     # standard + message type
    standard: Mapped[str] = mapped_column(String(120))               # e.g. ISO 20022 (CBPR+)
    message_type: Mapped[str] = mapped_column(String(120))           # e.g. pacs.008.001.08
    version: Mapped[str] = mapped_column(String(60))                 # e.g. SR2025
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending")  # pending|active|retired|rejected
    definition_type: Mapped[str] = mapped_column(String(20))         # xsd|json_schema|template|sample
    format: Mapped[str | None] = mapped_column(String(8))            # json|xml|csv|txt (message syntax)
    options: Mapped[dict | None] = mapped_column(JSON)               # e.g. {namespace: ...}
    root_element: Mapped[str | None] = mapped_column(String(200))
    source_name: Mapped[str | None] = mapped_column(String(255))
    source_content: Mapped[str | None] = mapped_column(Text)         # text, or base64 for spreadsheets
    source_encoding: Mapped[str] = mapped_column(String(10), default="text")
    content_sha: Mapped[str] = mapped_column(String(64))
    fields: Mapped[list] = mapped_column(JSON)
    field_count: Mapped[int] = mapped_column(Integer, default=0)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    uploaded_by: Mapped[str] = mapped_column(String(128))
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    approved_by: Mapped[str | None] = mapped_column(String(128))
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    retired_by: Mapped[str | None] = mapped_column(String(128))
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class FormatChange(Base):
    """Maker-checker request on the format directory: add, edit (details) or retire an entry."""
    __tablename__ = "format_changes"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    entry_id: Mapped[int] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(10))                  # add|edit|retire|restore
    payload: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), index=True, default="pending")  # pending|approved|rejected|withdrawn
    requested_by: Mapped[str] = mapped_column(String(128))
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    comment: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(128))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    decision_comment: Mapped[str | None] = mapped_column(Text)


class ReferenceTableVersion(Base):
    """One version of a reference table (FX rates, tax codes, code maps) used by mappings (roadmap item 16).
    Uploads and retirements are maker-checker requests: status pending until a second person decides."""
    __tablename__ = "reference_tables"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    action: Mapped[str] = mapped_column(String(10), default="upload")     # upload | retire
    status: Mapped[str] = mapped_column(String(12), index=True, default="pending")  # pending|active|retired|rejected|withdrawn|done
    description: Mapped[str | None] = mapped_column(Text)
    key_columns: Mapped[list] = mapped_column(JSON, default=list)
    columns: Mapped[list] = mapped_column(JSON, default=list)
    rows: Mapped[list] = mapped_column("rows", JSON, default=list, quote=True)   # ROWS is reserved in Oracle
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    source_name: Mapped[str | None] = mapped_column(String(255))
    requested_by: Mapped[str] = mapped_column(String(128))
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    comment: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(128))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    decision_comment: Mapped[str | None] = mapped_column(Text)


class MatchJob(Base):
    """Two record lists compared (roadmap item 22): pairs with scores, review decisions, golden records."""
    __tablename__ = "match_jobs"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict] = mapped_column(JSON)              # fields, thresholds, keys, survivorship
    left_name: Mapped[str] = mapped_column(String(255))
    right_name: Mapped[str] = mapped_column(String(255))
    left_rows: Mapped[list] = mapped_column(JSON)
    right_rows: Mapped[list] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)              # pairs (with status and decisions), unmatched
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)


class IntegrationState(Base):
    """Runtime state per integration, shared by every instance: where its polling source (database, folder, e-mail,
    API, SFTP) has got to and who is polling it now, and the earliest time its next queued message may start (the
    rate limit, item 48)."""
    __tablename__ = "integration_state"

    integration_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    watermark: Mapped[str | None] = mapped_column(Text)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    missed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())   # a scheduled run no instance made in time
    next_slot: Mapped[datetime | None] = mapped_column(UTCDateTime())   # rate limit: the next message's earliest start



class FormatComparison(Base):
    """A gap analysis of a user's own format against a directory entry."""
    __tablename__ = "format_comparisons"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    entry_id: Mapped[int] = mapped_column(Integer, index=True)
    direction: Mapped[str] = mapped_column(String(24))               # to_directory | from_directory
    user_source_name: Mapped[str] = mapped_column(String(255))
    user_format: Mapped[str | None] = mapped_column(String(8))
    user_options: Mapped[dict | None] = mapped_column(JSON)
    user_sample: Mapped[str | None] = mapped_column(Text)
    report: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    integration_id: Mapped[str | None] = mapped_column(String(64))   # draft integration made from it
    spec_id: Mapped[int | None] = mapped_column(Integer)


class DriftFinding(Base):
    """A change in the shape of the messages an integration receives (roadmap item 39)."""
    __tablename__ = "drift_findings"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))                 # missing | new
    path: Mapped[str] = mapped_column(String(400))
    baseline_rate: Mapped[float] = mapped_column(Float, default=0.0)
    recent_rate: Mapped[float] = mapped_column(Float, default=0.0)
    detail: Mapped[dict | None] = mapped_column(JSON)            # counts, suggestion, affected integrations
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)   # open | dismissed | resolved
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    decided_by: Mapped[str | None] = mapped_column(String(128))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    note: Mapped[str | None] = mapped_column(Text)

    def public(self) -> dict:
        return {"id": self.id, "integration": self.integration_id, "kind": self.kind, "path": self.path,
                "baseline_rate": self.baseline_rate, "recent_rate": self.recent_rate, "detail": self.detail or {},
                "status": self.status, "first_seen": self.first_seen.isoformat() if self.first_seen else None,
                "last_seen": self.last_seen.isoformat() if self.last_seen else None,
                "decided_by": self.decided_by, "note": self.note,
                "decided_at": self.decided_at.isoformat() if self.decided_at else None}


class ReconDefinition(Base):
    """A reconciliation of two systems (roadmap item 50): where each side's records come from, how they are matched
    and compared, who wins, and how fixes are sent. The definition itself is the YAML in `content`."""
    __tablename__ = "reconciliations"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    content: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(128))
    updated_by: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class ReconRun(Base):
    """One run of a reconciliation: counts, and the differences found with the decision and fix for each."""
    __tablename__ = "reconciliation_runs"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    recon_id: Mapped[int] = mapped_column(Integer, index=True)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")      # manual | schedule
    status: Mapped[str] = mapped_column(String(16), default="running")      # running | done | failed
    started_by: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    summary: Mapped[dict | None] = mapped_column(JSON)
    differences: Mapped[list | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)


class ReplayJob(Base):
    """A replay (roadmap item 34): stored messages from a source system in a date range, run again through one or
    more target integrations (a new system C, later D) in the background, batch by batch. Each replayed message is a
    normal message (channel 'replay') linked to its original."""
    __tablename__ = "replay_jobs"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), default="replay")          # replay | check (map only, deliver nothing)
    source_system: Mapped[str | None] = mapped_column(String(200))
    sources: Mapped[list] = mapped_column(JSON, default=list)                # integration ids
    targets: Mapped[list] = mapped_column(JSON, default=list)                # integration ids
    date_from: Mapped[datetime] = mapped_column(UTCDateTime())
    date_to: Mapped[datetime] = mapped_column(UTCDateTime())
    statuses: Mapped[list] = mapped_column(JSON, default=list)
    batch_size: Mapped[int] = mapped_column(Integer, default=200)
    rate_per_second: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued|running|paused|done|cancelled|failed
    total: Mapped[int] = mapped_column(Integer, default=0)
    processed: Mapped[int] = mapped_column(Integer, default=0)               # originals looked at
    sent: Mapped[int] = mapped_column(Integer, default=0)                    # replayed (or mapped, for a check) fine
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)                 # already replayed to that target
    no_payload: Mapped[int] = mapped_column(Integer, default=0)              # input not stored or purged
    cursor_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    cursor_id: Mapped[str | None] = mapped_column(String(36))
    summary: Mapped[dict | None] = mapped_column(JSON)                       # failures by cause, per target
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    def public(self) -> dict:
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return {"id": self.id, "mode": self.mode, "source_system": self.source_system, "sources": self.sources or [],
                "targets": self.targets or [], "date_from": iso(self.date_from), "date_to": iso(self.date_to),
                "statuses": self.statuses or [], "batch_size": self.batch_size, "rate_per_second": self.rate_per_second,
                "status": self.status, "total": self.total, "processed": self.processed, "sent": self.sent,
                "failed": self.failed, "skipped": self.skipped, "no_payload": self.no_payload,
                "summary": self.summary or {}, "note": self.note, "created_by": self.created_by,
                "created_at": iso(self.created_at), "started_at": iso(self.started_at),
                "finished_at": iso(self.finished_at)}


class ApiDefinitionCopy(Base):
    """The partner's API definition for an integration (roadmap item 39): the version it was built on (baseline)
    and the one last fetched or uploaded (latest)."""
    __tablename__ = "api_definitions"

    integration_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)          # baseline | latest
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))                            # openapi | wsdl
    source: Mapped[str] = mapped_column(String(16))                          # url | upload
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    fetched_by: Mapped[str | None] = mapped_column(String(128))


class ComplianceRun(Base):
    """One continuous-compliance check: every running integration against what was approved and signed."""
    __tablename__ = "compliance_runs"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    trigger: Mapped[str] = mapped_column(String(16), default="nightly")       # nightly | manual
    started_by: Mapped[str | None] = mapped_column(String(128))
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    summary: Mapped[dict | None] = mapped_column(JSON)                        # counts by status
    results: Mapped[list | None] = mapped_column(JSON)                        # one entry per integration
    alerted: Mapped[list | None] = mapped_column(JSON)                        # channels the alert went to

    def public(self, with_results: bool = False) -> dict:
        d = {"id": self.id, "trigger": self.trigger, "started_by": self.started_by,
             "at": self.at.isoformat() if self.at else None, "summary": self.summary or {},
             "alerted": self.alerted or []}
        if with_results:
            d["results"] = self.results or []
        return d


class ProtectionRule(Base):
    """A field to protect (encrypt in stored copies, show masked), chosen on the Protected fields screen."""
    __tablename__ = "protection_rules"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    field: Mapped[str] = mapped_column(String(128), index=True)
    scope: Mapped[str] = mapped_column(String(16), default="all")          # all | integrations | message
    integrations: Mapped[list | None] = mapped_column(JSON)
    message_id: Mapped[str | None] = mapped_column(String(36), index=True)
    note: Mapped[str | None] = mapped_column(Text)
    apply_stored: Mapped[bool] = mapped_column(Boolean, default=False)
    backfill: Mapped[dict | None] = mapped_column(JSON)                    # status, done, total, changed
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    removed_by: Mapped[str | None] = mapped_column(String(128))
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    def public(self) -> dict:
        return {"id": self.id, "field": self.field, "scope": self.scope, "integrations": self.integrations or [],
                "message_id": self.message_id, "note": self.note, "apply_stored": self.apply_stored,
                "backfill": self.backfill, "active": self.active, "created_by": self.created_by,
                "created_at": self.created_at.isoformat() if self.created_at else None,
                "removed_by": self.removed_by,
                "removed_at": self.removed_at.isoformat() if self.removed_at else None}


class GlossaryTerm(Base):
    """A business term and the field names it covers (roadmap item 44), e.g. "Customer legal name" ←
    Dbtr.Nm, CustomerName, ClientName."""
    __tablename__ = "glossary_terms"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    term: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    definition: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str | None] = mapped_column(String(160))
    fields: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    updated_by: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    def public(self) -> dict:
        return {"id": self.id, "term": self.term, "definition": self.definition, "owner": self.owner,
                "fields": self.fields or [], "created_by": self.created_by,
                "created_at": self.created_at.isoformat() if self.created_at else None,
                "updated_by": self.updated_by,
                "updated_at": self.updated_at.isoformat() if self.updated_at else None}


class ConfigFile(Base):
    """The running integration configurations and their side files (XSLT), held in the database so any number of
    instances can run without shared storage (roadmap item 48.1). Each instance keeps a private copy on local disk
    and refreshes it when `generation` moves on. Deleted files stay as rows with deleted=True."""
    __tablename__ = "config_files"

    path: Mapped[str] = mapped_column(String(255), primary_key=True)      # e.g. pay.yaml, xslt/camt053.xsl
    kind: Mapped[str] = mapped_column(String(16), default="integration")  # integration | side
    integration_id: Mapped[str | None] = mapped_column(String(128), index=True)
    content: Mapped[str] = mapped_column(Text)
    sha: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(Integer, index=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str | None] = mapped_column(String(32))               # approval, restore, folder, upload, direct
    updated_by: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)


class QueueItem(Base):
    """A message accepted now and processed later, its payload encrypted with the data key and deleted once the
    message has been processed: in the queue (item 48: absorb peaks; status ready | claimed), or waiting for the
    steps it depends on (item 18; status waiting, with what it still needs and its deadline)."""
    __tablename__ = "queue_items"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(36), index=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=5)
    order_key: Mapped[str | None] = mapped_column(String(256))
    payload: Mapped[str] = mapped_column(Text)                     # encrypted, base64 inside
    headers: Mapped[dict | None] = mapped_column(JSON)
    channel: Mapped[str] = mapped_column(String(16), default="http")
    created_by: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="ready", index=True)   # ready | claimed | waiting
    enqueued_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claimed_by: Mapped[str | None] = mapped_column(String(128))
    claimed_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    needs: Mapped[dict | None] = mapped_column(JSON)               # waiting: {integration: [keys]} not delivered yet
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # waiting: fails (or is released) after this


class FlowKey(Base):
    """A record a message carried, on an integration other steps depend on (roadmap item 18): e.g. account A-17 in
    message 42 of crm-accounts. The record counts as delivered while that message's status is a successful one."""
    __tablename__ = "flow_keys"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    integration_id: Mapped[str] = mapped_column(String(64))
    flow_key: Mapped[str] = mapped_column(String(256))
    message_id: Mapped[str] = mapped_column(String(36), index=True)
    done: Mapped[bool] = mapped_column(Boolean, default=False)   # its message was delivered
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)

    __table_args__ = (Index("ix_flow_keys_integration_key", "integration_id", "flow_key"),)


class MergeWindow(Base):
    """A merge window (roadmap item 18): records of mapped messages wait here until it closes, then one output is
    built and delivered. open_key is the integration id while the window is open (unique, so one open window per
    integration), and empty once it closes."""
    __tablename__ = "merge_windows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    open_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    config_text: Mapped[str] = mapped_column(Text)                  # settings the window opened with
    config_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)   # open | closing | closed | empty | failed
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    closes_at: Mapped[datetime | None] = mapped_column(UTCDateTime())      # next deadline from every_minutes / at
    last_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    close_reason: Mapped[str | None] = mapped_column(String(64))
    count: Mapped[int] = mapped_column(Integer, default=0)
    records: Mapped[int] = mapped_column(Integer, default=0)
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    output_message_id: Mapped[str | None] = mapped_column(String(36))
    error: Mapped[str | None] = mapped_column(Text)
    closed_by: Mapped[str | None] = mapped_column(String(128))


class MergeItem(Base):
    """One message's records in a window, encrypted with the data key; deleted once the output is built."""
    __tablename__ = "merge_items"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)   # arrival order
    window_id: Mapped[str] = mapped_column(String(36), index=True)
    message_id: Mapped[str] = mapped_column(String(36), index=True)
    records: Mapped[int] = mapped_column(Integer, default=1)
    payload: Mapped[str | None] = mapped_column(Text)              # encrypted JSON list of records; None once built
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)


class LargeFile(Base):
    """One very large file being processed chunk by chunk (roadmap item 20). The checkpoint is the last chunk
    recorded in large_file_chunks; the configuration is pinned when the file is registered."""
    __tablename__ = "large_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    message_id: Mapped[str | None] = mapped_column(String(36), index=True)
    config_text: Mapped[str] = mapped_column(Text)              # the approved configuration at registration
    source_kind: Mapped[str] = mapped_column(String(16))        # folder | sftp | upload
    source_ref: Mapped[str] = mapped_column(Text)               # path, remote path or store key
    name: Mapped[str] = mapped_column(String(255))
    size: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True, default="waiting")
    # waiting | fetching | running | paused | reconciling | delivering | completed | partly_delivered | failed | cancelled
    duplicate_of: Mapped[str | None] = mapped_column(String(36))
    chunks_done: Mapped[int] = mapped_column(Integer, default=0)
    chunks_delivered: Mapped[int] = mapped_column(Integer, default=0)
    bytes_done: Mapped[int] = mapped_column(BigInteger, default=0)
    records_in: Mapped[int] = mapped_column(BigInteger, default=0)
    records_ok: Mapped[int] = mapped_column(BigInteger, default=0)
    records_bad: Mapped[int] = mapped_column(BigInteger, default=0)
    totals: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    output_ref: Mapped[str | None] = mapped_column(Text)
    claimed_by: Mapped[str | None] = mapped_column(String(128))
    claimed_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class LargeFileChunk(Base):
    """A processed chunk: where it starts and ends in the file, its counts and totals, and its stored output."""
    __tablename__ = "large_file_chunks"

    file_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    start_offset: Mapped[int] = mapped_column(BigInteger)
    end_offset: Mapped[int] = mapped_column(BigInteger)
    first_line: Mapped[int] = mapped_column(BigInteger)
    records: Mapped[int] = mapped_column(Integer)
    ok: Mapped[int] = mapped_column(Integer)
    bad: Mapped[int] = mapped_column(Integer)
    totals: Mapped[dict | None] = mapped_column(JSON)
    output_ref: Mapped[str | None] = mapped_column(Text)
    output_sha256: Mapped[str | None] = mapped_column(String(64))
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)


class SchedulerLease(Base):
    """Which Parley process runs the background jobs (roadmap item 48.2). One row; the holder renews it every few
    seconds, and another process takes over when it expires (the holder stopped or lost the database)."""
    __tablename__ = "scheduler_lease"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)      # "jobs"
    holder: Mapped[str | None] = mapped_column(String(128))              # host:pid:random
    acquired_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class JobState(Base):
    """When each background job last ran, on which process, and how it went (roadmap item 48.2)."""
    __tablename__ = "job_state"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    every_seconds: Mapped[int] = mapped_column(Integer, default=60)
    last_started: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_finished: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_error: Mapped[str | None] = mapped_column(Text)
    last_ms: Mapped[int | None] = mapped_column(Integer)
    runs: Mapped[int] = mapped_column(Integer, default=0)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    holder: Mapped[str | None] = mapped_column(String(128))


class AppLock(Base):
    """Named locks for Oracle (see dblock.py): a row locked with SELECT ... FOR UPDATE. Unused elsewhere."""
    __tablename__ = "app_locks"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)


class AuditEvent(Base):
    """Tamper-evident audit log: each row's hash covers the previous row's hash."""
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(128), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str | None] = mapped_column(String(256), index=True)
    detail: Mapped[dict | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)


class Instance(Base):
    """A running Parley process, seen every 30 seconds; the licence counts the hosts (item 11)."""
    __tablename__ = "instances"

    id: Mapped[str] = mapped_column(String(160), primary_key=True)          # host:pid:random
    host: Mapped[str] = mapped_column(String(128))
    version: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime())
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    full_name: Mapped[str | None] = mapped_column(String(128))
    email: Mapped[str | None] = mapped_column(String(256))
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="viewer")   # viewer | operator | admin
    tenant: Mapped[str | None] = mapped_column(String(64))             # reserved for per-tenant access
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # two-factor authentication (TOTP); secrets are encrypted at rest
    totp_enabled: Mapped[bool | None] = mapped_column(Boolean, default=False)
    totp_secret: Mapped[str | None] = mapped_column(Text)
    totp_pending_secret: Mapped[str | None] = mapped_column(Text)
    totp_last_step: Mapped[int | None] = mapped_column(Integer)
    recovery_codes: Mapped[list | None] = mapped_column(JSON)          # sha256 hashes, removed when used
    auth_source: Mapped[str | None] = mapped_column(String(16), default="local")   # local | sso
    language: Mapped[str | None] = mapped_column(String(16))       # screens' language (item 57.7); empty: English

    def public(self) -> dict:
        return {"id": self.id, "username": self.username, "full_name": self.full_name, "email": self.email,
                "role": self.role, "active": self.active, "must_change_password": self.must_change_password,
                "totp_enabled": bool(self.totp_enabled), "auth_source": self.auth_source or "local",
                "created_at": self.created_at.isoformat() if self.created_at else None,
                "last_login_at": self.last_login_at.isoformat() if self.last_login_at else None}


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(256))
    # agent tokens (item 52) are long-lived sessions of kind "agent", used only at /mcp
    kind: Mapped[str | None] = mapped_column(String(16), default="web")        # web | agent
    name: Mapped[str | None] = mapped_column(String(80))
    scope: Mapped[str | None] = mapped_column(String(16))                       # read | propose
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


_kwargs = {"pool_pre_ping": True}
if settings.DATABASE_URL.startswith("sqlite"):
    _kwargs["connect_args"] = {"check_same_thread": False}
elif settings.DB_SCHEMA and settings.DATABASE_URL.startswith("postgresql"):
    # a connection option, not SET search_path: SET is transactional and the pool's rollback would undo it
    _kwargs["connect_args"] = {"options": f"-csearch_path={settings.DB_SCHEMA}"}
elif settings.DATABASE_URL.startswith("mssql"):
    # text columns as VARCHAR(max), not the deprecated TEXT type; times sent as DATETIME2 (not rounded to 3 ms)
    _kwargs["deprecate_large_types"] = True
    if "+pymssql" in settings.DATABASE_URL:
        _kwargs["connect_args"] = {"use_datetime2": True}
engine = create_engine(settings.DATABASE_URL, **_kwargs)

if "+pymssql" in settings.DATABASE_URL:
    from .dbtypes import keep_backslash_line_ends as _keep

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _sqlserver_literals(conn, cursor, statement, parameters, context, executemany):  # pragma: no cover
        return statement, _keep(parameters)

if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _):  # pragma: no cover
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

if settings.DB_SCHEMA:
    import re as _re
    if not _re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,127}", settings.DB_SCHEMA):
        raise RuntimeError("UT_DB_SCHEMA must be a plain schema name (letters, digits, _ and $)")

    @event.listens_for(engine, "connect")
    def _schema(conn, _):  # pragma: no cover - needs PostgreSQL or Oracle
        cur = conn.cursor()
        if engine.dialect.name == "oracle":         # not transactional: lasts for the session
            cur.execute(f"ALTER SESSION SET CURRENT_SCHEMA = {settings.DB_SCHEMA}")
        cur.close()

if engine.dialect.name == "oracle":
    @event.listens_for(engine, "connect")
    def _oracle_booleans(conn, _):  # pragma: no cover
        # The tables are made for 19c (true/false as SMALLINT 0/1); keep reading them that way on 23ai too.
        engine.dialect.supports_native_boolean = False

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def _auto_migrate(eng=None, metadata=None) -> None:
    """Add columns that newer versions introduced to tables that already exist.
    Only ever ADDs nullable columns, so it is safe to run on every start.
    Used once, to bring a database made before upgrades existed (item 10) up to the 1.1.0 baseline."""
    log = logging.getLogger("ut.db")
    eng = eng or engine
    insp = inspect(eng)
    existing_tables = set(insp.get_table_names())
    with eng.begin() as conn:
        for table in (metadata or Base.metadata).sorted_tables:
            if table.name not in existing_tables:
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl_type = col.type.compile(dialect=eng.dialect)
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl_type}'))
                log.info("added column %s.%s", table.name, col.name)


def init_db() -> None:
    """Bring the database to this release's version (deployment/database/migrations, item 10)."""
    import os
    if engine.dialect.name == "sqlite" and os.getenv("PARLEY_ENV", "").lower() in ("production", "prod"):
        raise RuntimeError("PARLEY_ENV is production but the database is SQLite: set UT_DATABASE_URL to the "
                           "PostgreSQL or Oracle database (put the address in quotes if it contains &)")
    from . import dbmigrate
    dbmigrate.ensure(engine)
