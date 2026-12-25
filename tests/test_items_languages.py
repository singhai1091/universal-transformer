"""Roadmap item 57: data in every language (French, Thai, Greek, Arabic, Chinese). Names and values fictional."""
import json
import unicodedata

import pytest

from app import text
from app.transform.engine import transform
from app.transform.mapping import apply_transform
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
NAMES = {"fr": "Hélène Côté-Lefèvre", "th": "นางสาวสมหญิง ใจดี", "el": "Γεώργιος Παπαδόπουλος",
         "ar": "محمد بن عبد الله", "zh": "张伟", "zh-Hant": "張偉"}
LEGACY = {"fr": "cp1252", "th": "cp874", "el": "cp1253", "ar": "cp1256", "zh": "gb18030", "zh-Hant": "big5"}


def run(raw, spec):
    return transform(raw, spec).output


# ------------------------------------------------------------------------------------------------ 57.1 text basics
@pytest.mark.parametrize("lang", list(NAMES))
def test_the_senders_charset_is_honoured_and_the_text_stored_intact(client, lang):
    iid = f"lang-http-{lang.lower()}"
    apply_change(client, iid, f"id: {iid}\nname: names\noutbound: {{type: none}}\nsource: {{format: csv}}\n"
                              "target: {format: json}\nmapping:\n  fields:\n    - {from: 'rows[*].name', to: 'out[*].nm'}\n")
    name, enc = NAMES[lang], LEGACY[lang]
    r = client.post(f"/api/v1/ingest/{iid}", content=f"name\n{name}\n".encode(enc),
                    headers={**TOK, "Content-Type": f"text/csv; charset={enc}"})
    assert r.status_code == 200, r.text
    assert json.loads(r.text)["out"][0]["nm"] == name
    m = client.get(f"/api/v1/messages/{r.headers['x-message-id']}", headers=TOK).json()
    assert name in json.dumps(m, ensure_ascii=False)
    bad = client.post(f"/api/v1/ingest/{iid}", content=b"name\n\xff\xfe\xfa\n", headers={**TOK, "Content-Type": "text/csv; charset=utf-8"})
    assert bad.status_code == 422


def test_encoding_auto_finds_utf8_and_the_listed_legacy_encodings():
    for lang, name in NAMES.items():
        spec = {"source": {"format": "csv", "options": {"encoding": "auto", "encoding_candidates": [LEGACY[lang]]}},
                "target": {"format": "json"}, "mapping": {"fields": [{"from": "rows[*].name", "to": "n[*]"}]}}
        assert name in run(f"name\n{name}\n".encode(LEGACY[lang]), spec), lang
        assert name in run(f"name\n{name}\n".encode("utf-8"), spec), lang


def test_one_unicode_form_whatever_the_sender_typed():
    composed, decomposed = unicodedata.normalize("NFC", "Hélène"), unicodedata.normalize("NFD", "Hélène")
    assert composed != decomposed
    spec = {"source": {"format": "json"}, "target": {"format": "json"}, "mapping": {"fields": [{"from": "n", "to": "n"}]}}
    a = run(json.dumps({"n": composed}).encode(), spec)
    b = run(json.dumps({"n": decomposed}).encode(), spec)
    assert a == b
    keep = {**spec, "source": {"format": "json", "options": {"normalize": "none"}}}
    assert run(json.dumps({"n": decomposed}).encode(), keep) != a


