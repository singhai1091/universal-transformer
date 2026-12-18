"""Roadmap item 15: SFTP connector, against a real SFTP server started here (asyncssh, its own host key, a
chrooted folder). Nothing here is a real server, key or password."""
import asyncio
import hashlib
import json
import threading
import time

import pytest

asyncssh = pytest.importorskip("asyncssh")

from app import pollers, secret_store  # noqa: E402
from app.connectors import DeliveryError, deliver  # noqa: E402
from app.registry import registry  # noqa: E402
from app.schemas import Endpoint  # noqa: E402
from tests.conftest import apply_change  # noqa: E402

TOK = {"X-Admin-Token": "admin-secret"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("sftp-root")
    (root / "outbound").mkdir()
    (root / "inbound").mkdir()
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    client_key = asyncssh.generate_private_key("ssh-ed25519")
    client_pub = client_key.export_public_key("openssh").decode().split()[1]
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    box = {}

    class Srv(asyncssh.SSHServer):
        def begin_auth(self, username):
            return True

        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            return username == "partner" and password == "pw-for-tests"

        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return username == "partner" and key.export_public_key("openssh").decode().split()[1] == client_pub

    async def start():
        box["srv"] = await asyncssh.listen("127.0.0.1", 0, server_host_keys=[host_key], server_factory=Srv,
                                           sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(root)))
        ready.set()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(start())
        loop.run_forever()

    threading.Thread(target=run, daemon=True).start()
    ready.wait(10)
    port = box["srv"].sockets[0].getsockname()[1]
    yield {"root": root, "port": port, "pub_line": host_key.export_public_key("openssh").decode().strip(),
           "fingerprint": host_key.get_fingerprint("sha256"),
           "client_key": client_key.export_private_key("openssh").decode(),
           "client_key_enc": client_key.export_private_key("openssh", passphrase="kp-for-tests").decode()}
    loop.call_soon_threadsafe(box["srv"].close)
    loop.call_soon_threadsafe(loop.stop)


@pytest.fixture
def creds(monkeypatch, server):
    monkeypatch.setenv("PARTNER_SFTP_USER", "partner")
    monkeypatch.setenv("PARTNER_SFTP_PASSWORD", "pw-for-tests")
    monkeypatch.setenv("PARTNER_SFTP_KEY", server["client_key"])
    monkeypatch.setenv("PARTNER_SFTP_KEY_ENC", server["client_key_enc"])
    monkeypatch.setenv("PARTNER_SFTP_KEY_PASS", "kp-for-tests")
    secret_store.reset()
    yield
    secret_store.reset()


def ep(server, **kw):
    base = {"type": "sftp", "sftp_host": "127.0.0.1", "sftp_port": server["port"], "host_key": server["fingerprint"],
            "username_env": "PARTNER_SFTP_USER", "private_key_env": "PARTNER_SFTP_KEY", "path": "/inbound"}
    return Endpoint(**{**base, **kw})


def test_upload_with_a_key_is_atomic_and_has_a_checksum(server, creds):
    r = deliver(ep(server, filename="pay-{correlation_id}.{ext}", checksum_file=True), '{"a":1}',
                "application/json", {"X-Correlation-Id": "c1"})
    info = json.loads(r.body)
    f = server["root"] / "inbound" / "pay-c1.json"
    assert f.read_text() == '{"a":1}' and info["file"] == "pay-c1.json"
    assert (server["root"] / "inbound" / "pay-c1.json.sha256").read_text().split()[0] == \
        hashlib.sha256(b'{"a":1}').hexdigest() == info["sha256"]
    assert not [p for p in (server["root"] / "inbound").iterdir() if p.name.startswith(".")]   # no .part left
    with pytest.raises(DeliveryError, match="already exists") as e:                            # never overwritten
        deliver(ep(server, filename="pay-{correlation_id}.{ext}"), "{}", "application/json", {"X-Correlation-Id": "c1"})
    assert e.value.retryable is False


