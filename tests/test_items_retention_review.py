"""Table review (22 Dec 2026): retention leaves messages in progress alone and clears every copy of a payload."""
from datetime import datetime, timedelta, timezone

from app import retention
from app.db import Message, SessionLocal


def _old(db, mid, status, **cols):
    m = Message(id=mid, integration_id="ret-review", status=status, channel="http",
                created_at=datetime.now(timezone.utc) - timedelta(days=400), request_payload="{}", **cols)
    db.add(m)


def test_messages_in_progress_are_left_alone_and_every_payload_copy_is_cleared(client, monkeypatch):
    monkeypatch.setattr(retention, "defaults", lambda: (30, None))
    with SessionLocal() as db:
        _old(db, "rr-done", "dead", extracted_payload='{"name": "Lim"}', dedup_text="lim mei ling 1 orchard",
             retry_payload="v1:secret")
        for st in ("waiting", "queued", "merging", "retry_scheduled", "awaiting_review"):
            _old(db, f"rr-{st}", st, retry_payload="v1:keep")
        db.commit()
    retention.run()
    with SessionLocal() as db:
        done = db.get(Message, "rr-done")
        assert done.payload_purged_at is not None
        assert (done.request_payload, done.extracted_payload, done.dedup_text, done.retry_payload) == (None,) * 4
        for st in ("waiting", "queued", "merging", "retry_scheduled", "awaiting_review"):
            m = db.get(Message, f"rr-{st}")
            assert m.payload_purged_at is None and m.retry_payload == "v1:keep" and m.request_payload == "{}"
    monkeypatch.setattr(retention, "defaults", lambda: (None, 30))
    retention.run()
    with SessionLocal() as db:
        assert db.get(Message, "rr-done") is None
        assert db.get(Message, "rr-waiting") is not None and db.get(Message, "rr-queued") is not None
