"""Step 5 of closing partly-solved problems: mainframe files (EBCDIC, copybooks), XBRL names, list roots."""
import base64
import json

import pytest

from app.transform import TransformError, formats, transform
from app.transform.cobol import parse_copybook, size
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CB = """000100* Account record (fixed-format copybook with sequence numbers)
000200 01 ACCOUNT-REC.
000300    05 ACC-NO           PIC 9(10).
000400    05 ACC-NAME         PIC X(20).
000500    05 BALANCE          PIC S9(9)V99 COMP-3.
000600    05 LIMIT-AMT        PIC 9(7)V99.
000700    05 DELTA            PIC S9(5)V99.
000800    05 TXN-COUNT        PIC S9(4) COMP.
000900    05 BIG-COUNT        PIC 9(9) BINARY.
001000    05 RATE             PIC SV999 COMP-3.
001100    05 N-PHONES         PIC 9.
001200    05 PHONES OCCURS 3 TIMES DEPENDING ON N-PHONES.
001300       10 PHONE         PIC X(10).
001400    05 ALT-NAME REDEFINES ACC-NAME PIC X(20).
001500    05 STATUS-CODE      PIC X.
001600       88 ACTIVE        VALUE 'A'.
001700    05 FILLER           PIC X(2).
"""
REC = {"ACC-NO": 1234567890, "ACC-NAME": "TAN WEI LING", "BALANCE": -1250.5, "LIMIT-AMT": 5000.25, "DELTA": -12.34,
       "TXN-COUNT": -7, "BIG-COUNT": 123456789, "RATE": 0.035, "N-PHONES": 2,
       "PHONES": [{"PHONE": "6581234567"}, {"PHONE": "6590000000"}], "STATUS-CODE": "A"}


def test_copybook_layout_and_sizes():
    lay = parse_copybook(CB)
    assert lay.name == "ACCOUNT-REC"
    f = {c.name: c for c in lay.children}
    assert (f["BALANCE"].length, f["TXN-COUNT"].length, f["BIG-COUNT"].length, f["RATE"].length) == (6, 2, 4, 2)
    assert f["PHONES"].occurs == 3 and f["PHONES"].depending == "N-PHONES"
    assert size(lay) == 10 + 20 + 6 + 9 + 7 + 2 + 4 + 2 + 1 + 30 + 1 + 2


@pytest.mark.parametrize("enc", ["cp037", "cp500", "ascii"])
def test_round_trip_in_ebcdic_and_ascii(enc):
    data = base64.b64decode(formats.serialize({"records": [REC, {**REC, "N-PHONES": 0, "PHONES": []}]}, "cobol",
                                              {"copybook": CB, "encoding": enc}))
    assert len(data) == 2 * 94
    back = formats.parse(data, "cobol", {"copybook": CB, "encoding": enc})["records"]
    assert back[0] == REC and back[1]["PHONES"] == [] and back[1]["STATUS-CODE"] == "A"


def test_known_byte_patterns():
    one = "       01 R.\n          05 P PIC S9(5)V99 COMP-3.\n          05 Z PIC S9(3).\n          05 T PIC X(2).\n"
    raw = bytes.fromhex("0001234d") + "12".encode("cp037") + bytes([0xD3]) + "AB".encode("cp037")
    assert formats.parse(raw, "cobol", {"copybook": one})["records"] == [{"P": -12.34, "Z": -123, "T": "AB"}]
    asc = b"\x00\x01\x23\x4c" + b"12L" + b"AB"                  # ASCII overpunch: L = -3
    assert formats.parse(asc, "cobol", {"copybook": one, "encoding": "ascii"})["records"][0]["Z"] == -123
    assert formats.parse(raw, "cobol", {"copybook": one, "numbers": "string"})["records"][0]["P"] == "-12.34"


