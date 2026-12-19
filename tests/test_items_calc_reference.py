"""Wave 1 of closing the 'partly solved' industry problems: calculations, reference tables, Excel input."""
import base64
import io
import json
from datetime import date, datetime

import pytest
from openpyxl import Workbook

from app.transform import TransformError, transform
from app.transform.mapping import MappingError, apply_mapping
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}


def run(data, fields, tables=None, src="json", tgt="json"):
    spec = {"source": {"format": src}, "target": {"format": tgt}, "mapping": {"fields": fields},
            "reference_tables": tables or {}}
    out = transform(data if isinstance(data, (bytes, str)) else json.dumps(data), spec).output
    return json.loads(out) if tgt == "json" else out


ORDER = {"o": {"ccy": "USD", "date": "2026-06-05", "items": [
    {"sku": "A", "qty": 3, "price": "9.99", "lines": [{"amt": 1}, {"amt": 2}]},
    {"sku": "B", "qty": 2, "price": "12.50", "lines": [{"amt": 5}]}]}}


# ------------------------------------------------------------------ calculations
def test_line_totals_and_header_aggregates():
    out = run(ORDER, [
        {"to": "lines[*].sku", "from": "o.items[*].sku"},
        {"to": "lines[*].total", "calc": "round({o.items[*].qty} * {o.items[*].price}, 2)"},
        {"to": "lines[*].sub", "calc": "sum({o.items[*].lines[*].amt})"},          # deeper repeat -> list per item
        {"to": "total", "calc": "sum({o.items[*].price})"},
        {"to": "count", "calc": "count({o.items[*].sku})"},
        {"to": "avg", "calc": "round(avg({o.items[*].qty}), 1)"},
        {"to": "max", "calc": "max({o.items[*].qty})"},
        {"to": "a_qty", "calc": "sum_if({o.items[*].qty}, {o.items[*].sku}, 'A')"},
        {"to": "n_b", "calc": "count_if({o.items[*].sku}, 'B')"},
    ])
    assert out["lines"] == [{"sku": "A", "total": 29.97, "sub": 3}, {"sku": "B", "total": 25, "sub": 5}]
    assert (out["total"], out["count"], out["avg"], out["max"]) == (22.49, 2, 2.5, 3)
    assert (out["a_qty"], out["n_b"]) == (3, 1)


@pytest.mark.parametrize("expr,expected", [
    ("0.1 + 0.2", 0.3),                       # exact decimals
    ("round(2.345, 2)", 2.35),                # half-up (business rounding)
    ("round_even(2.345, 2)", 2.34),           # banker's rounding
    ("round_to(10.12 * 1.09, 0.05)", 11.05),  # cash rounding to 5 cents
    ("ceil(1.01)", 2), ("floor(-1.5)", -2), ("abs(-3)", 3),
    ("10 // 3", 3), ("10 % 3", 1), ("2 ** 3", 8),
    ("'A' + 'B'", "AB"),
    ("'big' if 5 > 3 and not 1 > 2 else 'small'", "big"),
    ("'SGD' in ('SGD', 'MYR')", True),
    ("coalesce({missing}, 0) + 1", 1),
    ("text(12.50)", "12.5"),
])
def test_expression_language(expr, expected):
    assert run({"x": 1}, [{"to": "v", "calc": expr}])["v"] == expected


def test_missing_field_leaves_the_target_out_and_default_applies():
    assert run({"a": 1}, [{"to": "v", "calc": "{b} * 2"}]) == {}
    assert run({"a": 1}, [{"to": "v", "calc": "{b} * 2", "default": 0}]) == {"v": 0}


@pytest.mark.parametrize("expr,msg", [
    ("__import__('os').system('x')", "unknown function"),
    ("{a}.__class__", "not allowed"),
    ("open", "unknown name"),
    ("[x for x in (1,2)]", "not allowed"),
    ("1 / 0", "division by zero"),
    ("'abc' * 2", "not a number"),
    ("{items[*].n} + 1", "repeating field"),
    ("2 ** 1000", "power too large"),
    ("round({a}", "not valid"),
])
def test_unsafe_or_wrong_calculations_fail_clearly(expr, msg):
    with pytest.raises(MappingError, match=msg):
        apply_mapping({"a": 1, "items": [{"n": 1}, {"n": 2}]}, {"fields": [{"to": "v", "calc": expr}]})


