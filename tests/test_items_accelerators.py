"""Roadmap item 8: accelerators, MT syntax codec, new transforms."""
import json
from pathlib import Path

import pytest

from app.transform import formats, transform
from app.transform.mapping import apply_mapping, apply_transform
from tests.conftest import CSRF, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
ACC = Path(__file__).parent.parent / "accelerators"
SAMPLES = Path(__file__).parent.parent / "samples" / "formats"


def test_mt_codec_round_trip():
    mt = ("{1:F01DEMOSGSGAXXX0000000000}{2:I103TESTSGSGXXXXN}{3:{108:REF1}}{4:\r\n:20:R1\r\n:32A:261211SGD1,5\r\n"
          ":50K:/1\r\nNAME\r\n:61:A\r\n:61:B\r\n-}{5:{CHK:123}}")
    t = formats.parse(mt, "txt", {"mode": "swift_mt"})
    assert t["block3"] == "{108:REF1}" and t["block4"]["50K"] == "/1\nNAME" and t["block4"]["61"] == ["A", "B"]
    out = formats.serialize(t, "txt", {"mode": "swift_mt"})
    assert formats.parse(out, "txt", {"mode": "swift_mt"}) == t
    with pytest.raises(formats.FormatError):
        formats.parse("no tags here", "txt", {"mode": "swift_mt"})


def test_new_transforms_and_join():
    assert apply_transform("261211SGD1250,50", ["slice:9", "decimal_comma", "fixed:2"]) == "1250.50"
    assert apply_transform(1250.5, "comma_decimal:2") == "1250,50"
    assert apply_transform("/123\nNAME\nST 1\nCITY", ["lines:2:"]) == "ST 1 CITY"
    assert apply_transform("NAME", ["line:0", "regex:^/(.+)"]) is None
    assert apply_transform("abcdef", "max:3") == "abc" and apply_transform("x", "suffix:YZ") == "xYZ"
    data = {"d": "2026-12-11", "c": "sgd", "items": [{"a": 1}, {"a": 2}]}
    out = apply_mapping(data, {"fields": [
        {"to": "x", "from": ["d", {"from": "c", "transform": "upper"}], "join": "/"},
        {"to": "y[*]", "from": [{"from": "items[*].a", "transform": "str"}, {"value": "-"}, "c"]},
        {"to": "z", "from": "c", "prepare": "upper", "lookup": {"SGD": "Singapore dollar"}},
        {"to": "w", "from": "c", "transform": "regex:^(\\d+)"}]})
    assert out["x"] == "2026-12-11/SGD" and out["y"] == ["1-sgd", "2-sgd"] and out["z"] == "Singapore dollar"
    assert "w" not in out           # a transform that finds nothing leaves the field out


@pytest.mark.parametrize("path", sorted(ACC.glob("*.yaml")), ids=lambda p: p.stem)
def test_every_accelerator_sample_transforms(path, client):
    acc_id = path.stem
    d = client.get(f"/api/v1/accelerators/{acc_id}", headers=TOK).json()
    assert d["sample_output"], d.get("sample_error")
    assert "TODO" not in d["sample_output"]


def test_mt103_and_pacs008_values(client):
    d = client.get("/api/v1/accelerators/mt103-to-pacs008", headers=TOK).json()
    out = d["sample_output"]
    for s in ('<IntrBkSttlmAmt Ccy="SGD">1250.50</IntrBkSttlmAmt>', "<IntrBkSttlmDt>2026-12-11</IntrBkSttlmDt>",
              "<ChrgBr>SHAR</ChrgBr>", "<Id>100200300</Id>", "<Nm>LIM SUPPLIES</Nm>", "<BICFI>DEMOSGSGXXX</BICFI>"):
        assert s in out, s
    assert "<AdrLine></AdrLine>" not in out and "<AdrLine/>" not in out
    back = client.get("/api/v1/accelerators/pacs008-to-mt103", headers=TOK).json()["sample_output"]
    t = formats.parse(back, "txt", {"mode": "swift_mt"})
    assert t["block4"]["32A"] == "261211SGD1500,00" and t["block4"]["71A"] == "SHA"
    assert t["block4"]["50K"].split("\n")[:2] == ["/700100200", "ACME IMPORTS LTD"]
    assert t["block1"] == "F01DEMOSGSGAXXX0000000000"
    st = client.get("/api/v1/accelerators/mt940-to-camt053", headers=TOK).json()["sample_output"]
    assert st.count("<Ntry>") == 2 and "<CdtDbtInd>DBIT</CdtDbtInd>" in st and "<Cd>NCHG</Cd>" in st


def _approved_entry(client, name, std, mtype, ver):
    r = client.post("/api/v1/formats", headers=TOK, json={"file": {"name": name, "content": (SAMPLES / name).read_text()
                                                                  if (SAMPLES / name).exists() else name},
                                                          "standard": std, "message_type": mtype, "version": ver})
    assert r.status_code == 202, r.text
    checker_client(client).post(f"/api/v1/formats/changes/{r.json()['pending_change']['id']}/approve", json={}, headers=CSRF)
    return r.json()["id"]


