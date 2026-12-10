"""Step 4 of closing partly-solved problems: record matching, golden records, fuzzy duplicates."""
import csv
import io
import json

import pytest

from app import recordmatch
from app.transform import transform
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}


@pytest.mark.parametrize("a,b,low,high", [
    ("Northwind Trading Pte. Ltd.", "NORTHWIND TRADING PTE LTD", 100, 100),
    ("Northwind Trading Pte Ltd", "Northwind Trdg", 100, 100),       # abbreviation and suffix
    ("Northwnd Trading", "Northwind Trading", 92, 99),               # typo
    ("Tan Mei Ling", "Mei Ling Tan", 100, 100),                      # word order
    ("Müller GmbH", "Muller", 100, 100),                             # accents and suffix
    ("Acme Industries", "Apex Industries", 0, 69.9),                 # different companies
    ("12 Orchard Road", "13 Orchard Road", 0, 89),                   # different house number
    ("Blue Ocean Foods", "Red River Foods", 0, 60),
])
def test_text_similarity(a, b, low, high):
    assert low <= recordmatch.text_score(a, b) <= high


LEFT = [{"vendor_id": "V1", "name": "Northwind Trading Pte Ltd", "postcode": "049315", "phone": "+65 6123 4567", "city": "Singapore"},
        {"vendor_id": "V2", "name": "Acme Industries", "postcode": "018989", "phone": "", "city": ""},
        {"vendor_id": "V3", "name": "Global Logistics Sdn Bhd", "postcode": "50450", "phone": "", "city": "KL"},
        {"vendor_id": "V4", "name": "Only In SAP Co", "postcode": "999999", "phone": "", "city": ""}]
RIGHT = [{"supplier_no": "S10", "supplier_name": "NORTHWIND TRDG", "zip": "049315", "tel": "61234567", "city": "Singapore", "updated": "2026-12-01"},
         {"supplier_no": "S11", "supplier_name": "Apex Industries", "zip": "018989", "tel": "", "city": "Singapore", "updated": "2026-11-01"},
         {"supplier_no": "S12", "supplier_name": "Global Logistic", "zip": "50450", "tel": "", "city": "Kuala Lumpur", "updated": "2026-12-05"}]
FIELDS = [{"left": "name", "right": "supplier_name", "weight": 3},
          {"left": "postcode", "right": "zip", "weight": 1, "method": "exact"},
          {"left": "phone", "right": "tel", "weight": 1, "method": "phone"}]


def test_match_lists_with_review_band_and_one_to_one():
    r = recordmatch.match(LEFT, RIGHT, FIELDS, auto=90, review=70)
    got = {(p["left"], p["right"]): p["status"] for p in r["pairs"]}
    assert got[(0, 0)] == "matched" and got[(2, 2)] == "matched"
    assert got[(1, 1)] == "review"                                  # same postcode, similar but different name
    assert r["left_unmatched"] == [3] and r["right_unmatched"] == []
    with pytest.raises(ValueError):
        recordmatch.match(LEFT, RIGHT, FIELDS, auto=60, review=70)


def test_golden_record_survivorship():
    g = recordmatch.golden({"name": "Northwind", "city": "", "upd": "2026-01-01"},
                           {"name": "NORTHWIND TRADING", "city": "Singapore", "upd": "2026-12-01"},
                           {"name": "longest", "upd": "newest:upd"}, ["name", "city", "upd"])
    assert g == {"name": "NORTHWIND TRADING", "city": "Singapore", "upd": "2026-12-01"}


