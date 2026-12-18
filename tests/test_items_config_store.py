"""Roadmap item 48.1: instances without shared storage. In database mode (the default) the configurations and their
XSLT files live in the database; each instance keeps a private local copy and picks up the others' changes."""
import time

import pytest
from fastapi.testclient import TestClient

from app import configstore
from app.main import app
from app.registry import Registry, registry
from tests.conftest import CSRF, apply_change, write_running

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: cs-pay
name: Config store payments
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: p.ref, to: o.ref}
"""
XSL = """<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
  <xsl:template match="/"><out><xsl:value-of select="//ref"/></out></xsl:template>
</xsl:stylesheet>
"""
pytestmark = pytest.mark.skipif(configstore.mode() != "database", reason="database config store only")


@pytest.fixture
def other(tmp_path, client):
    """A second instance: its own empty seed folder and its own local copy, the same database."""
    r = Registry(tmp_path / "seed", use_store=True, cache=tmp_path / "copy")
    r.store.sync(force=True)
    return r


def test_the_app_reads_a_private_copy_not_the_folder(client, integrations_dir):
    assert registry.store and registry.dir != integrations_dir
    assert registry.get("statement-xslt")                     # imported from the seed folder at start
    assert (registry.dir / "xslt" / "camt053-to-ledger.xsl").exists()
    s = client.get("/api/v1/config-store", headers=TOK).json()
    assert s["mode"] == "database" and s["generation"] >= 1 and s["files"] >= 2


def test_a_change_on_one_instance_reaches_the_other(client, other):
    assert other.get("statement-xslt")                         # same configurations, without the folder
    apply_change(client, "cs-pay", CONF)                        # approved through maker-checker on instance one
    other.refresh()
    assert "to: o.ref" in other.raw_text("cs-pay")
    apply_change(client, "cs-pay", delete=True)                 # deleted: gone from the other instance too
    other.refresh()
    assert other.get("cs-pay") is None


def test_the_other_instance_catches_up_on_its_own_within_the_refresh_time(client, other, monkeypatch):
    monkeypatch.setenv("UT_CONFIG_REFRESH_SECONDS", "0.2")
    write_running("cs-auto.yaml", CONF.replace("cs-pay", "cs-auto"))
    time.sleep(0.25)
    assert other.get("cs-auto")                                 # no explicit refresh
    write_running("cs-auto.yaml", None)


def test_a_restarted_instance_does_not_bring_back_deleted_files(client, integrations_dir, tmp_path):
    write_running("cs-gone.yaml", CONF.replace("cs-pay", "cs-gone"))
    (integrations_dir / "cs-gone.yaml").write_text(CONF.replace("cs-pay", "cs-gone"))   # also left in the seed folder
    write_running("cs-gone.yaml", None)
    fresh = Registry(integrations_dir, use_store=True, cache=tmp_path / "fresh")
    fresh.bootstrap()
    assert fresh.get("cs-gone") is None
    (integrations_dir / "cs-gone.yaml").unlink()


def test_side_files_are_shared_used_and_guarded(client, other):
    r = client.put("/api/v1/config-store/side-files", json={"path": "xslt/cs-ref.xsl", "content": XSL}, headers=TOK)
    assert r.status_code == 200 and r.json()["used_by"] == []
    other.refresh()
    assert (other.dir / "xslt" / "cs-ref.xsl").read_text() == XSL
    items = client.get("/api/v1/config-store/side-files", headers=TOK).json()["items"]
    assert any(i["path"] == "xslt/camt053-to-ledger.xsl" and i["used_by"] == ["statement-xslt"] for i in items)
    assert client.delete("/api/v1/config-store/side-files/xslt/camt053-to-ledger.xsl",
                         headers=TOK).status_code == 409             # still used
    assert client.delete("/api/v1/config-store/side-files/xslt/cs-ref.xsl", headers=TOK).status_code == 200
    other.refresh()
    assert not (other.dir / "xslt" / "cs-ref.xsl").exists()
    audit = client.get("/api/v1/audit?action=config.side_file", headers=TOK).json()["items"]
    assert {e["action"] for e in audit} >= {"config.side_file.saved", "config.side_file.deleted"}


@pytest.mark.parametrize("path", ["../etc/x.xsl", "/abs.xsl", "xslt/../../x.xsl", "x.py", "xslt/a b.xsl"])
def test_side_file_names_are_checked(client, path):
    r = client.put("/api/v1/config-store/side-files", json={"path": path, "content": XSL}, headers=TOK)
    assert r.status_code == 422


def test_only_stylesheets_and_only_administrators(client):
    assert client.put("/api/v1/config-store/side-files", json={"path": "xslt/n.xsl", "content": "hello"},
                      headers=TOK).status_code == 422
    assert TestClient(app).get("/api/v1/config-store/side-files").status_code in (401, 403)