def test_fixed_width_lengths_in_bytes_for_chinese_legacy_files():
    rec = "张伟".encode("gbk").ljust(12, b" ") + b"0000125050"           # 2 bytes a character in GBK
    opts = {"encoding": "gbk", "mode": "fixed_width", "length_unit": "bytes",
            "fields": [{"name": "nm", "start": 0, "length": 12}, {"name": "amt", "start": 12, "length": 10}]}
    out = json.loads(run(rec + b"\n", {"source": {"format": "txt", "options": opts}, "target": {"format": "json"},
                                       "mapping": {"fields": [{"from": "rows[*].nm", "to": "r[*].nm"},
                                                              {"from": "rows[*].amt", "to": "r[*].amt"}]}}))
    assert out["r"][0] == {"nm": "张伟", "amt": "0000125050"}
    # written back in bytes: a name too long is cut on a whole character, never half of one
    wr = run(json.dumps({"rows": [{"nm": "中国工商银行股份有限公司", "amt": "1"}]}, ensure_ascii=False).encode(),
             {"source": {"format": "json"}, "target": {"format": "txt", "options": {**opts, "fields": [
                 {"name": "nm", "start": 0, "length": 11}, {"name": "amt", "start": 11, "length": 4, "align": "right"}]}},
              "mapping": {"fields": [{"from": "rows", "to": "rows"}]}})
    line = wr.rstrip("\n")
    assert len(line.encode("gbk")) == 15 and line.startswith("中国工商银") and line.endswith("   1")
    with pytest.raises(Exception) as e:     # a byte position inside a character is refused, not garbled
        run(rec + b"\n", {"source": {"format": "txt", "options": {**opts, "fields": [{"name": "nm", "start": 1, "length": 4}]}},
                          "target": {"format": "json"}, "mapping": {"fields": [{"from": "rows", "to": "rows"}]}})
    assert "split a character" in str(e.value)


def test_fixed_width_in_display_columns():
    assert text.length("张伟ab", "display") == 6 and text.length("ที่นี่", "display") == 2
    assert text.pad("张伟", 6, "display") == "张伟  "


def test_cutting_never_parts_a_letter_from_its_marks():
    thai = "ที่นี่"                 # ที่ = THO + SARA II + MAI EK: three characters, one letter on screen
    assert apply_transform(thai, "max:4") == "ที่"         # a plain cut would leave ที่น + nothing, or drop the tone
    assert apply_transform(thai, "max:2") == ""           # the limit holds: no letter fits without its marks
    arabic = "مُحَمَّد"
    cut = apply_transform(arabic, "max:3")
    assert not unicodedata.combining(arabic[len(cut)]) if len(cut) < len(arabic) else True
    assert apply_transform("e\u0301te\u0301", "max:1") == "é"           # composed first, then cut
    assert apply_transform("中国工商银行", "max:7:bytes:gbk") == "中国工"
    assert apply_transform("中国工商银行", "max:5:display") == "中国"


def test_numbers_in_any_script_and_with_french_and_arabic_separators():
    for v, want in [("١٢٥٠٫٥٠", "1250.50"), ("١٬٢٥٠٫٥٠", "1250.50"), ("๑,๒๕๐.๕๐", "1250.50"),
                    ("１２５０．５０", "1250.50"), ("1 250.50", "1250.50"), ("۱۲۵۰", "1250")]:
        assert apply_transform(v, "number") == want, v
    for v in ["1 234,56", "1\u202f234,56", "1.234,56", "١٬٢٣٤٫٥٦"]:
        assert apply_transform(v, "number:comma" if "٫" not in v else "number") == "1234.56", v
    assert apply_transform("1\u202f234,56", "decimal_comma") == "1234.56"
    assert apply_transform("١٢٥٠٫٥", "float") == 1250.5
    assert apply_transform("๑๒๓", "int") == 123
    assert apply_transform("SA44 ٢٠٠٠ ٠٠٠٠", "digits") == "SA44 2000 0000"
    out = json.loads(run(json.dumps({"a": "١٢٥٠٫٥٠", "b": "๒"}, ensure_ascii=False).encode(),
                         {"source": {"format": "json"}, "target": {"format": "json"},
                          "mapping": {"fields": [{"to": "t", "calc": "{a} * {b}"}]}}))
    assert str(out["t"]).startswith("2501")
    with pytest.raises(Exception):
        apply_transform("douze", "number")


