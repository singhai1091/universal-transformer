"""Message store. Every request, its transformed form, the target's response and
the response returned to the caller are kept for issue analysis and resend."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import settings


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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    created_by: Mapped[str | None] = mapped_column(String(128))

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
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "created_by": self.created_by,
        }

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


class MessageEvent(Base):
    __tablename__ = "message_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    event: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str | None] = mapped_column(Text)
    message: Mapped[Message] = relationship(back_populates="events")


class IntegrationVersion(Base):
    """Audit trail of every config change made through the API/UI."""
    __tablename__ = "integration_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    integration_id: Mapped[str] = mapped_column(String(64), index=True)
    content: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(16), default="save")
    changed_by: Mapped[str | None] = mapped_column(String(128))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    full_name: Mapped[str | None] = mapped_column(String(128))
    email: Mapped[str | None] = mapped_column(String(256))
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="viewer")   # viewer | operator | admin
    tenant: Mapped[str | None] = mapped_column(String(64))             # reserved for per-tenant access
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def public(self) -> dict:
        return {"id": self.id, "username": self.username, "full_name": self.full_name, "email": self.email,
                "role": self.role, "active": self.active, "must_change_password": self.must_change_password,
                "created_at": self.created_at.isoformat() if self.created_at else None,
                "last_login_at": self.last_login_at.isoformat() if self.last_login_at else None}


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(256))


_kwargs = {"pool_pre_ping": True}
if settings.DATABASE_URL.startswith("sqlite"):
    _kwargs["connect_args"] = {"check_same_thread": False}
engine = create_engine(settings.DATABASE_URL, **_kwargs)

if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _):  # pragma: no cover
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)