def _csv(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def test_matching_jobs_api_review_export_and_xref(client):
    body = {"name": "SAP vs CRM", "left": {"name": "sap.csv", "content": _csv(LEFT)},
            "right": {"name": "crm.csv", "content": _csv(RIGHT)}, "fields": FIELDS,
            "left_key": "vendor_id", "right_key": "supplier_no", "survivorship": {"city": "longest"}}
    j = client.post("/api/v1/matching/jobs", headers=TOK, json=body).json()
    assert (j["matched"], j["review"], j["left_unmatched"]) == (2, 1, 1)
    d = client.get(f"/api/v1/matching/jobs/{j['id']}?status=review", headers=TOK).json()
    pair = d["pairs"][0]
    assert (pair["left_id"], pair["right_id"]) == ("V2", "S11")
    assert client.post(f"/api/v1/matching/jobs/{j['id']}/xref", headers=TOK,
                       json={"table": "supplier-xref", "left_system": "SAP", "right_system": "CRM"}).status_code == 409
    auto = next(p for p in client.get(f"/api/v1/matching/jobs/{j['id']}", headers=TOK).json()["pairs"] if p["status"] == "matched")
    assert client.post(f"/api/v1/matching/jobs/{j['id']}/pairs/{auto['n']}", headers=TOK, json={"accept": False}).status_code == 409
    s = client.post(f"/api/v1/matching/jobs/{j['id']}/pairs/{pair['n']}", headers=TOK, json={"accept": False}).json()
    assert (s["review"], s["rejected"]) == (0, 1)

    golden = list(csv.DictReader(io.StringIO(client.get(f"/api/v1/matching/jobs/{j['id']}/export?what=golden", headers=TOK).text)))
    nw = next(g for g in golden if g["left_id"] == "V1")
    assert nw["right_id"] == "S10" and nw["name"] == "Northwind Trading Pte Ltd"
    gl = next(g for g in golden if g["left_id"] == "V3")
    assert gl["city"] == "Kuala Lumpur"                                     # survivorship: longest
    assert len(golden) == 2 + 2 + 1                                         # 2 linked + V2, V4 + S11

    x = client.post(f"/api/v1/matching/jobs/{j['id']}/xref", headers=TOK,
                    json={"table": "supplier-xref", "left_system": "SAP", "right_system": "CRM"})
    assert x.status_code == 202, x.text
    checker_client(client).post(f"/api/v1/reference-tables/changes/{x.json()['id']}/approve", headers=CSRF, json={})
    t1 = client.post("/api/v1/reference-tables/supplier-xref/test", headers=TOK, json={"keys": ["SAP", "V1"], "column": "golden_id"}).json()
    t2 = client.post("/api/v1/reference-tables/supplier-xref/test", headers=TOK, json={"keys": ["CRM", "S10"], "column": "golden_id"}).json()
    assert t1["value"] == t2["value"]                                        # same supplier, one golden id
    assert client.get("/api/v1/matching/jobs", headers=TOK).json()[0]["id"] == j["id"]


def test_fuzzy_ref_in_a_mapping():
    tables = {"mpi": {"rows": [{"mpi": "P-0001", "match_key": "TAN WEI LING 19900421"},
                               {"mpi": "P-0002", "match_key": "TAN WEI LIN 19850101"}]}}
    calc = "fuzzy_ref('mpi', 'mpi', 'match_key', {family} + ' ' + {given} + ' ' + {dob}, 90)"
    spec = {"reference_tables": tables, "mapping": {"fields": [{"to": "mpi", "calc": calc}]}}
    out = lambda d: json.loads(transform(json.dumps(d), spec).output)  # noqa: E731
    assert out({"family": "Tan", "given": "Wei-Ling", "dob": "19900421"}) == {"mpi": "P-0001"}
    assert out({"family": "Tan", "given": "Wei Lin", "dob": "19850101"}) == {"mpi": "P-0002"}
    assert out({"family": "Tan", "given": "Wei Ling", "dob": "19700101"}) == {}       # same name, other birthday


def test_fuzzy_duplicates_in_the_pipeline(client):
    apply_change(client, "cust-onboard", """id: cust-onboard
name: Customer onboarding
duplicates: {fuzzy: [customer.name, customer.address], fuzzy_threshold: 90, action: reject}
mapping:
  fields:
    - {from: customer.name, to: name}
""")
    send = lambda n, a: client.post("/api/v1/ingest/cust-onboard",  # noqa: E731
                                    content=json.dumps({"customer": {"name": n, "address": a}}).encode())
    assert send("Northwind Trading Pte Ltd", "1 Orchard Road #05-01").status_code == 200
    dup = send("NORTHWIND TRADING PTE. LTD.", "1 Orchard Rd #05-01")
    assert dup.status_code == 409 and "Possible duplicate" in dup.text and "% similar" in dup.text
    assert send("Northwind Trading Pte Ltd", "88 Marina Bay").status_code == 200    # other address: not a duplicate
    assert send("Acme Industries", "1 Orchard Road #05-01").status_code == 200