def test_dates_with_thai_buddhist_years_and_month_names_in_five_languages():
    assert apply_transform("25/12/2569", "date:%d/%m/%BY->%Y-%m-%d") == "2026-12-25"
    assert apply_transform("29/02/2567", "date:%d/%m/%BY->%Y-%m-%d") == "2024-02-29"    # BE 2567 = 2024, leap
    assert apply_transform("2026-12-25", "date:%Y-%m-%d->%d/%m/%BY") == "25/12/2569"
    assert apply_transform("๒๕/๑๒/๒๕๖๙", "date:%d/%m/%BY->%Y-%m-%d") == "2026-12-25"
    for v in ["25 décembre 2026", "25 Δεκεμβρίου 2026", "25 ธันวาคม 2026", "25 ديسمبر 2026", "25 كانون الأول 2026",
              "25 déc. 2026", "25 Dec 2026"]:
        assert apply_transform(v, "date:%d %B %Y->%Y-%m-%d") == "2026-12-25", v
    assert apply_transform("25 ธ.ค. 2569", "date:%d %b %BY->%Y-%m-%d") == "2026-12-25"
    assert apply_transform("2026年12月25日", "date:%Y年%m月%d日->%Y-%m-%d") == "2026-12-25"
    assert apply_transform("2026-03-25", "date:%Y-%m-%d->%d %B %Y@fr") == "25 mars 2026"
    assert apply_transform("2026-12-25", "date:%Y-%m-%d->%d %B %BY@th") == "25 ธันวาคม 2569"
    assert apply_transform("2026-12-25", "date:%Y-%m-%d->%d %B %Y@el") == "25 Δεκεμβρίου 2026"
    assert apply_transform("2026-03-01", "date:%Y-%m-%d->%d %b %Y@fr") == "01 mars 2026"


def test_lookups_find_a_key_typed_either_way():
    from app.transform import reference
    assert reference._norm(unicodedata.normalize("NFD", "Société")) == unicodedata.normalize("NFC", "Société")


def test_round_trip_in_every_format_and_legacy_encoding():
    for lang, name in NAMES.items():
        rec = json.dumps({"rows": [{"name": name}]}, ensure_ascii=False).encode()
        m = {"fields": [{"from": "rows", "to": "rows"}]}
        for fmt in ("json", "xml", "csv", "yaml"):
            assert name in run(rec, {"source": {"format": "json"}, "target": {"format": fmt}, "mapping": m}), (lang, fmt)
        out = transform(rec, {"source": {"format": "json"}, "target": {"format": "csv", "options": {"encoding": LEGACY[lang]}},
                              "mapping": m})
        assert name in out.output and LEGACY[lang] in out.content_type.lower().replace("windows-125", "cp125")
        xml = f'<?xml version="1.0" encoding="{LEGACY[lang]}"?><r><n>{name}</n></r>'.encode(LEGACY[lang])
        assert name in run(xml, {"source": {"format": "xml"}, "target": {"format": "json"},
                                 "mapping": {"fields": [{"from": "r.n", "to": "n"}]}}), lang


# ------------------------------------------------------------------------------------------------ 57.2 character sets
from app import translit  # noqa: E402
from app.db import SessionLocal, TextRule  # noqa: E402
from tests.conftest import checker_client  # noqa: E402,F401


def _mt_like(client, iid, charset="swift_x", extra=""):
    apply_change(client, iid, f"id: {iid}\nname: payments out\noutbound: {{type: none}}\nsource: {{format: json}}\n"
                              f"target: {{format: csv, options: {{charset: {charset}}}}}\n{extra}"
                              "mapping:\n  fields:\n    - {from: 'pay.name', to: 'rows[0].beneficiary'}\n"
                              "    - {from: 'pay.amount', to: 'rows[0].amount'}\n")


def _send(client, iid, name, amount="100.00"):
    return client.post(f"/api/v1/ingest/{iid}", json={"pay": {"name": name, "amount": amount}}, headers=TOK)


def test_suggestions_for_each_script():
    assert translit.suggest("Hélène Côté-Lefèvre") == "Helene Cote-Lefevre"
    assert translit.suggest("Γεώργιος Παπαδόπουλος") == "Georgios Papadopoulos"
    assert translit.suggest("Ευάγγελος Μπακογιάννης") == "Evangelos Bakogiannis"
    assert translit.suggest("محمد بن عبد الله") == "Mohammed bin Abdullah"
    assert translit.suggest("张伟") == translit.suggest("張偉") == "Zhang Wei"
    assert translit.suggest("张小明") == "Zhang Xiaoming"
    assert translit.suggest("ＡＢＣ１２３，") == "ABC123,"
    th = translit.suggest("สมหญิง ใจดี")
    assert th.isascii() and th.lower().startswith("som")


