"""RabbitMQ / AMQP connector (pika). Install with: pip install pika"""
from __future__ import annotations

import logging
from typing import Callable

from ..schemas import Endpoint
from . import DeliveryError, body_bytes, DeliveryResult
from .. import secret_store

log = logging.getLogger("ut.rabbitmq")


def _connect(ep: Endpoint):
    try:
        import pika  # type: ignore
    except ImportError as e:  # pragma: no cover
        raise DeliveryError("pika is not installed (pip install pika)", retryable=False) from e
    url = secret_store.get(ep.amqp_url_env) or "amqp://guest:guest@localhost:5672/"
    return pika, pika.BlockingConnection(pika.URLParameters(url))


def send(ep: Endpoint, payload: str, content_type: str, headers: dict) -> DeliveryResult:
    pika, conn = _connect(ep)
    try:
        ch = conn.channel()
        ch.confirm_delivery()
        if ep.queue:
            ch.queue_declare(queue=ep.queue, durable=True)
        ch.basic_publish(
            exchange=ep.exchange, routing_key=ep.routing_key or ep.queue or "",
            body=body_bytes(payload, content_type),
            properties=pika.BasicProperties(content_type=content_type, delivery_mode=2,
                                            correlation_id=headers.get("correlation_id"),
                                            headers={k: str(v) for k, v in headers.items()}),
            mandatory=True,
        )
    except Exception as e:  # noqa: BLE001
        raise DeliveryError(f"RabbitMQ publish failed: {e}") from e
    finally:
        conn.close()
    return DeliveryResult(status=None, body=None)


def consume(ep: Endpoint, handler: Callable[[bytes, dict], str | None], stop) -> None:
    pika, conn = _connect(ep)
    ch = conn.channel()
    ch.queue_declare(queue=ep.queue, durable=True)
    ch.basic_qos(prefetch_count=10)
    log.info("RabbitMQ consumer on %s", ep.queue)
    try:
        for method, props, body in ch.consume(ep.queue, inactivity_timeout=1.0):
            if stop.is_set():
                break
            if method is None:
                continue
            hdrs = dict(props.headers or {})
            if props.correlation_id:
                hdrs["correlation_id"] = props.correlation_id
            reply = handler(body, hdrs)
            reply_to = props.reply_to or ep.reply_queue
            if reply is not None and reply_to:
                ch.basic_publish("", reply_to, reply.encode(),
                                 pika.BasicProperties(correlation_id=props.correlation_id))
            ch.basic_ack(method.delivery_tag)
    finally:
        conn.close()
