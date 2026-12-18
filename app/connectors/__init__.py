"""Connectors deliver transformed messages to target systems and consume
messages from queues. Adding a new transport (IBM MQ, SQS, Azure Service Bus...)
means writing one class with `send()` and registering it in OUTBOUND / INBOUND.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..schemas import Endpoint


@dataclass
class DeliveryResult:
    status: int | None
    body: str | None
    content_type: str | None = None
    headers: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status is None or 200 <= self.status < 300


def body_bytes(payload: str, content_type: str | None) -> bytes:
    """What goes on the wire: base64 output (binary formats) decoded, text in the charset the content type names
    (target.options.encoding, item 19), else UTF-8."""
    ct = content_type or ""
    if ct.endswith(";base64"):
        import base64
        return base64.b64decode(payload)
    import re
    m = re.search(r"charset=([A-Za-z0-9_.:-]+)", ct)
    return payload.encode(m.group(1) if m else "utf-8")


class DeliveryError(Exception):
    def __init__(self, message: str, result: DeliveryResult | None = None, retryable: bool = True):
        super().__init__(message)
        self.result = result
        self.retryable = retryable


def deliver(endpoint: Endpoint, payload: str, content_type: str, headers: dict | None = None) -> DeliveryResult:
    if endpoint.type == "none":
        return DeliveryResult(status=None, body=None)
    if endpoint.type == "http":
        from .http import send
    elif endpoint.type == "kafka":
        from .kafka import send
    elif endpoint.type == "rabbitmq":
        from .rabbitmq import send
    elif endpoint.type == "database":
        from .database import send
    elif endpoint.type == "folder":
        from .folder import send
    elif endpoint.type == "sftp":
        from .sftp import send
    else:  # pragma: no cover
        raise DeliveryError(f"Unknown outbound type {endpoint.type}", retryable=False)
    return send(endpoint, payload, content_type, headers or {})