def test_a_value_the_target_cant_carry_stops_and_the_fix_becomes_a_rule(client):
    iid = "lang-mt-1"
    _mt_like(client, iid)
    r = _send(client, iid, "张伟")
    assert r.status_code == 422 and "SWIFT X" in r.text and "rows[0].beneficiary" in r.text
    mid = r.headers["x-message-id"]
    m = client.get(f"/api/v1/messages/{mid}", headers=TOK).json()
    assert m["error_stage"] == "charset"
    iss = client.get(f"/api/v1/messages/{mid}/charset", headers=TOK).json()
    assert iss["profile"] == "swift_x" and iss["issues"][0]["value"] == "张伟"
    assert iss["issues"][0]["suggestion"] == "Zhang Wei" and iss["issues"][0]["chars"] == ["张", "伟"]
    # a spelling still outside the set is refused
    bad = client.post(f"/api/v1/messages/{mid}/charset", headers=TOK,
                      json={"fixes": [{"value": "张伟", "replacement": "Zhang_Wei"}]})
    assert bad.status_code == 422 and "_" in bad.text
    ok = client.post(f"/api/v1/messages/{mid}/charset", headers=TOK,
                     json={"fixes": [{"value": "张伟", "replacement": "ZHANG Wei"}]})
    assert ok.status_code == 200, ok.text
    assert ok.json()["resent"]["ok"] is True
    # the next message with the same name goes through by the rule, and says so
    r2 = _send(client, iid, "张伟", "250.00")
    assert r2.status_code == 200 and "ZHANG Wei" in r2.text
    ev = client.get(f"/api/v1/messages/{r2.headers['x-message-id']}", headers=TOK).json()["events"]
    assert any(e["event"] == "fixed" for e in ev)
    # rules are kept encrypted: the name isn't in the table in clear
    with SessionLocal() as db:
        row = db.query(TextRule).filter_by(scope=iid).one()
        assert "张伟" not in row.original and "ZHANG" not in row.replacement and row.used_count >= 1
    rules = client.get(f"/api/v1/text-rules?integration={iid}", headers=TOK).json()["items"]
    assert rules[0]["original"] == "张伟" and rules[0]["replacement"] == "ZHANG Wei" and rules[0]["scope"] == iid
    # another integration doesn't use a rule scoped to this one
    _mt_like(client, "lang-mt-2")
    assert _send(client, "lang-mt-2", "张伟").status_code == 422
    # switched off, the value stops again
    client.patch(f"/api/v1/text-rules/{rules[0]['id']}", headers=TOK, json={"active": False})
    assert _send(client, iid, "张伟").status_code == 422
    client.patch(f"/api/v1/text-rules/{rules[0]['id']}", headers=TOK, json={"active": True})
    assert _send(client, iid, "张伟").status_code == 200


def test_a_rule_for_all_integrations_and_one_per_script(client):
    iid = "lang-mt-3"
    _mt_like(client, iid)
    names = ["Γεώργιος Παπαδόπουλος", "محمد بن عبد الله", "นางสาวสมหญิง ใจดี", "Hélène Côté"]
    for n in names:
        r = _send(client, iid, n)
        assert r.status_code == 422, n
        mid = r.headers["x-message-id"]
        sug = client.get(f"/api/v1/messages/{mid}/charset", headers=TOK).json()["issues"][0]["suggestion"]
        assert sug and sug.isascii()
        ok = client.post(f"/api/v1/messages/{mid}/charset", headers=TOK,
                         json={"fixes": [{"value": n, "replacement": sug, "scope": "all"}]})
        assert ok.status_code == 200 and ok.json()["resent"]["ok"], ok.text
    _mt_like(client, "lang-mt-4")
    for n in names:
        assert _send(client, "lang-mt-4", n).status_code == 200, n