def test_line_sequential_and_errors():
    cb = "01 R.\n   05 A PIC X(3).\n   05 N PIC 9(4).\n"
    txt = "ABC0012\nXY 0003\n"
    out = formats.parse(txt.encode(), "cobol", {"copybook": cb, "encoding": "ascii", "line_sequential": True})
    assert out["records"] == [{"A": "ABC", "N": 12}, {"A": "XY", "N": 3}]
    assert formats.serialize(out, "cobol", {"copybook": cb, "encoding": "ascii", "line_sequential": True}) == txt
    with pytest.raises(TransformError, match="not a multiple of the record length 7"):
        transform(b"ABCDEFGHI", {"source": {"format": "cobol", "options": {"copybook": cb, "encoding": "ascii"}}})
    with pytest.raises(TransformError, match="needs options.copybook"):
        transform(b"x", {"source": {"format": "cobol"}})
    with pytest.raises(TransformError, match="more than 4 digits"):
        transform('{"records": [{"A": "X", "N": 12345}]}', {"target": {"format": "cobol", "options": {"copybook": cb}}})
    with pytest.raises(TransformError, match="COMP-1"):
        transform(b"x", {"source": {"format": "cobol", "options": {"copybook": "01 R.\n 05 F COMP-1."}}})


def test_mainframe_file_through_the_pipeline_and_resend(client):
    cb = "01 R.\n   05 ID PIC 9(6).\n   05 AMT PIC S9(7)V99 COMP-3.\n"
    apply_change(client, "mf-payments", "id: mf-payments\nname: Mainframe payments\nsource:\n  format: cobol\n"
                 "  options:\n    encoding: cp037\n    copybook: |\n      01 R.\n         05 ID PIC 9(6).\n"
                 "         05 AMT PIC S9(7)V99 COMP-3.\ntarget: {format: json}\n")
    data = base64.b64decode(formats.serialize({"records": [{"ID": 1, "AMT": 10.5}, {"ID": 2, "AMT": -3}]}, "cobol",
                                              {"copybook": cb}))
    r = client.post("/api/v1/ingest/mf-payments", content=data)
    assert r.status_code == 200 and json.loads(r.text) == {"records": [{"ID": 1, "AMT": 10.5}, {"ID": 2, "AMT": -3}]}
    again = client.post(f"/api/v1/messages/{r.headers['X-Message-Id']}/resend", headers=TOK, json={})
    assert again.status_code == 200


def test_xbrl_names_from_data_with_namespaces():
    data = {"rows": [{"c": "Revenue", "v": 5}, {"c": "Assets", "v": 9}, {"c": "Revenue", "v": 4}]}
    spec = {"target": {"format": "xml", "options": {"namespaces": {"x": "urn:x", "t": "urn:t"}}},
            "mapping": {"fields": [{"from": "rows[*].c", "to": "x:report.f[*].name", "transform": "prefix:t:"},
                                   {"from": "rows[*].v", "to": "x:report.f[*].#text"},
                                   {"value": "c1", "to": "x:report.f[*].@contextRef"}],
                        "name_from": [{"items": "x:report.f", "key": "name"}]}}
    out = transform(json.dumps(data), spec).output
    assert '<x:report xmlns:x="urn:x" xmlns:t="urn:t">' in out
    assert out.count('<t:Revenue contextRef="c1">') == 2 and '<t:Assets contextRef="c1">9</t:Assets>' in out
    with pytest.raises(TransformError, match="prefix 'zz'"):
        transform('{"a": 1}', {"target": {"format": "xml", "options": {"namespaces": {"x": "urn:x"}}},
                               "mapping": {"fields": [{"from": "a", "to": "x:r.zz:b"}]}})
    js = transform(json.dumps(data), {"mapping": {"fields": [{"from": "rows[*].c", "to": "f[*].k"},
                                                             {"from": "rows[*].v", "to": "f[*].#text"}],
                                                  "name_from": [{"items": "f", "key": "k"}]}}).output
    assert json.loads(js) == {"Revenue": [5, 4], "Assets": 9}


def test_unwrap_gives_a_list_root():
    spec = {"mapping": {"fields": [{"value": "add", "to": "ops[0].op"}, {"from": "t", "to": "ops[0].value"}],
                        "unwrap": "ops"}}
    assert json.loads(transform('{"t": "x"}', spec).output) == [{"op": "add", "value": "x"}]
