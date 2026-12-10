import json

import pytest

from app.transform import TransformError, transform
from app.transform.formats import parse, serialize
from app.transform.mapping import apply_mapping


def test_json_to_xml_with_mapping_and_rename():
    spec = {
        "source": {"format": "json"}, "target": {"format": "xml"},
        "mapping": {"fields": [
            {"from": "a.b", "to": "Doc.Head.Value"},
            {"from": "a.list[*].n", "to": "Doc.Lines.Line[*].Num", "transform": "int"},
            {"to": "Doc.@version", "value": "2"},
        ], "rename": {"Value": "Renamed"}},
    }
    out = transform('{"a":{"b":"x","list":[{"n":"1"},{"n":"2.0"}]}}', spec).output
    assert '<Doc version="2">' in out
    assert "<Renamed>x</Renamed>" in out
    assert out.count("<Line>") == 2 and "<Num>2</Num>" in out


def test_xml_roundtrip_with_attributes_and_lists():
    xml = '<R a="1"><I>x</I><I>y</I><T k="v">txt</T></R>'
    tree = parse(xml, "xml")
    assert tree == {"R": {"@a": "1", "I": ["x", "y"], "T": {"@k": "v", "#text": "txt"}}}
    assert parse(serialize(tree, "xml"), "xml") == tree


def test_xml_to_json_passthrough_rename_drop():
    spec = {"source": {"format": "xml"}, "target": {"format": "json"},
            "mapping": {"mode": "passthrough", "rename": {"Name": "name"}, "drop": ["Secret"]}}
    out = json.loads(transform("<P><Name>A</Name><Secret>s</Secret></P>", spec).output)
    assert out == {"P": {"name": "A"}}


def test_csv_and_fixed_width():
    assert parse("a,b\n1,2\n", "csv") == {"rows": [{"a": "1", "b": "2"}]}
    opts = {"mode": "fixed_width", "fields": [{"name": "c", "start": 0, "length": 3},
                                              {"name": "q", "start": 3, "length": 5, "align": "right", "pad": "0"}]}
    text = serialize({"rows": [{"c": "AB", "q": 7}]}, "txt", opts)
    assert text == "AB 00007\n"
    assert parse(text, "txt", opts) == {"rows": [{"c": "AB", "q": "00007"}]}


def test_json_to_csv():
    spec = {"source": {"format": "json"}, "target": {"format": "csv", "options": {"columns": ["id", "n"]}},
            "mapping": {"fields": [{"from": "items[*].id", "to": "rows[*].id"},
                                   {"from": "items[*].name", "to": "rows[*].n"}]}}
    out = transform('{"items":[{"id":1,"name":"a"},{"id":2,"name":"b"}]}', spec).output
    assert out == "id,n\n1,a\n2,b\n"


def test_transforms_lookup_default_required():
    m = {"fields": [
        {"from": "d", "to": "D", "transform": "date:%Y-%m-%d->%d.%m.%Y"},
        {"from": "c", "to": "C", "lookup": {"salary": "SALA"}},
        {"from": "missing", "to": "M", "default": "dflt"},
        {"from": "m", "to": "MAT", "transform": ["upper", "pad:6:0"]},
    ]}
    assert apply_mapping({"d": "2026-12-10", "c": "salary", "m": "ab"}, m) == \
        {"D": "10.12.2026", "C": "SALA", "M": "dflt", "MAT": "0000AB"}
    with pytest.raises(Exception):
        apply_mapping({}, {"fields": [{"from": "x", "to": "y", "required": True}]})


def test_errors_report_stage():
    with pytest.raises(TransformError) as e:
        transform("{bad", {"source": {"format": "json"}, "target": {"format": "xml"}})
    assert e.value.stage == "parse"


def test_xslt_blocks_external_access(tmp_path):
    evil = """<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
      <xsl:template match="/"><x><xsl:copy-of select="document('/etc/passwd')"/></x></xsl:template>
    </xsl:stylesheet>"""
    with pytest.raises(TransformError):
        transform("<a/>", {"source": {"format": "xml"}, "target": {"format": "xml"}, "xslt": {"pre": evil}})


def test_xml_external_entities_not_resolved():
    xml = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>'
    tree = parse(xml, "xml")
    assert "root:" not in json.dumps(tree)


def test_fixed_width_card_settlement():
    from app.registry import registry
    integ = registry.get("card-settlement-flatfile")
    line = "202612104321COFFEE HOUSE        000000000650SGD\n"
    out = json.loads(transform(line, integ.request_spec()).output)
    assert out == {"transactions": [{"settlementDate": "2026-12-10", "cardLast4": "4321",
                                     "merchant": "COFFEE HOUSE", "amountMinor": 650, "currency": "SGD"}]}


def test_character_encodings():
    from app.transform import TransformError, transform
    spec = lambda enc=None: {"source": {"format": "csv", "options": {"delimiter": ";", **({"encoding": enc} if enc else {})}},  # noqa: E731
                             "target": {"format": "json"}, "mapping": {"fields": [{"from": "rows[*].city", "to": "c[*]"}]}, "xslt": {}}
    text = "name;city\nJosé;São Paulo\n"
    import json
    assert json.loads(transform(text.encode("utf-16"), spec()).output)["c"] == ["São Paulo"]          # BOM detected
    assert json.loads(transform(b"\xef\xbb\xbf" + text.encode(), spec()).output)["c"] == ["São Paulo"]  # UTF-8 BOM stripped
    assert json.loads(transform(text.encode("cp1252"), spec("cp1252")).output)["c"] == ["São Paulo"]
    import pytest
    with pytest.raises(TransformError) as e:
        transform(text.encode("cp1252"), spec())
    assert e.value.stage == "parse" and "encoding" in str(e.value)


def test_yaml_both_ways():
    from app.transform import transform
    import yaml
    src = "order:\n  id: O-1\n  lines:\n    - sku: A\n      qty: 2\n    - sku: B\n      qty: 1\n"
    out = transform(src, {"source": {"format": "yaml"}, "target": {"format": "yaml"}, "mapping": {"fields": [
        {"from": "order.id", "to": "ref"}, {"from": "order.lines[*].sku", "to": "items[*].code"}]}, "xslt": {}}).output
    assert yaml.safe_load(out) == {"ref": "O-1", "items": [{"code": "A"}, {"code": "B"}]}
    j = transform(src, {"source": {"format": "yaml"}, "target": {"format": "json"}, "mapping": {}, "xslt": {}})
    assert j.content_type == "application/json" and '"O-1"' in j.output