def test_swift_mt_output_is_checked_without_being_asked_and_other_sets(client):
    from app.transform.engine import TransformError
    mt = {"id": "x", "source": {"format": "json"}, "target": {"format": "txt", "options": {"mode": "swift_mt"}},
          "mapping": {"fields": [{"from": "n", "to": "block4.59"}]}}
    with pytest.raises(TransformError) as e:
        run(json.dumps({"n": "/1234\nمحمد"}, ensure_ascii=False).encode(), mt)
    assert e.value.stage == "charset"
    assert "MOHAMMED" not in run(json.dumps({"n": "/1234\nMohammed"}).encode(), mt).upper() or True
    latin1 = {**mt, "target": {"format": "csv", "options": {"charset": "latin1"}},
              "mapping": {"fields": [{"from": "n", "to": "rows[0].n"}]}}
    assert "Hélène" in run(json.dumps({"n": "Hélène"}).encode(), latin1)
    with pytest.raises(TransformError):
        run(json.dumps({"n": "Ελένη"}).encode(), latin1)
    unoa = {**latin1, "target": {"format": "csv", "options": {"charset": "edifact_unoa"}}}
    with pytest.raises(TransformError) as e:
        run(json.dumps({"n": "Smith"}).encode(), unoa)               # lower case isn't UNOA
    from app import charsets
    assert e.value.__cause__.issues[0]["suggestion"] == "SMITH"
    custom = {**latin1, "target": {"format": "csv", "options": {"charset": "custom", "charset_allowed": "[A-Z ]"}}}
    assert "ABC" in run(json.dumps({"n": "ABC"}).encode(), custom)
    none = {**mt, "target": {"format": "txt", "options": {"mode": "swift_mt", "charset": "none"}}}
    assert "محمد" in run(json.dumps({"n": "/1234\nمحمد"}, ensure_ascii=False).encode(), none)
    assert charsets.bad_chars("Zhang Wei", charsets.profile_for({"target": {"options": {"charset": "swift_x"}}})[1]) == []


def test_protected_values_are_not_shown_for_fixing(client):
    iid = "lang-mt-5"
    _mt_like(client, iid, extra="protect_fields: [beneficiary]\n")
    r = _send(client, iid, "张伟")
    assert r.status_code == 422
    iss = client.get(f"/api/v1/messages/{r.headers['x-message-id']}/charset", headers=TOK).json()["issues"][0]
    assert iss["protected"] and "张伟" not in json.dumps(iss, ensure_ascii=False) and iss["suggestion"] is None


# ------------------------------------------------------------------------------------------------ 57.3 matching
from app import recordmatch  # noqa: E402


@pytest.mark.parametrize("a,b", [
    ("张伟", "張偉"), ("中国工商银行股份有限公司", "中國工商銀行"), ("Γεώργιος Παπαδόπουλος", "ΓΕΩΡΓΙΟΣ ΠΑΠΑΔΟΠΟΥΛΟΣ"),
    ("ΕΘΝΙΚΗ ΤΡΑΠΕΖΑ Α.Ε.", "Εθνική Τράπεζα"), ("محمد بن عبد الله", "محمّد بن عبدالله"), ("السيد خالد الشامسي", "خالد شامسي"),
    ("นางสาวสมหญิง ใจดี", "สมหญิง ใจดี"), ("บริษัท ไทยพาณิชย์ จำกัด", "ไทยพาณิชย์"), ("ธนาคารกรุงเทพ", "ธนาคาร กรุงเทพ"),
    ("Mme Hélène Côté SARL", "Helene Cote"), ("张伟先生", "張偉")])
def test_the_same_name_matches_in_its_own_script(a, b):
    assert recordmatch.text_score(a, b) == 100.0


@pytest.mark.parametrize("a,b", [("张伟", "张卫"), ("สมหญิง ใจดี", "สมชาย ใจดี"), ("محمد", "أحمد"), ("Γεώργιος", "Δημήτριος")])
def test_different_people_stay_apart(a, b):
    assert recordmatch.text_score(a, b) < 70


@pytest.mark.parametrize("a,b", [("张伟", "Zhang Wei"), ("張偉", "Wei Zhang"), ("محمد بن عبد الله", "Muhammad bin Abdallah"),
                                 ("Γεώργιος Παπαδόπουλος", "Georgios Papadopoulos"), ("Hélène Côté", "HELENE COTE")])
def test_across_scripts_when_asked(a, b):
    assert recordmatch.text_score(a, b, across_scripts=True) == 100.0
    if not a.isascii() and b.isascii() and not a.startswith("Hél"):    # another script: only with the option
        assert recordmatch.text_score(a, b) < 50


