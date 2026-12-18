"""Kafka connector (confluent-kafka). Install with: pip install confluent-kafka"""
from __future__ import annotations

import logging
from typing import Callable

from ..schemas import Endpoint
from . import DeliveryError, body_bytes, DeliveryResult

log = logging.getLogger("ut.kafka")
_producers: dict[str, object] = {}


def _lib():
    try:
        import confluent_kafka  # type: ignore
    except ImportError as e:  # pragma: no cover
        raise DeliveryError("confluent-kafka is not installed (pip install confluent-kafka)", retryable=False) from e
    return confluent_kafka


def send(ep: Endpoint, payload: str, content_type: str, headers: dict) -> DeliveryResult:
    ck = _lib()
    if not (ep.bootstrap_servers and ep.topic):
        raise DeliveryError("kafka outbound needs bootstrap_servers and topic", retryable=False)
    prod = _producers.get(ep.bootstrap_servers)
    if prod is None:
        prod = ck.Producer({"bootstrap.servers": ep.bootstrap_servers, "enable.idempotence": True, "acks": "all"})
        _producers[ep.bootstrap_servers] = prod
    errors: list = []
    prod.produce(ep.topic, body_bytes(payload, content_type), key=headers.get("correlation_id"),
                 headers={"content-type": content_type, **{k: str(v) for k, v in headers.items()}},
                 on_delivery=lambda err, _msg: errors.append(err) if err else None)
    prod.flush(10)
    if errors:
        raise DeliveryError(f"Kafka delivery failed: {errors[0]}")
    return DeliveryResult(status=None, body=None)


def consume(ep: Endpoint, handler: Callable[[bytes, dict], str | None], stop) -> None:
    """Blocking consumer loop. Scale out by running more workers with the same group_id."""
    ck = _lib()
    consumer = ck.Consumer({
        "bootstrap.servers": ep.bootstrap_servers,
        "group.id": ep.group_id or "universal-transformer",
        "enable.auto.commit": False,
        "auto.offset.reset": "earliest",
    })
    consumer.subscribe([ep.topic])
    log.info("Kafka consumer on %s (%s)", ep.topic, ep.group_id)
    try:
        while not stop.is_set():
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                log.warning("Kafka error: %s", msg.error())
                continue
            hdrs = {k: (v.decode() if v else "") for k, v in (msg.headers() or [])}
            reply = handler(msg.value(), hdrs)
            if reply is not None and ep.reply_topic:
                send(Endpoint(type="kafka", bootstrap_servers=ep.bootstrap_servers, topic=ep.reply_topic),
                     reply, "application/octet-stream", {"correlation_id": hdrs.get("correlation_id", "")})
            consumer.commit(msg)  # at-least-once: commit after the message is stored and processed
    finally:
        consumer.close()
