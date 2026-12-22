"""Roadmap item 18 (second step): scheduled pick-ups, and waiting for a reply (e.g. a pain.001 answered by a
pain.002): linked both ways, accepted / rejected / pending / overdue, alerts, unmatched replies, resends."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import ops, pollers, replies, settings
from app.db import AlertRule, Message, IntegrationState, SessionLocal
from app.registry import ConfigError, registry
from app.schemas import PollSchedule
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

PAY_OUT = """id: {iid}
name: Payments out {iid}
inbound: {{type: http, auth: {{type: none}}}}
outbound: {outbound}
source: {{format: json}}
target: {{format: json}}
expect_reply: {{key: GrpHdr.MsgId, within_minutes: 60}}
{extra}
mapping:
  fields:
    - {{from: batch, to: GrpHdr.MsgId}}
    - {{from: total, to: GrpHdr.CtrlSum}}
"""

STATUS_IN = """id: {iid}
name: Payment status in {iid}
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: xml}}
target: {{format: json}}
reply_for:
  integration: {out}
  key: Document.CstmrPmtStsRpt.OrgnlGrpInfAndSts.OrgnlMsgId
  status: Document.CstmrPmtStsRpt.OrgnlGrpInfAndSts.GrpSts
  accepted: [ACCP, ACSC, ACTC]
  rejected: [RJCT]
  on_unmatched: {unmatched}
mapping:
  fields:
    - {{from: Document.CstmrPmtStsRpt.OrgnlGrpInfAndSts.OrgnlMsgId, to: original}}
    - {{from: Document.CstmrPmtStsRpt.OrgnlGrpInfAndSts.GrpSts, to: status}}