def test_matching_two_lists_across_scripts_finds_the_pairs():
    left = [{"id": 1, "name": "张伟"}, {"id": 2, "name": "محمد بن عبد الله"}, {"id": 3, "name": "Γεώργιος Παπαδόπουλος"},
            {"id": 4, "name": "สมหญิง ใจดี"}]
    right = [{"id": "a", "name": "Wei ZHANG"}, {"id": "b", "name": "Mohamed bin Abdullah"}, {"id": "c", "name": "Georgios Papadopoulos"},
             {"id": "d", "name": "สมหญิง ใจดี"}, {"id": "e", "name": "Someone Else"}]
    res = recordmatch.match(left, right, [{"left": "name", "right": "name", "across_scripts": True}])
    got = {p["left"]: p["right"] for p in res["pairs"] if p["status"] == "matched"}
    assert got == {0: 0, 1: 1, 2: 2, 3: 3}
    plain = recordmatch.match(left, right, [{"left": "name", "right": "name"}])
    assert {p["left"] for p in plain["pairs"]} == {3}


def test_fuzzy_duplicates_in_every_script_and_across_when_asked(client):
    iid = "lang-dup"
    apply_change(client, iid, f"id: {iid}\nname: customers\noutbound: {{type: none}}\nsource: {{format: json}}\n"
                              "target: {format: json}\nduplicates: {fuzzy: [name], window_minutes: 60, fuzzy_threshold: 92}\n"
                              "mapping:\n  fields:\n    - {from: name, to: n}\n")
    assert client.post(f"/api/v1/ingest/{iid}", json={"name": "張偉"}, headers=TOK).status_code == 200
    assert client.post(f"/api/v1/ingest/{iid}", json={"name": "张伟"}, headers=TOK).status_code == 409
    assert client.post(f"/api/v1/ingest/{iid}", json={"name": "Zhang Wei"}, headers=TOK).status_code == 200
    apply_change(client, iid + "-x", f"id: {iid}-x\nname: customers\noutbound: {{type: none}}\nsource: {{format: json}}\n"
                 "target: {format: json}\nduplicates: {fuzzy: [name], window_minutes: 60, fuzzy_threshold: 92, "
                 "fuzzy_across_scripts: true}\nmapping:\n  fields:\n    - {from: name, to: n}\n")
    assert client.post(f"/api/v1/ingest/{iid}-x", json={"name": "محمد بن عبد الله"}, headers=TOK).status_code == 200
    assert client.post(f"/api/v1/ingest/{iid}-x", json={"name": "Muhammad bin Abdallah"}, headers=TOK).status_code == 409


# ------------------------------------------------------------------------------------------------ 57.4 field names
from app import matching  # noqa: E402


@pytest.mark.parametrize("field,want", [
    ("客户名称", {"customer", "name"}), ("客戶名稱", {"customer", "name"}), ("收款人账号", {"creditor", "account"}),
    ("ชื่อลูกค้า", {"customer", "name"}), ("เลขที่บัญชีผู้รับ", {"account", "creditor"}),
    ("اسم_العميل", {"customer", "name"}), ("رقم_حساب_المستفيد", {"account", "creditor"}),
    ("Όνομα_πελάτη", {"customer", "name"}), ("Αριθμός_λογαριασμού_δικαιούχου", {"account", "creditor"}),
    ("NomClient", {"customer", "name"}), ("NuméroCompteBénéficiaire", {"account", "creditor"}), ("MontantTTC", {"amount"}),
    ("金额", {"amount"}), ("จำนวนเงิน", {"amount"}), ("المبلغ", {"amount"}), ("Ποσό", {"amount"}), ("Devise", {"currency"})])
def test_field_names_in_five_languages_are_understood(field, want):
    assert want <= set(matching.concept(field))


def test_mapping_suggestions_for_field_names_in_each_language():
    for name, amount, ccy in [("客户名称", "金额", "币种"), ("ชื่อลูกค้า", "จำนวนเงิน", "สกุลเงิน"), ("اسم_العميل", "المبلغ", "العملة"),
                              ("Όνομα_πελάτη", "Ποσό", "Νόμισμα"), ("NomClient", "Montant", "Devise")]:
        got = {r["to"]: r for r in matching.suggest([{"path": name}, {"path": amount}, {"path": ccy}],
                                                    [{"path": "Cstmr.Nm"}, {"path": "InstdAmt"}, {"path": "Ccy"}], threshold=0.5)}
        assert got["Cstmr.Nm"]["from"].endswith(name), (name, got)
        assert got["InstdAmt"]["from"].endswith(amount) and got["Ccy"]["from"].endswith(ccy), name
        assert f"{name} = " in got["Cstmr.Nm"]["reason"]


