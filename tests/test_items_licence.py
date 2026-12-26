"""Roadmap item 11: Parley runs only with a valid, signed licence file."""
import base64
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import jobs, licence
from app.main import app
from app.security import set_setting
from tests.conftest import checker_client

sys.path.insert(0, str(Path(__file__).parent / "licence"))
import dev  # noqa: E402

ADMIN = {"X-Admin-Token": "admin-secret", "X-UT-CSRF": "1"}
TODAY = date.today()


@pytest.fixture(autouse=True)
def good_licence(monkeypatch, client):
    """Every test starts and ends with a valid licence and nothing uploaded."""
    monkeypatch.setattr(licence, "DEFAULT_PATHS", ())
    set_setting(licence.SETTING, "")
    os.environ["UT_LICENCE"] = dev.issue(days=30)
    licence.current(refresh=True)
    yield
    os.environ["UT_LICENCE"] = dev.issue(days=30)
    set_setting(licence.SETTING, "")
    licence.current(refresh=True)


def _use(text):
    os.environ["UT_LICENCE"] = text
    return licence.current(refresh=True)


def test_a_signed_licence_is_read_and_a_changed_one_refused():
    text = dev.issue(days=90, customer="Example Bank Ltd")
    lic = licence.verify(text)
    assert lic["customer"] == "Example Bank Ltd" and lic["edition"] == "development" and lic["development_key"]
    body = json.loads(text)
    body["licence"]["expires"] = "2099-12-31"                       # someone extends it by hand
    with pytest.raises(licence.LicenceError, match="changed after it was issued"):
        licence.verify(json.dumps(body))
    body = json.loads(text)
    body["key_id"] = "someone-else"
    with pytest.raises(licence.LicenceError, match="doesn't know"):
        licence.verify(json.dumps(body))
    for junk in ("", "not json", json.dumps({"hello": 1})):
        with pytest.raises(licence.LicenceError):
            licence.verify(junk)


def test_a_development_licence_is_refused_in_production(monkeypatch):
    monkeypatch.setenv("PARLEY_ENV", "production")
    with pytest.raises(licence.LicenceError, match="development licence"):
        licence.verify(dev.issue(days=30))


def test_where_a_licence_stands_by_date():
    lic = licence.verify(dev.issue(starts=TODAY - timedelta(days=10), expires=TODAY + timedelta(days=100)))
    assert licence.status_of(lic)["status"] == "active"
    assert licence.status_of(lic, TODAY + timedelta(days=80))["status"] == "expiring"
    assert licence.status_of(lic, TODAY + timedelta(days=101))["status"] == "expired"
    assert licence.status_of(lic, TODAY - timedelta(days=11))["status"] == "not_started"
    graced = licence.verify(dev.issue(expires=TODAY + timedelta(days=5), grace_days=7))
    st = licence.status_of(graced, TODAY + timedelta(days=9))
    assert st["status"] == "grace" and st["valid"]
    assert licence.status_of(graced, TODAY + timedelta(days=13))["status"] == "expired"


def test_parley_will_not_start_without_a_valid_licence():
    os.environ.pop("UT_LICENCE")
    with pytest.raises(licence.LicenceError, match="will not start"):
        with TestClient(app):
            pass
    os.environ["UT_LICENCE"] = dev.issue(starts=TODAY - timedelta(days=60), expires=TODAY - timedelta(days=1))
    with pytest.raises(licence.LicenceError, match="ended on"):
        with TestClient(app):
            pass
    os.environ["UT_LICENCE"] = dev.issue(starts=TODAY + timedelta(days=3), expires=TODAY + timedelta(days=60))
    with pytest.raises(licence.LicenceError, match="starts on"):
        with TestClient(app):
            pass


def test_the_licence_file_is_found_on_disk(tmp_path, monkeypatch):
    os.environ.pop("UT_LICENCE")
    f = tmp_path / "parley-licence.json"
    f.write_text(dev.issue(days=40, id="LIC-FROM-FILE"), encoding="utf-8")
    monkeypatch.setenv("UT_LICENCE_FILE", str(f))
    lic = licence.current(refresh=True)
    assert lic["valid"] and lic["id"] == "LIC-FROM-FILE" and lic["source"] == str(f)