# A small XSD WE wrote for the test (a cut-down customer definition), not standards content.
CUSTOMER_PAIN001 = """<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns="urn:test:bank:pain001"
  targetNamespace="urn:test:bank:pain001" elementFormDefault="qualified">
 <xs:element name="Document"><xs:complexType><xs:sequence><xs:element name="CstmrCdtTrfInitn"><xs:complexType><xs:sequence>
  <xs:element name="GrpHdr"><xs:complexType><xs:sequence>
    <xs:element name="MsgId" type="xs:string"/><xs:element name="CreDtTm" type="xs:dateTime"/>
    <xs:element name="NbOfTxs" type="xs:string"/>
    <xs:element name="InitgPty"><xs:complexType><xs:sequence><xs:element name="Nm" type="xs:string"/></xs:sequence></xs:complexType></xs:element>
  </xs:sequence></xs:complexType></xs:element>
  <xs:element name="PmtInf"><xs:complexType><xs:sequence><xs:any processContents="lax" minOccurs="0" maxOccurs="unbounded"/></xs:sequence></xs:complexType></xs:element>
 </xs:sequence></xs:complexType></xs:element></xs:sequence></xs:complexType></xs:element>
</xs:schema>"""


def test_check_against_customer_definition_and_use(client):
    r = client.post("/api/v1/formats", headers=TOK, json={"file": {"name": "bank-pain001.xsd", "content": CUSTOMER_PAIN001},
                                                          "standard": "Test Bank", "message_type": "pain.001", "version": "acc-1"})
    assert r.status_code == 202, r.text
    eid = r.json()["id"]
    checker_client(client).post(f"/api/v1/formats/changes/{r.json()['pending_change']['id']}/approve", json={}, headers=CSRF)

    d = client.get("/api/v1/accelerators/legacy-json-to-pain001", headers=TOK).json()
    assert d["entries"][0]["id"] == eid           # the matching entry is suggested first
    chk = client.post("/api/v1/accelerators/legacy-json-to-pain001/check", headers=TOK, json={"entry_id": eid}).json()
    assert chk["schema_check"]["ok"], chk["schema_check"]       # output validates against the customer's XSD (with its namespace)
    assert any("PmtInf" in p for p in chk["unknown_paths"])     # the cut-down XSD doesn't list PmtInf children

    u = client.post("/api/v1/accelerators/legacy-json-to-pain001/use", headers=TOK,
                    json={"integration_id": "acc-pain001", "name": "ERP payments to pain.001", "entry_id": eid})
    assert u.status_code == 202, u.text
    body = u.json()
    assert "namespace: urn:test:bank:pain001" in body["content"] and "output_schema" in body["content"]
    spec = client.get(f"/api/v1/specs/{body['spec_id']}", headers=TOK).json()
    assert "Checked against your format" in spec["fields"]["assumptions"]
    # goes live only after approval, then really validates against the customer's XSD
    checker_client(client).post(f"/api/v1/changes/{body['change_id']}/approve", json={}, headers=CSRF)
    sample = json.loads(d["sample"])
    ok = client.post("/api/v1/ingest/acc-pain001", content=json.dumps(sample), headers={"Content-Type": "application/json"})
    assert ok.status_code == 200, ok.text
    assert 'xmlns="urn:test:bank:pain001"' in ok.text
    # spec renders combined-source rules without crashing
    assert client.get(f"/api/v1/specs/{body['spec_id']}/export?format=html", headers=TOK).status_code == 200


def test_use_without_entry_and_spec_describes_join(client):
    u = client.post("/api/v1/accelerators/pacs008-to-mt103/use", headers=TOK,
                    json={"integration_id": "acc-mt103", "name": "pacs.008 to MT103"}).json()
    html = client.get(f"/api/v1/specs/{u['spec_id']}/export?format=html", headers=TOK).text
    assert "Combine" in html and "Not yet checked" in html


def test_fixed_and_header_values_fill_every_item_of_a_group():
    data = {"hdr": {"store": "ST-1"}, "rows": [{"sku": "A"}, {"sku": "B"}, {"sku": "C"}],
            "orders": [{"id": "O1", "lines": [{"n": 1}, {"n": 2}]}, {"id": "O2", "lines": [{"n": 1}]}]}
    out = apply_mapping(data, {"fields": [
        {"from": "rows[*].sku", "to": "items[*].sku"},
        {"value": "EA", "to": "items[*].unit"},
        {"from": "hdr.store", "to": "items[*].store"},
        {"from": "orders[*].lines[*].n", "to": "o[*].l[*].line"},
        {"from": "orders[*].id", "to": "o[*].l[*].order"}]})
    assert [i["unit"] for i in out["items"]] == ["EA", "EA", "EA"]
    assert [i["store"] for i in out["items"]] == ["ST-1"] * 3
    assert list(out["items"][0]) == ["sku", "unit", "store"]          # rule order is kept
    assert out["o"][0]["l"] == [{"line": 1, "order": "O1"}, {"line": 2, "order": "O1"}]
    assert out["o"][1]["l"] == [{"line": 1, "order": "O2"}]
    # nothing to broadcast onto: behaves as before (first item)
    assert apply_mapping({}, {"fields": [{"value": "x", "to": "a[*].b"}]}) == {"a": [{"b": "x"}]}