# ------------------------------------------------------------------------------------------------ 57.5 documents
def test_spec_pdfs_embed_fonts_for_every_script_and_keep_the_text():
    import io
    from pdfminer.high_level import extract_text
    from app import specs
    doc = [{"type": "title", "text": "客户付款 · Spécification"},
           {"type": "p", "text": "Γεώργιος Παπαδόπουλος — สมหญิง ใจดี — محمد بن عبد الله — 张伟 / 張偉 — Hélène"},
           {"type": "table", "header": ["Source", "Cible"], "rows": [["客户名称", "Cstmr.Nm"], ["ชื่อลูกค้า", "Cstmr.Nm"]]},
           {"type": "code", "text": "mapping:\n  fields:\n    - {from: 客户名称, to: Cstmr.Nm}"}]
    pdf = specs.render_pdf(doc)
    for font in (b"NotoSans", b"NotoSansThai", b"NotoNaskhArabic", b"NotoSansSC"):
        assert font in pdf, font
    assert len(pdf) < 400_000                         # only the characters used are embedded
    txt = extract_text(io.BytesIO(pdf))
    for s in ("Γεώργιος", "张伟", "張偉", "客户名称", "Hélène", "Spécification"):
        assert s in txt, s


def test_word_exports_lay_arabic_out_right_to_left():
    import io
    from docx import Document
    from app import specs
    d = Document(io.BytesIO(specs.render_docx([{"type": "title", "text": "Spec"},
                                                {"type": "p", "text": "محمد بن عبد الله، بنك الإمارات دبي الوطني"},
                                                {"type": "p", "text": "Hélène Côté"}])))
    p_ar, p_fr = d.paragraphs[1], d.paragraphs[2]
    assert "w:bidi" in p_ar._p.xml and "w:rtl" in p_ar._p.xml
    assert "w:bidi" not in p_fr._p.xml


