"""Step 3 of closing partly-solved problems: database, folder, e-mail and API polling connectors."""
import base64
import json
from email.message import EmailMessage
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, text

from app import pollers, settings
from app.connectors import email as email_conn, http as http_conn
from app.registry import registry
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}


@pytest.fixture
def ext_db(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'erp.db'}"
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("CREATE TABLE payments (id INTEGER PRIMARY KEY, amount NUMERIC, ccy TEXT, status TEXT)"))
        c.execute(text("INSERT INTO payments VALUES (1, 100.50, 'SGD', 'NEW'), (2, 20, 'USD', 'NEW')"))
        c.execute(text("CREATE TABLE counts (ean TEXT, bin TEXT, qty INTEGER, PRIMARY KEY (ean, bin))"))
    monkeypatch.setenv("TEST_ERP_URL", url)
    return eng


def _messages(client, integration):
    return client.get(f"/api/v1/messages?integration={integration}", headers=TOK).json()["items"]


def test_database_source_watermark_after_success_and_target_upsert(client, ext_db):
    apply_change(client, "db-counts", """id: db-counts
name: Counts into the WMS database
source: {format: json}
target: {format: json}
outbound: {type: database, dsn_env: TEST_ERP_URL, table: counts, mode: upsert, key: [ean, bin], rows_path: counts}
mapping:
  fields:
    - {from: "rows[*].id", to: "counts[*].ean", transform: str}
    - {value: A-01, to: "counts[*].bin"}
    - {from: "rows[*].amount", to: "counts[*].qty", transform: int}
""")
    apply_change(client, "db-payments", """id: db-payments
name: New payments from the ERP
inbound:
  type: database
  dsn_env: TEST_ERP_URL
  query: "SELECT id, amount, ccy FROM payments WHERE status = 'NEW' AND id > :last ORDER BY id"
  watermark: id
  after_success: "UPDATE payments SET status = 'SENT' WHERE id = :id"
source: {format: json}
target: {format: json}
routing:
  routes: [{to: db-counts}]
""")
    integ = registry.get("db-payments")
    r = pollers.run_one(integ, force=True)
    assert r["items"] == 2 and r["error"] is None and r["watermark"] == "2", r
    with ext_db.connect() as c:
        assert c.execute(text("SELECT status FROM payments ORDER BY id")).scalars().all() == ["SENT", "SENT"]
        assert c.execute(text("SELECT ean, bin, qty FROM counts ORDER BY ean")).all() == [("1", "A-01", 100), ("2", "A-01", 20)]
    assert pollers.run_one(integ, force=True)["items"] == 0          # nothing new
    with ext_db.begin() as c:
        c.execute(text("INSERT INTO payments VALUES (3, 7, 'SGD', 'NEW')"))
        c.execute(text("UPDATE payments SET amount = 55 WHERE id = 1"))
    assert pollers.run_one(integ, force=True)["items"] == 1          # only the new row (id > 2)
    assert pollers.run_one(integ)["integration"] == "db-payments"     # not due yet: skipped quietly
    st = {s["integration"]: s for s in client.get("/api/v1/pollers", headers=TOK).json()}
    assert st["db-payments"]["watermark"] == "3" and st["db-payments"]["type"] == "database"

    # upsert updates the existing row; unknown columns are refused clearly
    out = client.post("/api/v1/transform/preview", headers=TOK, json={"integration_id": "db-counts", "payload": "{}"})
    assert out.status_code == 200
    from app.connectors import database
    ep = registry.get("db-counts").outbound
    res = database.send(ep, json.dumps({"counts": [{"ean": "1", "bin": "A-01", "qty": 9}]}), "application/json", {})
    assert json.loads(res.body) == {"table": "counts", "inserted": 0, "updated": 1}
    from app.connectors import DeliveryError
    with pytest.raises(DeliveryError, match="columns not in counts: colour"):
        database.send(ep, json.dumps({"counts": [{"ean": "9", "bin": "B", "colour": "red"}]}), "application/json", {})


def test_database_errors_are_recorded(client, monkeypatch):
    apply_change(client, "db-broken", """id: db-broken
name: Broken source
inbound: {type: database, dsn_env: NOT_SET_ANYWHERE, query: "SELECT 1"}
source: {format: json}
""")
    r = pollers.run_one(registry.get("db-broken"), force=True)
    assert "NOT_SET_ANYWHERE is not set" in r["error"]
    assert client.post("/api/v1/pollers/db-broken/run", headers=TOK).json()["error"]