def test_when_the_licence_runs_out_parley_stops_until_a_renewal_is_uploaded(client):
    assert client.get("/api/v1/integrations", headers=ADMIN).status_code == 200
    _use(dev.issue(starts=TODAY - timedelta(days=60), expires=TODAY - timedelta(days=2)))
    r = client.get("/api/v1/integrations", headers=ADMIN)
    assert r.status_code == 503 and r.json()["code"] == "licence" and "ended on" in r.json()["detail"]
    assert client.post("/api/v1/transform/preview", json={}, headers=ADMIN).status_code == 503
    assert client.get("/health").status_code == 200                     # still answers
    assert client.get("/api/v1/licence", headers=ADMIN).json()["status"] == "expired"
    assert jobs.scheduler.tick() == []                                 # background jobs pause

    old = dev.issue(starts=TODAY - timedelta(days=60), expires=TODAY - timedelta(days=1))
    r = client.put("/api/v1/licence", content=old, headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.status_code == 400 and "ended on" in r.json()["detail"]
    body = json.loads(dev.issue(days=365))
    body["licence"]["customer"] = "Changed"
    r = client.put("/api/v1/licence", content=json.dumps(body), headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.status_code == 400 and "signature" in r.json()["detail"]

    renewal = dev.issue(days=365, id="LIC-RENEWED")
    r = client.put("/api/v1/licence", content=renewal, headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.status_code == 200, r.text
    assert r.json()["id"] == "LIC-RENEWED" and r.json()["valid"] and r.json()["source"].startswith("uploaded")
    assert client.get("/api/v1/integrations", headers=ADMIN).status_code == 200
    audit = client.get("/api/v1/audit?action=licence.uploaded", headers=ADMIN).json()
    rows = audit.get("items", audit) if isinstance(audit, dict) else audit
    assert any(e.get("target") == "LIC-RENEWED" for e in rows)


def test_jobs_pause_without_a_licence():
    _use(dev.issue(starts=TODAY - timedelta(days=60), expires=TODAY - timedelta(days=2)))
    assert not licence.active()
    assert jobs.scheduler.tick() == []


def test_the_best_licence_wins_and_problems_are_listed():
    set_setting(licence.SETTING, dev.issue(days=400, id="LIC-LONGER"))
    os.environ["UT_LICENCE"] = "{broken"
    lic = licence.current(refresh=True)
    assert lic["id"] == "LIC-LONGER"
    assert any(p["source"] == "UT_LICENCE" for p in lic["problems"])


def test_administrators_see_the_whole_licence_and_the_servers_in_use(client):
    _use(dev.issue(days=20, id="LIC-SOON", instances_per_environment=4))
    licence.heartbeat()
    r = client.get("/api/v1/licence", headers=ADMIN).json()
    assert r["id"] == "LIC-SOON" and r["status"] == "expiring" and "Renew" in r["message"]
    assert r["in_use"]["count"] >= 1 and r["instances_per_environment"] == 4 and r["over_instances"] is False
    assert r["development_key"] is True
    checker = checker_client(client)
    v = checker.get("/api/v1/licence").json()
    assert v["edition"] == "development" and "in_use" not in v and "source" not in v
    assert checker.put("/api/v1/licence", content="x", headers={"X-UT-CSRF": "1"}).status_code == 403


def test_the_issuing_tool_signs_with_an_encrypted_key(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "licence"))
    import issue
    key = Ed25519PrivateKey.generate()
    kf = tmp_path / "k.pem"
    kf.write_bytes(key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.BestAvailableEncryption(b"a long passphrase")))
    pub = base64.b64encode(key.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode()
    monkeypatch.setitem(licence.KEYS, "test-prod", {"key": pub, "production": True})
    monkeypatch.setenv("PARLEY_LICENCE_KEY_PASSPHRASE", "a long passphrase")
    out = tmp_path / "bank.json"
    assert issue.main(["--key", str(kf), "--key-id", "test-prod", "--customer", "Example Bank Ltd",
                       "--edition", "business", "--expires", (TODAY + timedelta(days=365)).isoformat(),
                       "--out", str(out)]) == 0
    monkeypatch.setenv("PARLEY_ENV", "production")
    lic = licence.verify(out.read_text(encoding="utf-8"))           # a production key works in production
    assert lic["edition"] == "business" and lic["instances_per_environment"] == 4
    assert lic["environments"] == {"production": 1, "test": 3} and not lic["development_key"]
    assert issue.main(["--verify", str(out)]) == 0


def test_the_signing_key_is_never_written_inside_the_repository(monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "licence"))
    import keygen
    with pytest.raises(SystemExit):
        keygen.main(["--key-id", "parley-9", "--out", str(Path(keygen.REPO) / "oops.pem")])
    assert not (Path(keygen.REPO) / "oops.pem").exists()


def test_the_private_development_key_is_not_shipped():
    root = Path(__file__).resolve().parents[1]
    ignore = (root / ".dockerignore").read_text()
    assert "tests/" in ignore and "licence/" in ignore
    bundle = (root / "deployment/offline/build-bundle.sh").read_text()
    assert "tests" not in bundle.split("git -C \"$ROOT\" archive")[1].split("\n")[0]
    assert not any(p.suffix == ".pem" for p in (root / "app").rglob("*"))