# ------------------------------------------------------------------ reference tables
FX = {"key": ["from", "to"], "rows": [
    {"from": "USD", "to": "SGD", "rate": "1.30", "valid_from": "2026-01-01"},
    {"from": "USD", "to": "SGD", "rate": "1.35", "valid_from": "2026-06-01", "valid_to": "2026-06-30"},
    {"from": "USD", "to": "SGD", "rate": "1.33", "valid_from": "2026-07-01"}]}
COUNTRIES = {"rows": [{"code": "SG", "name": "Singapore", "region": "APAC"}, {"code": "IN", "name": "India"}]}


def test_fx_conversion_with_dated_rates():
    out = run(ORDER, [{"to": "lines[*].sgd",
                       "calc": "round({o.items[*].price} * ref_at('fx', 'rate', {o.date}, {o.ccy}, 'SGD'), 2)"},
                      {"to": "today", "calc": "num(ref('fx', 'rate', 'USD', 'SGD'))"}], {"fx": FX})
    assert [x["sgd"] for x in out["lines"]] == [13.49, 16.88]          # June rate 1.35
    assert out["today"] == (1.33 if date.today() >= date(2026, 7, 1) else 1.30)
    with pytest.raises(TransformError, match="No row in reference table 'fx'.*on 2025-01-01"):
        run(ORDER, [{"to": "x", "calc": "ref_at('fx', 'rate', '2025-01-01', 'USD', 'SGD')"}], {"fx": FX})


def test_lookup_table_on_missing_behaviours():
    t = {"countries": COUNTRIES}
    data = {"a": "SG", "b": "XX"}
    assert run(data, [{"to": "n", "from": "a", "lookup_table": "countries"}], t) == {"n": "Singapore"}
    assert run(data, [{"to": "r", "from": "a", "lookup_table": {"table": "countries", "column": "region"}}], t) == {"r": "APAC"}
    with pytest.raises(TransformError, match="No row in reference table 'countries' for code='XX'"):
        run(data, [{"to": "n", "from": "b", "lookup_table": "countries"}], t)
    assert run(data, [{"to": "n", "from": "b", "lookup_table": {"table": "countries", "default": "?"}}], t) == {"n": "?"}
    assert run(data, [{"to": "n", "from": "b", "lookup_table": {"table": "countries", "on_missing": "keep"}}], t) == {"n": "XX"}
    assert run(data, [{"to": "n", "from": "b", "lookup_table": {"table": "countries", "on_missing": "skip"}}], t) == {}
    with pytest.raises(TransformError, match="Reference table 'nope' not found"):
        run(data, [{"to": "n", "from": "a", "lookup_table": "nope"}])


def test_reference_table_from_csv_file_beside_integrations(tmp_path):
    (tmp_path / "reference").mkdir()
    (tmp_path / "reference" / "tax.csv").write_text("code,rate\nSTD,9\nZERO,0\n", encoding="utf-8")
    spec = {"mapping": {"fields": [{"to": "gross", "calc": "round({net} * (1 + ref('tax', 'rate', {code}) / 100), 2)"}]}}
    assert json.loads(transform('{"net": 100, "code": "STD"}', spec, tmp_path).output) == {"gross": 109}