"""


def pain002(msg_id, status):
    return (f'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.10"><CstmrPmtStsRpt><GrpHdr>'
            f'<MsgId>STS-{msg_id}</MsgId></GrpHdr><OrgnlGrpInfAndSts><OrgnlMsgId>{msg_id}</OrgnlMsgId>'
            f'<OrgnlMsgNmId>pain.001.001.09</OrgnlMsgNmId><GrpSts>{status}</GrpSts></OrgnlGrpInfAndSts>'
            f'</CstmrPmtStsRpt></Document>')


@pytest.fixture(autouse=True)
def _no_alert_rules_left():
    """Alert rules made here are removed afterwards, so no later test sends to their (fictional) channels."""
    yield
    with SessionLocal() as db:
        db.query(AlertRule).filter(AlertRule.kind.in_(("reply_overdue", "reply_rejected"))).delete()
        db.commit()


def pair(client, out="rp-out", inn="rp-in", unmatched="keep", outbound="{type: none}", extra=""):
    apply_change(client, out, PAY_OUT.format(iid=out, outbound=outbound, extra=extra))
    apply_change(client, inn, STATUS_IN.format(iid=inn, out=out, unmatched=unmatched))
    return out, inn


def pay(client, iid, batch):
    r = client.post(f"/api/v1/ingest/{iid}", json={"batch": batch, "total": "100.00"})
    return r, r.headers.get("X-Message-Id")


def status(client, iid, batch, st):
    return client.post(f"/api/v1/ingest/{iid}", content=pain002(batch, st), headers={"Content-Type": "application/xml"})


def msg(client, mid):
    return client.get(f"/api/v1/messages/{mid}", headers=TOK).json()


def test_reply_links_both_ways_and_accepts(client):
    out, inn = pair(client)
    r, mid = pay(client, out, "B-001")
    assert r.status_code == 200 and msg(client, mid)["reply_status"] == "awaiting"
    s = status(client, inn, "B-001", "ACCP")
    assert s.status_code == 200 and s.json() == {"original": "B-001", "status": "ACCP"}
    o, rep = msg(client, mid), msg(client, s.headers["X-Message-Id"])
    assert (o["reply_status"], o["reply_link_id"]) == ("accepted", rep["id"])
    assert (rep["reply_status"], rep["reply_link_id"]) == ("reply", mid)
    assert any(e["event"] == "reply_received" and "accepted, status ACCP" in e["detail"] for e in o["events"])
    listed = client.get(f"/api/v1/messages?reply_status=accepted&integration={out}", headers=TOK).json()
    assert [m["id"] for m in listed["items"]] == [mid]


def test_interim_status_then_final_and_rejection_alert(client, monkeypatch):
    sent = []
    monkeypatch.setattr(ops, "send", lambda rule, text: sent.append((rule.kind, text)) or {"ok": True})
    out, inn = pair(client, "rp-out2", "rp-in2")
    with SessionLocal() as db:
        db.add(AlertRule(name="Rejected payments", kind="reply_rejected", threshold=1, window_minutes=60,
                         cooldown_minutes=60, channels=[{"type": "webhook", "url": "https://hooks.internal/x"}]))
        db.commit()
    _, a = pay(client, out, "B-010")
    _, b = pay(client, out, "B-011")
    status(client, inn, "B-010", "PDNG")
    assert msg(client, a)["reply_status"] == "pending"                        # answered, not final yet
    status(client, inn, "B-010", "ACSC")
    assert msg(client, a)["reply_status"] == "accepted"
    status(client, inn, "B-011", "RJCT")
    assert msg(client, b)["reply_status"] == "rejected"
    assert [k for k, _ in sent] == ["reply_rejected"] and "B-011 status RJCT" in sent[0][1]
    status(client, inn, "B-010", "RJCT")                                       # after a final one: noted only
    o = msg(client, a)
    assert o["reply_status"] == "accepted" and "already been recorded" in [
        e["detail"] for e in o["events"] if e["event"] == "reply_received"][-1]


def test_no_reply_in_time_is_overdue_and_a_late_reply_still_links(client, monkeypatch):
    sent = []
    monkeypatch.setattr(ops, "send", lambda rule, text: sent.append((rule.kind, text)) or {"ok": True})
    out, inn = pair(client, "rp-out3", "rp-in3")
    with SessionLocal() as db:
        db.add(AlertRule(name="No reply", kind="reply_overdue", integration_id=out, threshold=1, window_minutes=60,
                         cooldown_minutes=60, channels=[{"type": "webhook", "url": "https://hooks.internal/x"}]))
        db.commit()
    _, mid = pay(client, out, "B-020")
    assert replies.tick()["overdue"] == 0
    with SessionLocal() as db:
        db.get(Message, mid).reply_due_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert replies.tick()["overdue"] == 1 and replies.tick()["overdue"] == 0      # once
    assert msg(client, mid)["reply_status"] == "overdue"
    assert sent and sent[0][0] == "reply_overdue" and "B-020" in sent[0][1]
    assert client.get(f"/api/v1/replies/summary?integration={out}", headers=TOK).json() == {"overdue": 1}
    status(client, inn, "B-020", "ACCP")
    o = msg(client, mid)
    assert o["reply_status"] == "accepted" and "(late)" in [
        e["detail"] for e in o["events"] if e["event"] == "reply_received"][-1]


def test_unmatched_replies_are_kept_or_refused(client):
    out, inn = pair(client, "rp-out4", "rp-in4")
    s = status(client, inn, "NOPE-1", "ACCP")
    assert s.status_code == 200
    rep = msg(client, s.headers["X-Message-Id"])
    assert rep["reply_status"] == "unmatched"
    assert any(e["event"] == "reply_unmatched" and "no message from rp-out4" in e["detail"] for e in rep["events"])
    apply_change(client, "rp-in5", STATUS_IN.format(iid="rp-in5", out=out, unmatched="reject"))
    bad = status(client, "rp-in5", "NOPE-2", "ACCP")
    assert bad.status_code == 422 and "NOPE-2" in bad.text


def test_a_resent_original_takes_over_the_wait(client):
    out, inn = pair(client, "rp-out6", "rp-in6")
    _, first = pay(client, out, "B-030")
    r = client.post(f"/api/v1/messages/{first}/resend", headers=TOK, json={})
    second = r.json()["message_id"]
    assert msg(client, first)["reply_status"] == "superseded"
    status(client, inn, "B-030", "ACCP")
    assert msg(client, second)["reply_status"] == "accepted"
    with SessionLocal() as db:
        assert db.query(Message).filter(Message.reply_key == "B-030",
                                        Message.reply_status.in_(("awaiting", "pending", "overdue"))).count() == 0


def test_delivered_by_a_scheduled_retry_also_waits(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ROOTS", [tmp_path.resolve()])
    out, inn = pair(client, "rp-out7", "rp-in7", outbound="{type: folder, path: bank, filename: \"{correlation_id}.json\"}",
                    extra="retry: {max_attempts: 3, backoff_seconds: 5}")
    _, mid = pay(client, out, "B-040")
    m = msg(client, mid)
    assert m["status"] == "retry_scheduled" and m["reply_status"] is None          # not delivered: nothing to wait for
    (tmp_path / "bank").mkdir()
    with SessionLocal() as db:
        db.get(Message, mid).next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert ops.run_retries()["delivered"] == 1
    assert msg(client, mid)["reply_status"] == "awaiting"
    status(client, inn, "B-040", "ACTC")
    assert msg(client, mid)["reply_status"] == "accepted"


def test_a_key_missing_from_the_output_is_said(client):
    apply_change(client, "rp-out8", PAY_OUT.format(iid="rp-out8", outbound="{type: none}", extra="").replace(
        "expect_reply: {key: GrpHdr.MsgId", "expect_reply: {key: GrpHdr.Nope"))
    _, mid = pay(client, "rp-out8", "B-050")
    m = msg(client, mid)
    assert m["reply_status"] is None and any(e["event"] == "reply_not_expected" for e in m["events"])


def test_settings_that_cannot_work_are_refused(client):
    r = client.put("/api/v1/integrations/rp-x", headers=TOK, json={"content": STATUS_IN.format(
        iid="rp-x", out="no-such-integration", unmatched="keep")})
    assert r.status_code == 422 and "no-such-integration" in r.text
    with pytest.raises(ConfigError, match="one value"):
        registry.parse_text(PAY_OUT.format(iid="rp-y", outbound="{type: none}", extra="").replace(
            "key: GrpHdr.MsgId", "key: 'lines[*].id'"))


# ------------------------------------------------------------------ scheduled pick-ups
SG = timezone(timedelta(hours=8))


def test_slots_follow_days_times_and_time_zone():
    sch = PollSchedule(at=["18:00", "07:30"], days=["mon", "tue", "wed", "thu", "fri"])
    sat_noon = datetime(2026, 12, 19, 12, 0, tzinfo=SG)                            # a Saturday
    assert pollers.last_slot(sch, sat_noon) == datetime(2026, 12, 18, 18, 0, tzinfo=SG)
    assert pollers.next_slot(sch, sat_noon) == datetime(2026, 12, 21, 7, 30, tzinfo=SG)   # Monday morning
    mon = datetime(2026, 12, 21, 9, 0, tzinfo=SG)
    assert pollers.last_slot(sch, mon) == datetime(2026, 12, 21, 7, 30, tzinfo=SG)
    with pytest.raises(ValueError, match="HH:MM"):
        PollSchedule(at=["25:00"])


def test_scheduled_pick_up_runs_once_per_slot_and_a_missed_one_is_said(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ROOTS", [tmp_path.resolve()])
    (tmp_path / "eod").mkdir()
    apply_change(client, "rp-eod", """id: rp-eod