def test_folder_in_and_out_stays_inside_allowed_roots(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ROOTS", [tmp_path.resolve()])
    (tmp_path / "erp-out").mkdir()
    (tmp_path / "erp-in").mkdir()
    (tmp_path / "erp-out" / "ORDERS_1.csv").write_text("po,qty\nP1,3\n")
    (tmp_path / "erp-out" / "ignore.txt").write_text("x")
    apply_change(client, "folder-orders", f"""id: folder-orders
name: Orders from the ERP folder
inbound: {{type: folder, path: erp-out, pattern: "ORDERS_*.csv", min_age_seconds: 0}}
outbound: {{type: folder, path: erp-in, filename: "order-{{correlation_id}}.{{ext}}"}}
source: {{format: csv}}
target: {{format: json}}
mapping:
  fields:
    - {{from: "rows[*].po", to: "orders[*].po"}}
""")
    r = pollers.run_one(registry.get("folder-orders"), force=True)
    assert r["items"] == 1 and r["failed"] == 0, r
    assert (tmp_path / "erp-out" / "processed" / "ORDERS_1.csv").exists()
    assert (tmp_path / "erp-out" / "ignore.txt").exists()
    written = list((tmp_path / "erp-in").glob("order-*.json"))
    assert len(written) == 1 and json.loads(written[0].read_text()) == {"orders": [{"po": "P1"}]}
    msg = _messages(client, "folder-orders")
    assert msg and msg[0]["channel"] == "folder"

    from app.connectors import folder
    with pytest.raises(folder.FolderError, match="outside the allowed roots"):
        folder.resolve_dir("/etc")
    with pytest.raises(folder.FolderError, match="outside the allowed roots"):
        folder.resolve_dir("../../etc")


class FakeIMAP:
    def __init__(self, mails):
        self.mails, self.flags, self.copied, self.expunged = mails, {}, [], False

    def login(self, u, p):
        assert (u, p) == ("orders@demo", "pw")

    def select(self, box):
        return "OK", [b"2"]

    def search(self, charset, crit):
        return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.mails)))]

    def fetch(self, num, what):
        return "OK", [(b"1 (RFC822)", self.mails[int(num) - 1])]

    def store(self, num, op, flag):
        self.flags.setdefault(num, []).append(flag)

    def copy(self, num, box):
        self.copied.append((num, box))

    def expunge(self):
        self.expunged = True

    def logout(self):
        pass


def _mail(sender, files):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "orders@demo", "Orders"
    m.set_content("see attached")
    for name, data in files:
        m.add_attachment(data, maintype="text", subtype="csv", filename=name)
    return m.as_bytes()


def test_email_attachments_from_allowed_senders_only(client, monkeypatch):
    monkeypatch.setenv("MAIL_U", "orders@demo")
    monkeypatch.setenv("MAIL_P", "pw")
    fake = FakeIMAP([_mail("Buyer <buyer@acme.example>", [("po.csv", b"po,qty\nP9,1\n"), ("logo.png", b"x")]),
                     _mail("spam@evil.example", [("po.csv", b"po,qty\nEVIL,1\n")])])
    monkeypatch.setattr(email_conn, "_connect", lambda ep: fake)
    apply_change(client, "mail-orders", """id: mail-orders
name: Orders by e-mail
inbound:
  type: email
  imap_host: imap.demo
  username_env: MAIL_U
  password_env: MAIL_P
  allowed_senders: ["@acme.example"]
  attachment_pattern: "*.csv"
  processed_mailbox: Processed
source: {format: csv}
target: {format: json}
""")
    r = pollers.run_one(registry.get("mail-orders"), force=True)
    assert r["items"] == 1, r
    msgs = _messages(client, "mail-orders")
    assert len(msgs) == 1 and "P9" in client.get(f"/api/v1/messages/{msgs[0]['id']}", headers=TOK).json()["request_payload"]
    assert fake.copied == [(b"1", "Processed")] and fake.expunged and "\\Seen" in fake.flags[b"2"]
    assert email_conn.allowed("a@acme.example", ["@acme.example"]) and not email_conn.allowed("a@acme.example.evil", ["@acme.example"])


def test_api_polling_pages_and_since(client, monkeypatch):
    calls = []

    def handler(req: httpx.Request):
        calls.append(str(req.url))
        if "page=2" in str(req.url):
            return httpx.Response(200, json={"data": [{"id": 3}], "links": {"next": "https://evil.example/steal"}})
        return httpx.Response(200, json={"data": [{"id": 1}, {"id": 2}], "links": {"next": "https://api.demo/accounts?page=2"}})

    monkeypatch.setattr(http_conn, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    apply_change(client, "api-accounts", """id: api-accounts
name: Accounts from the CRM API
inbound: {type: http_poll, url: "https://api.demo/accounts", items: data, next: links.next, since_param: updated_since}
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: "items[*].id", to: "ids[*]"}
""")
    integ = registry.get("api-accounts")
    r = pollers.run_one(integ, force=True)
    assert r["items"] == 3 and r["messages"] == 2
    assert calls == ["https://api.demo/accounts", "https://api.demo/accounts?page=2"]   # never followed evil.example
    pollers.run_one(integ, force=True)
    assert calls[2].startswith("https://api.demo/accounts?updated_since=20")
