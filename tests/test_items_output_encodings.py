"""Roadmap item 19: CSV and text output in another character encoding for older receiving systems."""
import pytest

from app import settings
from app.connectors import body_bytes, deliver
from app.schemas import Endpoint
from app.transform import formats
from app.transform.engine import transform
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
ROWS = {"rows": [{"name": "Zoë Müller", "city": "Köln", "amount": "12,50 €"}]}


def spec(enc, errors=None, fmt="csv"):
    opts = {"encoding": enc}
    if errors:
        opts["encoding_errors"] = errors
    return {"source": {"format": "json"}, "target": {"format": fmt, "options": opts}, "mapping": None}


def test_csv_in_windows_1252():
    import json
    r = transform(json.dumps(ROWS), spec("windows-1252"), settings.INTEGRATIONS_DIR)
    assert r.content_type == "text/csv; charset=windows-1252"
    wire = body_bytes(r.output, r.content_type)
    assert "Zoë Müller".encode("cp1252") in wire and "€".encode("cp1252") in wire   # 0x80 for the euro sign
    assert b"\xc3" not in wire                                                 # no UTF-8 bytes left


def test_a_character_the_encoding_lacks_is_refused_or_replaced():
    import json
    data = json.dumps({"rows": [{"name": "Łukasz Ωmega"}]})
    with pytest.raises(Exception, match="can't be written in iso8859-1"):
        transform(data, spec("iso-8859-1"), settings.INTEGRATIONS_DIR)
    r = transform(data, spec("iso-8859-1", "replace"), settings.INTEGRATIONS_DIR)
    assert "?ukasz ?mega" in r.output                                         # stored and shown as sent


def test_shift_jis_text():
    out = formats.serialize({"line": "山田太郎"}, "txt", {"encoding": "shift_jis"})
    assert body_bytes(out, formats.content_type("txt", {"encoding": "shift_jis"})) == out.encode("shift_jis")


def test_utf8_and_other_formats_unchanged():
    assert formats.content_type("csv", {"encoding": "utf-8"}) == "text/csv"
    assert formats.content_type("json", {"encoding": "cp1252"}) == "application/json"    # json is always UTF-8
    with pytest.raises(formats.FormatError, match="Unknown character encoding"):
        formats.content_type("csv", {"encoding": "klingon-8"})


def test_xml_declaration_and_bytes_agree():
    out = formats.serialize({"doc": {"name": "Zoë"}}, "xml", {"encoding": "ISO-8859-1"})
    ct = formats.content_type("xml", {"encoding": "ISO-8859-1"})
    wire = body_bytes(out, ct)
    assert b"encoding='ISO-8859-1'" in wire and "Zoë".encode("latin-1") in wire


def test_folder_delivery_writes_the_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ROOTS", [tmp_path.resolve()])
    ep = Endpoint(type="folder", path=str(tmp_path), filename="out.csv")
    deliver(ep, "name\nZoë\n", "text/csv; charset=cp1252", {})
    assert (tmp_path / "out.csv").read_bytes() == "name\nZoë\n".encode("cp1252")


def test_caller_gets_the_encoded_reply(client):
    apply_change(client, "enc-csv", """id: enc-csv
name: Legacy ledger CSV
source: {format: json}
target: {format: csv, options: {encoding: cp1252}}
mapping:
  fields:
    - {from: "rows[*].name", to: "rows[*].name"}
""")
    r = client.post("/api/v1/ingest/enc-csv", json={"rows": [{"name": "Zoë"}]})
    assert r.status_code == 200 and r.headers["content-type"] == "text/csv; charset=windows-1252"
    assert "Zoë".encode("cp1252") in r.content
    shown = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()
    assert "Zoë" in shown["transformed_payload"]                                # stored readable


def test_charset_names_are_the_registered_ones():
    """Receivers look up charset= by its registered (IANA) name, not Python's codec name."""
    ct = formats.content_type
    assert ct("csv", {"encoding": "cp1252"}) == "text/csv; charset=windows-1252"
    assert ct("csv", {"encoding": "latin-1"}).endswith("charset=ISO-8859-1")
    assert ct("csv", {"encoding": "iso-8859-15"}).endswith("charset=ISO-8859-15")
    assert ct("txt", {"encoding": "shift_jis"}).endswith("charset=Shift_JIS")
    assert ct("txt", {"encoding": "ascii"}).endswith("charset=US-ASCII")
    from app.connectors import body_bytes
    for label in ("windows-1252", "ISO-8859-15", "Shift_JIS", "US-ASCII"):     # and they are read back
        assert body_bytes("abc", f"text/plain; charset={label}") == b"abc"