def test_password_encrypted_key_and_full_public_key_line(server, creds):
    deliver(ep(server, private_key_env=None, password_env="PARTNER_SFTP_PASSWORD", filename="pw.txt"),
            "x", "text/plain", {})
    deliver(ep(server, private_key_env="PARTNER_SFTP_KEY_ENC", private_key_passphrase_env="PARTNER_SFTP_KEY_PASS",
               host_key=server["pub_line"], filename="enc.txt"), "y", "text/plain", {})
    assert (server["root"] / "inbound" / "pw.txt").read_text() == "x"
    assert (server["root"] / "inbound" / "enc.txt").read_text() == "y"


def test_a_server_with_another_key_is_refused(server, creds):
    other = asyncssh.generate_private_key("ssh-ed25519").get_fingerprint("sha256")
    with pytest.raises(DeliveryError, match="is not the one in host_key"):
        deliver(ep(server, host_key=other, filename="no.txt"), "z", "text/plain", {})
    assert not (server["root"] / "inbound" / "no.txt").exists()
    with pytest.raises(DeliveryError, match="needs host_key"):
        deliver(ep(server, host_key=None), "z", "text/plain", {})


def test_wrong_credentials(server, creds, monkeypatch):
    monkeypatch.setenv("PARTNER_SFTP_PASSWORD", "wrong")
    secret_store.reset()
    with pytest.raises(DeliveryError, match="refused the user name and credentials"):
        deliver(ep(server, private_key_env=None, password_env="PARTNER_SFTP_PASSWORD"), "z", "text/plain", {})
    with pytest.raises(DeliveryError, match="encrypted: set private_key_passphrase_env"):
        deliver(ep(server, private_key_env="PARTNER_SFTP_KEY_ENC"), "z", "text/plain", {})


def test_pick_up_files_and_archive_them(server, creds, client):
    out = server["root"] / "outbound"
    (out / "ORDERS_1.json").write_text('{"order": {"id": "O-1"}}')
    (out / "ORDERS_2.json").write_text('{"order": {"id": "O-2"}}')
    (out / "notes.txt").write_text("not for us")
    (out / ".ORDERS_3.json.part").write_text("{")                    # still being written by the partner
    apply_change(client, "sftp-orders", f"""id: sftp-orders
name: Partner orders over SFTP
inbound:
  type: sftp
  sftp_host: 127.0.0.1
  sftp_port: {server['port']}
  host_key: "{server['fingerprint']}"
  username_env: PARTNER_SFTP_USER
  private_key_env: PARTNER_SFTP_KEY
  path: /outbound
  pattern: "ORDERS_*.json"
  min_age_seconds: 0
  every_seconds: 30
source: {{format: json}}
target: {{format: json}}
mapping:
  fields:
    - {{from: order.id, to: orderId}}
""")
    time.sleep(0.05)
    r = pollers.run_one(registry.get("sftp-orders"), force=True)
    assert r.get("count", r.get("messages", 2)) and not r.get("error"), r
    assert sorted(p.name for p in (out / "processed").iterdir()) == ["ORDERS_1.json", "ORDERS_2.json"]
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [".ORDERS_3.json.part", "notes.txt"]
    msgs = client.get("/api/v1/messages", params={"integration": "sftp-orders"}, headers=TOK).json()
    items = msgs.get("items", msgs)
    assert len(items) == 2 and {m["status"] for m in items} <= {"transformed", "delivered"}


def test_test_connection(server, creds):
    from app import conntest
    secrets, conn = conntest.endpoint_checks(ep(server, path="/outbound"), outbound=False)
    assert secrets["ok"] and conn["ok"], conn
    assert server["fingerprint"] in conn["detail"] and "file(s) waiting" in conn["detail"]
    _, bad = conntest.endpoint_checks(ep(server, path="/nope"), outbound=True)
    assert bad["ok"] is False and "does not exist" in bad["detail"]