def test_reference_tables_api_maker_checker_versions_and_engine(client):
    csv1 = "from,to,rate,valid_from\nUSD,SGD,1.30,2026-01-01\nEUR,SGD,1.45,2026-01-01\n"
    up = lambda content, **kw: client.post("/api/v1/reference-tables", headers=TOK, json={  # noqa: E731
        "name": "fx-test", "key": ["from", "to"], "file": {"name": "fx.csv", "content": content}, **kw})
    bad = up("from,to,rate,valid_from\nUSD,SGD,1.3,2026-01-01\nUSD,SGD,1.4,2026-01-01\n")
    assert bad.status_code == 422 and "unique" in bad.text
    assert up("from,to,rate,valid_from\nUSD,SGD,1.3,01/01/2026\n").status_code == 422
    r = up(csv1, description="Daily FX rates")
    assert r.status_code == 202, r.text
    cid = r.json()["id"]
    assert up(csv1).status_code == 409                                       # one pending change at a time
    assert client.post(f"/api/v1/reference-tables/changes/{cid}/approve", headers=TOK, json={}).status_code == 403
    assert client.post("/api/v1/reference-tables/fx-test/test", headers=TOK, json={"keys": ["USD", "SGD"]}).status_code == 404
    chk = checker_client(client)
    assert chk.post(f"/api/v1/reference-tables/changes/{cid}/reject", headers=CSRF, json={}).status_code == 422
    ok = chk.post(f"/api/v1/reference-tables/changes/{cid}/approve", headers=CSRF, json={})
    assert ok.status_code == 200 and ok.json()["status"] == "active"
    t = client.post("/api/v1/reference-tables/fx-test/test", headers=TOK, json={"keys": ["EUR", "SGD"], "column": "rate"}).json()
    assert t == {"found": True, "value": "1.45", "version": 1}

    # an integration uses the approved table; a new version applies to it at once after approval
    cfg = """id: fx-calc
name: FX calc
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: amount, to: amount}
    - {to: sgd, calc: "round({amount} * ref('fx-test', 'rate', {ccy}, 'SGD'), 2)"}
"""
    apply_change(client, "fx-calc", cfg)
    send = lambda: client.post("/api/v1/transform/preview", headers=TOK,  # noqa: E731
                               json={"integration_id": "fx-calc", "payload": '{"amount": 100, "ccy": "EUR"}'})
    assert json.loads(send().json()["output"])["sgd"] == 145
    wb = Workbook()
    ws = wb.active
    ws.append(["from", "to", "rate", "valid_from"])
    ws.append(["EUR", "SGD", 1.5, datetime(2026, 1, 1)])
    buf = io.BytesIO()
    wb.save(buf)
    r2 = client.post("/api/v1/reference-tables", headers=TOK, json={
        "name": "fx-test", "key": ["from", "to"], "comment": "new rates",
        "file": {"name": "fx.xlsx", "content": base64.b64encode(buf.getvalue()).decode(), "encoding": "base64"}})
    assert r2.status_code == 202 and r2.json()["version"] == 2
    chk.post(f"/api/v1/reference-tables/changes/{r2.json()['id']}/approve", headers=CSRF, json={})
    assert json.loads(send().json()["output"])["sgd"] == 150
    detail = client.get("/api/v1/reference-tables/fx-test", headers=TOK).json()
    assert detail["current"]["version"] == 2 and [h["status"] for h in detail["history"]] == ["active", "retired"]
    assert "EUR,SGD,1.5,2026-01-01" in client.get("/api/v1/reference-tables/fx-test/download", headers=TOK).text
    assert any(x["name"] == "fx-test" for x in client.get("/api/v1/reference-tables", headers=TOK).json())

    # retire: mappings then fail with a clear error
    rr = client.post("/api/v1/reference-tables/fx-test/retire", headers=TOK, json={"comment": "replaced"})
    chk.post(f"/api/v1/reference-tables/changes/{rr.json()['id']}/approve", headers=CSRF, json={})
    p = send()
    assert "Reference table 'fx-test' not found" in p.text
    audit = client.get("/api/v1/audit?q=reference.", headers=TOK)
    if audit.status_code == 200:
        assert "reference.upload_approved" in audit.text