name: End of day statement
inbound: {type: folder, path: eod, pattern: "*.json", min_age_seconds: 0,
          schedule: {at: ["18:00"], timezone: Asia/Singapore, catch_up_minutes: 120}}
source: {format: json}
target: {format: json}
mapping:
  fields: [{from: a, to: b}]
""")
    integ = registry.get("rp-eod")
    clock = [datetime(2026, 12, 18, 17, 59, tzinfo=SG)]
    monkeypatch.setattr(pollers, "_now", lambda: clock[0])
    (tmp_path / "eod" / "s1.json").write_text('{"a": 1}')
    assert pollers.run_one(integ)["skipped"] == "not due"          # first look before any slot of today
    with SessionLocal() as db:                                     # as if it last ran yesterday evening
        st = db.get(IntegrationState, "rp-eod") or IntegrationState(integration_id="rp-eod")
        st.last_run_at = datetime(2026, 12, 17, 18, 0, tzinfo=SG)
        db.merge(st)
        db.commit()
    assert pollers.run_one(integ)["skipped"] == "not due"
    clock[0] = datetime(2026, 12, 18, 18, 0, 5, tzinfo=SG)
    assert pollers.run_one(integ)["messages"] == 1                 # 18:00: picked up
    clock[0] = datetime(2026, 12, 18, 18, 30, tzinfo=SG)
    assert pollers.run_one(integ)["skipped"] == "not due"          # once per slot
    (tmp_path / "eod" / "s2.json").write_text('{"a": 2}')
    clock[0] = datetime(2026, 12, 19, 21, 0, tzinfo=SG)            # nobody ran at 18:00 today; 3 h late
    assert pollers.run_one(integ)["skipped"] == "not due"
    st = next(p for p in pollers.status() if p["integration"] == "rp-eod")
    assert "missed the run" in st["last_error"] and st["missed_at"] and st["every_seconds"] is None
    assert pollers.run_one(integ, force=True)["messages"] == 1     # Run now still works
    clock[0] = datetime(2026, 12, 20, 18, 1, tzinfo=SG)
    assert pollers.run_one(integ)["items"] == 0
    assert next(p for p in pollers.status() if p["integration"] == "rp-eod")["next_run_at"]