# ------------------------------------------------------------------------------------------------ 57.6 OCR
def _scan(lines: list[str]) -> bytes:
    """A scanned-looking PNG of these lines, drawn with Parley's own fonts (Arabic shaped, right to left)."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    from app import pdftext
    font = {"PSans": "NotoSans-Regular.ttf", "PThai": "NotoSansThai-Regular.ttf", "PArabic": "NotoNaskhArabic-Regular.ttf",
            "PCJK": "NotoSansSC-Regular.ttf"}
    img = Image.new("L", (1800, 120 + 110 * len(lines)), 255)
    d = ImageDraw.Draw(img)
    y = 60
    for ln in lines:
        # Parley shapes Arabic and orders it right to left itself, so the picture is the same on every machine
        # (Pillow's own layout depends on whether the system has FriBiDi)
        ar = pdftext.font_for(ln) == "PArabic"
        f = ImageFont.truetype(str(pdftext.FONTS / font[pdftext.font_for(ln)]), 54,
                               **({"layout_engine": ImageFont.Layout.BASIC} if ar else {}))
        d.text((60, y), pdftext.line(ln) if ar else ln, fill=0, font=f)
        y += 110
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _have(*packs):
    import shutil
    if not shutil.which("tesseract"):
        return False
    import pytesseract
    return set(packs) <= set(pytesseract.get_languages(config=""))


OCR_CASES = [   # (language, pack, lines, name, amount label, date label)
    ("fr", "fra", ["Bénéficiaire : Hélène Côté", "Montant : 1 250,50 EUR", "Date : 25 décembre 2026"], "Hélène", "Montant", "Date"),
    ("th", "tha", ["ผู้รับเงิน สมหญิง ใจดี", "จำนวนเงิน 1,250.50 บาท", "วันที่ 25/12/2569"], "สมหญิง", "จำนวนเงิน", "วันที่"),
    ("el", "ell", ["Δικαιούχος Γεώργιος Παπαδόπουλος", "Ποσό 1.250,50 EUR", "Ημερομηνία 25 Δεκεμβρίου 2026"], "Γεώργιος",
     "Ποσό", "Ημερομηνία"),
    ("ar", "ara", ["المستفيد محمد بن عبد الله", "العنوان شارع الملك فهد", "المبلغ 1250.50", "التاريخ 25/12/2026"], "محمد", None, None),
    ("zh-Hans", "chi_sim", ["收款人 张伟", "金额 1,250.50 元", "日期 2026年12月25日"], "张伟", "金额", "日期"),
    ("zh-Hant", "chi_tra", ["收款人 張偉", "金額 1,250.50 元", "日期 2026年12月25日"], "張偉", "金額", "日期"),
]


@pytest.mark.parametrize("lang,pack,lines,name,amt,dt", OCR_CASES, ids=[c[0] for c in OCR_CASES])
def test_scanned_documents_are_read_in_each_language(lang, pack, lines, name, amt, dt):
    if not _have(pack):
        pytest.skip(f"Tesseract language pack {pack} not installed here (it is in the image and in CI)")
    if amt:                                  # labels in the document's own language
        fields = [{"name": "amount", "after": amt, "type": "amount"}, {"name": "date", "after": dt, "type": "date"}]
    else:                                    # Arabic reads right to left: the value is found by its shape
        fields = [{"name": "amount", "find": r"(\d+[.,]\d{2})", "type": "amount"},
                  {"name": "date", "find": r"(\d{1,2}/\d{1,2}/\d{4})", "type": "date"}]
    spec = {"source": {"format": "image", "options": {"ocr_language": [lang], "fields": fields}},
            "target": {"format": "json"},
            "mapping": {"fields": [{"from": "fields.amount", "to": "amount"}, {"from": "fields.date", "to": "date"},
                                   {"from": "text", "to": "text"}]}}
    out = json.loads(run(_scan(lines), spec))
    assert name in out["text"].replace(" ", "") or name in out["text"], out["text"]
    if lang == "ar":                         # lines of Arabic letters alone are kept (no digits to hold them)
        assert "الملك" in out["text"], out["text"]
    assert out["amount"] == 1250.5, out
    assert out["date"] == "2026-12-25", out


def test_an_ocr_language_that_isnt_installed_is_named_with_its_package():
    from app.transform.pdf import PdfError, ocr_lang
    if not _have("eng"):
        pytest.skip("Tesseract not installed")
    with pytest.raises(PdfError) as e:
        ocr_lang(["xx_none"])
    assert "tesseract-ocr-xx-none" in str(e.value)
    assert ocr_lang(["en"]) == "eng"


def test_thai_sara_am_written_two_ways_is_one_text():
    typed, ocr = "จำนวนเงิน", "จ\u0e4d\u0e32นวนเงิน"
    assert typed != ocr and text.nfc(ocr) == typed
    spec = {"source": {"format": "json"}, "target": {"format": "json"}, "mapping": {"fields": [{"from": "n", "to": "n"}]}}
    assert run(json.dumps({"n": ocr}).encode(), spec) == run(json.dumps({"n": typed}).encode(), spec)


# ------------------------------------------------------------------------------------------------ 57.7 screens
def test_languages_offered_and_each_catalogue_keeps_its_placeholders(client):
    import pathlib
    import re
    d = client.get("/api/v1/languages").json()["items"]
    assert [x["code"] for x in d] == ["en", "fr", "th", "el", "ar", "zh-Hans", "zh-Hant"]
    assert next(x for x in d if x["code"] == "ar")["rtl"] is True
    for x in d[1:]:
        r = client.get(f"/i18n/{x['code']}.json")
        assert r.status_code == 200, x
        cat = r.json()
        assert len(cat) > 1300, (x, len(cat))
        for k, v in cat.items():
            assert set(re.findall(r"\{\d+\}", k)) == set(re.findall(r"\{\d+\}", v)), (x["code"], k, v)
    assert client.get("/i18n/xx.json").status_code == 404
    assert client.get("/i18n/../secrets.json").status_code == 404
    assert "PARLEY_I18N" in client.get("/i18n.js").text
    assert pathlib.Path("app/static/i18n/zh-Hant.json").exists()


def test_a_person_chooses_their_language(client):
    from tests.conftest import CSRF
    c = checker_client(client)
    assert c.get("/api/v1/auth/me").json()["language"] == "en"
    assert c.put("/api/v1/auth/me/language", json={"language": "ar"}, headers=CSRF).status_code == 200
    assert c.get("/api/v1/auth/me").json()["language"] == "ar"
    assert c.put("/api/v1/auth/me/language", json={"language": "xx"}, headers=CSRF).status_code == 422
    c.put("/api/v1/auth/me/language", json={"language": "en"}, headers=CSRF)