# ------------------------------------------------------------------ Excel as a message
def _xlsx(rows, title="Orders", extra_sheet=False):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for r in rows:
        ws.append(r)
    if extra_sheet:
        wb.create_sheet("Notes").append(["note"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_excel_input_rows_dates_numbers_and_sheets():
    data = _xlsx([["PO", "Qty", "Price", "Due"], ["P1", 3, 9.5, date(2026, 12, 10)], [None, None, None, None],
                  ["P2", 2.0, 12, datetime(2026, 12, 11, 9, 30)]], extra_sheet=True)
    out = run(data, [{"to": "orders[*].po", "from": "rows[*].PO"},
                     {"to": "orders[*].value", "calc": "{rows[*].Qty} * {rows[*].Price}"},
                     {"to": "orders[*].due", "from": "rows[*].Due"}], src="xlsx")
    assert out["orders"] == [{"po": "P1", "value": 28.5, "due": "2026-12-10"},
                             {"po": "P2", "value": 24, "due": "2026-12-11T09:30:00"}]
    csv_out = transform(data, {"source": {"format": "xlsx"}, "target": {"format": "csv"}}).output
    assert csv_out.splitlines()[:2] == ["PO,Qty,Price,Due", "P1,3,9.5,2026-12-10"]
    spec = {"source": {"format": "xlsx", "options": {"all_sheets": True}}, "target": {"format": "json"}}
    assert set(json.loads(transform(data, spec).output)["sheets"]) == {"Orders", "Notes"}
    spec["source"]["options"] = {"sheet": "Missing"}
    with pytest.raises(TransformError, match="No sheet 'Missing'"):
        transform(data, spec)
    with pytest.raises(TransformError, match="Not a readable Excel"):
        transform(b"not a workbook", {"source": {"format": "xlsx"}})
    # stored and resent as base64 text
    assert run(base64.b64encode(data).decode(), [{"to": "n", "calc": "count({rows[*].PO})"}], src="xlsx") == {"n": 2}


def test_excel_message_through_the_pipeline(client):
    apply_change(client, "xlsx-orders", """id: xlsx-orders
name: Excel orders
source: {format: xlsx}
target: {format: json}
mapping:
  fields:
    - {from: "rows[*].PO", to: "orders[*].id"}
    - {to: total, calc: "sum({rows[*].Amount})"}
""")
    data = _xlsx([["PO", "Amount"], ["P1", 10.25], ["P2", 4.75]])
    r = client.post("/api/v1/ingest/xlsx-orders", content=data,
                    headers={"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
    assert r.status_code == 200, r.text
    assert json.loads(r.text) == {"orders": [{"id": "P1"}, {"id": "P2"}], "total": 15}
    m = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()
    assert base64.b64decode(m["request_payload"]) == data          # stored as base64, so it can be resent
    again = client.post(f"/api/v1/messages/{m['id']}/resend", headers=TOK, json={})
    assert again.status_code == 200, again.text


def test_specification_explains_calculations_and_table_lookups():
    from app.specs import _source_text, describe_rule
    rule = {"to": "x", "calc": "round({o.items[*].price} * ref('fx', 'rate', {o.ccy}, 'SGD'), 2)"}
    assert describe_rule(rule) == "Calculate round([price] * reference value('fx', 'rate', [ccy], 'SGD'), 2) (exact decimals)"
    assert _source_text(rule) == "o.items[*].price, o.ccy"
    assert describe_rule({"from": "a", "to": "b", "lookup_table": "countries"}) == \
        "Look up in reference table 'countries'; reject the message if not found"


def test_time_between_and_the_last_item():
    shipment = {"events": [{"code": "PU", "time": "2026-12-10T17:05:00+08:00"},
                           {"code": "AF", "time": "2026-12-11T02:40:00+08:00"},
                           {"code": "OD", "time": "2026-12-11T09:10:00Z"}]}
    out = run(shipment, [
        {"to": "last", "from": "events[-1].code"},
        {"to": "transit_h", "calc": "round(hours_between({events[0].time}, {events[-1].time}), 1)"},
        {"to": "on_time", "calc": "1 if hours_between({events[0].time}, {events[-1].time}) <= 24 else 0"},
        {"to": "days", "calc": "days_between('2026-12-01', '2026-12-19')"}])
    assert out == {"last": "OD", "transit_h": 24.1, "on_time": 0, "days": 18}
    with pytest.raises(TransformError, match="not a date"):
        run(shipment, [{"to": "x", "calc": "hours_between({events[0].code}, {events[-1].time})"}])
    with pytest.raises(TransformError, match="can be read but not written"):
        run(shipment, [{"to": "rows[-1].x", "from": "events[0].code"}])


def test_a_misspelt_mapping_key_is_refused_when_proposed_but_running_ones_keep_running(client):
    from app.registry import registry
    conf = """id: typo-check
name: Typo check
inbound: {type: http, auth: {type: none}}
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: amount, to: amount, tranform: "fixed:2"}
"""
    r = client.put("/api/v1/integrations/typo-check", headers=TOK, json={"content": conf})
    assert r.status_code == 422 and "unknown key 'tranform' (did you mean 'transform'?)" in r.text
    assert registry.parse_text(conf).id == "typo-check"     # already running before the upgrade: still loads
    r = client.put("/api/v1/integrations/typo-check", headers=TOK,
                   json={"content": conf.replace("tranform", "transform")})
    assert r.status_code == 202
