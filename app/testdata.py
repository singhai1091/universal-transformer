"""Test data generator (roadmap item 43).

Builds messages from a format definition (a format-directory entry, an integration's source format, or a
schema the user uploads):

  valid     every field obeys the definition: mandatory fields present, lengths, types, code lists, patterns
  invalid   a valid message with exactly one rule broken, each labelled with what was broken (missing
            mandatory field, too long, too short, value not in the code list, wrong type, pattern not matched)

Values are fictional and generated on this server: nothing is fetched and no real customer data is used.
The same seed gives the same messages. "Try on an integration" runs them through the integration without
storing or delivering anything and reports valid messages it failed and invalid ones it accepted.
"""
from __future__ import annotations

import csv
import io
import json
import random
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Any

try:
    import re._parser as sre_parse          # Python 3.11+
    from re import _constants as sre_c
except ImportError:  # pragma: no cover
    import sre_constants as sre_c
    import sre_parse

MAX_COUNT = 1000
MAX_TRY = 200
OPTIONAL_SHARE = 0.6
REPEAT_MAX = 2
FIRST = ["Alex", "Mei", "Ravi", "Sara", "Tomas", "Nia", "Omar", "Lena", "Kenji", "Ines"]
LAST = ["Tan", "Rao", "Okafor", "Lindqvist", "Moreau", "Santos", "Kim", "Novak", "Hassan", "Byrne"]
COMPANIES = ["Northwind Trading", "Bluefin Logistics", "Harbour Foods", "Cedar Health", "Example Metals"]
CITIES = ["Springfield", "Riverton", "Lakeside", "Hillcrest", "Fairview"]


class GenError(ValueError):
    pass


# ------------------------------------------------------------------ definitions
def from_entry(entry_id: int) -> dict:
    from .db import FormatEntry, SessionLocal
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        if not e:
            raise GenError("Format directory entry not found")
        return {"name": f"{e.family} {e.version}", "format": e.format or "json", "fields": e.fields or [],
                "root": e.root_element, "options": e.options or {}}


def from_integration(integration_id: str) -> dict:
    """The integration's source format: its pinned format-directory entry (directory.source)."""
    from sqlalchemy import select

    from .db import FormatEntry, SessionLocal
    from .registry import registry
    integ = registry.get(integration_id)
    if not integ:
        raise GenError("Integration not found")
    ref = (integ.directory or {}).get("source")
    if not ref:
        raise GenError(f"{integration_id} doesn't name its source format in the format directory "
                       "(directory: {source: …}); choose a directory entry or upload a schema instead")
    fam, _, ver = str(ref).partition("@")
    with SessionLocal() as db:
        q = select(FormatEntry.id).where(FormatEntry.family == fam, FormatEntry.status == "active")
        if ver:
            q = q.where(FormatEntry.version == ver)
        eid = db.scalar(q.order_by(FormatEntry.id.desc()))
    if not eid:
        raise GenError(f"No active format directory entry for {ref}")
    return from_entry(eid)


def from_schema(name: str, text: str, root: str | None = None) -> dict:
    from .schema_import import SchemaError, read_definition
    try:
        d = read_definition(name, text, root)
    except SchemaError as e:
        raise GenError(str(e)) from e
    return {"name": name, "format": d.get("format") or "json", "fields": d.get("fields") or [],
            "root": d.get("root"), "options": {"namespace": d["namespace"]} if d.get("namespace") else {}}


# ------------------------------------------------------------------ field tree
def _segs(path: str) -> list[tuple[str, bool]]:
    path = re.sub(r"^\$\.?", "", str(path).strip())
    out = []
    for s in path.split("."):
        if not s:
            continue
        rep = s.endswith("[*]")
        out.append((s[:-3] if rep else s, rep))
    return out


def leaves(fields: list[dict]) -> list[dict]:
    paths = [str(f.get("path") or "") for f in fields]
    out = []
    for f, p in zip(fields, paths):
        if not p or f.get("type") == "empty":
            continue
        if any(q != p and (q.startswith(p + ".") or q.startswith(p + "[")) for q in paths):
            continue                                        # a group, not a value
        out.append(f)
    if not out:
        raise GenError("The definition has no fields to fill")
    return out


def _trie(fields: list[dict]) -> dict:
    root: dict = {"children": {}, "required": True}
    for f in fields:
        node = root
        segs = _segs(f["path"])
        for i, (name, rep) in enumerate(segs):
            node = node["children"].setdefault(name, {"children": {}, "rep": rep, "required": False})
            node["rep"] = node["rep"] or rep
            if f.get("mandatory"):
                node["required"] = True
            if i == len(segs) - 1:
                node["field"] = f
    return root


# ------------------------------------------------------------------ values
def from_pattern(pattern: str, rng: random.Random) -> str:
    """A string that matches a (simple) regular expression."""
    def gen(parsed) -> str:
        out = []
        for op, av in parsed:
            if op == sre_c.LITERAL:
                out.append(chr(av))
            elif op == sre_c.NOT_LITERAL:
                out.append("A" if chr(av) != "A" else "B")
            elif op == sre_c.ANY:
                out.append(rng.choice("ABCDEFGHJK"))
            elif op == sre_c.IN:
                out.append(_pick_in(av))
            elif op in (sre_c.MAX_REPEAT, sre_c.MIN_REPEAT):
                lo, hi, sub = av
                hi = lo + 3 if hi == sre_c.MAXREPEAT else hi
                out.append("".join(gen(sub) for _ in range(rng.randint(lo, max(lo, min(hi, lo + 3))))))
            elif op == sre_c.SUBPATTERN:
                out.append(gen(av[-1]))
            elif op == sre_c.BRANCH:
                out.append(gen(rng.choice(av[1])))
            elif op == sre_c.CATEGORY:
                out.append(_cat(av))
            # AT (anchors) and the rest produce nothing
        return "".join(out)

    def _cat(c) -> str:
        if c == sre_c.CATEGORY_DIGIT:
            return str(rng.randint(0, 9))
        if c == sre_c.CATEGORY_SPACE:
            return " "
        return rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ")

    def _pick_in(items) -> str:
        if items and items[0][0] == sre_c.NEGATE:
            banned = {chr(v) for o, v in items[1:] if o == sre_c.LITERAL}
            return next(c for c in "ABCDEFGHJK0123456789" if c not in banned)
        op, v = rng.choice(items)
        if op == sre_c.LITERAL:
            return chr(v)
        if op == sre_c.RANGE:
            return chr(rng.randint(v[0], v[1]))
        if op == sre_c.CATEGORY:
            return _cat(v)
        return "A"

    try:
        value = gen(sre_parse.parse(pattern))
    except Exception as e:  # noqa: BLE001
        raise GenError(f"Can't generate from the pattern {pattern!r}: {e}") from e
    return value


def _leaf_name(f: dict) -> str:
    return _segs(f["path"])[-1][0].lstrip("@").lower()


def _is_datetime(f: dict) -> bool:
    n = _leaf_name(f)
    return "datetime" in n or n.endswith("dttm") or "timestamp" in n or n.endswith("tm") or "time" in n


def valid_value(f: dict, n: int, rng: random.Random) -> Any:
    t, name = f.get("type") or "text", _leaf_name(f)
    codes = f.get("codes")
    if codes:
        return str(rng.choice(list(codes)))
    if f.get("pattern"):
        for _ in range(20):
            v = from_pattern(str(f["pattern"]), rng)
            if _length_ok(f, v) and re.fullmatch(str(f["pattern"]), v):
                return v
        raise GenError(f"Can't make a value for {f['path']} that matches its pattern and length")
    if t == "number":
        frac = f.get("fractionDigits")
        digits = f.get("totalDigits")
        top = 10 ** min((digits or 7) - (frac if frac is not None else 2), 6) - 1
        if frac == 0 or any(x in name for x in ("count", "qty", "quantity", "nb", "number", "seq")):
            return rng.randint(1, max(1, min(top, 999)))
        return round(rng.uniform(1, max(2, top)), 2 if frac is None else min(frac, 2))
    if t == "boolean":
        return rng.random() < 0.5
    if t == "date":
        d = date(2026, 1, 1) + timedelta(days=rng.randint(0, 364))
        if _is_datetime(f):
            return datetime(d.year, d.month, d.day, rng.randint(0, 23), rng.randint(0, 59), tzinfo=timezone.utc
                            ).strftime("%Y-%m-%dT%H:%M:%S")
        return d.isoformat()
    return _fit(f, _text(name, n, rng))


def _text(name: str, n: int, rng: random.Random) -> str:
    if "ccy" in name or "currency" in name:
        return rng.choice(["SGD", "USD", "EUR", "GBP"])
    if "ctry" in name or "country" in name:
        return rng.choice(["SG", "GB", "DE", "IN"])
    if "iban" in name:
        return f"XX00TEST{rng.randint(10 ** 9, 10 ** 10 - 1)}"
    if "bic" in name or "swift" in name:
        return "TESTXX" + rng.choice(["SG", "GB"]) + "XXX"
    if "email" in name or "mail" in name:
        return f"user{n}@example.test"
    if "phone" in name or "tel" in name:
        return f"+00 555 {rng.randint(1000, 9999)}"
    if "city" in name or "twn" in name or "town" in name:
        return rng.choice(CITIES)
    if name in ("nm", "name") or name.endswith("name") or name.endswith("nm"):
        if any(x in name for x in ("cmpny", "company", "org", "cdtr", "dbtr", "party")):
            return rng.choice(COMPANIES)
        return f"{rng.choice(FIRST)} {rng.choice(LAST)}"
    if name.endswith("id") or "ref" in name or name.endswith("no") or "number" in name:
        return f"TEST-{n:06d}"
    if any(x in name for x in ("adr", "addr", "street", "strt")):
        return f"{rng.randint(1, 200)} Example Road"
    return f"Sample {name} {n}"


def _length_ok(f: dict, v: str) -> bool:
    return (not f.get("max_length") or len(v) <= int(f["max_length"])) and \
        (not f.get("min_length") or len(v) >= int(f["min_length"]))


def _fit(f: dict, v: str) -> str:
    if f.get("max_length"):
        v = v[: int(f["max_length"])]
    if f.get("min_length") and len(v) < int(f["min_length"]):
        v = v + "X" * (int(f["min_length"]) - len(v))
    return v


# ------------------------------------------------------------------ building messages
def _build(node: dict, n: int, rng: random.Random) -> Any:
    if "field" in node and not node["children"]:
        return valid_value(node["field"], n, rng)
    out: dict = {}
    for name, child in node["children"].items():
        if not child["required"] and rng.random() > OPTIONAL_SHARE:
            continue
        if child["rep"]:
            out[name] = [_build(child, n, rng) for _ in range(rng.randint(1, REPEAT_MAX))]
        else:
            out[name] = _build(child, n, rng)
    return out


def _get_parent(tree: Any, segs: list, create: bool):
    node = tree
    for name, rep in segs[:-1]:
        if not isinstance(node, dict):
            return None
        if name not in node:
            if not create:
                return None
            node[name] = [{}] if rep else {}
        node = node[name]
        if isinstance(node, list):
            if not node:
                node.append({})
            node = node[0]
    return node if isinstance(node, dict) else None


def defects_for(f: dict) -> list[tuple[str, str]]:
    """The rules this field can break: (rule, description)."""
    out = []
    if f.get("mandatory"):
        out.append(("missing", f"mandatory field {f['path']} left out"))
    if f.get("max_length"):
        out.append(("too_long", f"{f['path']} longer than {f['max_length']} characters"))
    if f.get("min_length") and int(f["min_length"]) > 1:
        out.append(("too_short", f"{f['path']} shorter than {f['min_length']} characters"))
    if f.get("codes"):
        out.append(("not_in_codes", f"{f['path']} not one of its allowed codes"))
    if f.get("pattern"):
        out.append(("pattern", f"{f['path']} doesn't match its pattern"))
    if f.get("type") in ("number", "date", "boolean"):
        out.append(("wrong_type", f"{f['path']} is not a valid {f['type']}"))
    return out


def _bad_value(f: dict, rule: str) -> Any:
    if rule == "too_long":
        return "X" * (int(f["max_length"]) + 5)
    if rule == "too_short":
        return "X"
    if rule == "not_in_codes":
        return next(c for c in ("ZZZ", "ZZZZ", "XXXX9") if c not in {str(x) for x in f["codes"]})
    if rule == "pattern":
        for v in ("!!", "?#@", "zz zz"):
            if not re.fullmatch(str(f["pattern"]), v):
                return v
    return {"number": "12A.B", "date": "2026-13-45", "boolean": "maybe"}.get(f.get("type"), "!!")


def break_one(tree: Any, f: dict, rule: str) -> Any:
    segs = _segs(f["path"])
    parent = _get_parent(tree, segs, create=rule != "missing")
    if parent is None:
        return tree
    if rule == "missing":
        parent.pop(segs[-1][0], None)
    else:
        bad = _bad_value(f, rule)
        parent[segs[-1][0]] = [bad] if segs[-1][1] else bad
    return tree


# ------------------------------------------------------------------ checking (what "valid" means here)
def _values(tree: Any, segs: list) -> tuple[list, bool]:
    """Values at a path, and whether any parent that exists lacks the field."""
    nodes = [tree]
    for name, _rep in segs[:-1]:
        nxt = []
        for x in nodes:
            v = x.get(name) if isinstance(x, dict) else None
            nxt += v if isinstance(v, list) else ([v] if v is not None else [])
        nodes = nxt
    vals, missing = [], False
    for x in nodes:
        if isinstance(x, dict) and segs[-1][0] in x:
            v = x[segs[-1][0]]
            vals += v if isinstance(v, list) else [v]
        else:
            missing = True
    return vals, missing


def check(tree: Any, fields: list[dict]) -> list[str]:
    errs = []
    for f in leaves(fields):
        vals, missing = _values(tree, _segs(f["path"]))
        if f.get("mandatory") and missing:
            errs.append(f"missing: {f['path']}")
        for v in vals:
            if isinstance(v, dict) and "#text" in v:
                v = v["#text"]
            s = "" if v is None else (str(v).lower() if isinstance(v, bool) else str(v))
            if f.get("max_length") and len(s) > int(f["max_length"]):
                errs.append(f"too_long: {f['path']}")
            if f.get("min_length") and len(s) < int(f["min_length"]):
                errs.append(f"too_short: {f['path']}")
            if f.get("codes") and s not in {str(c) for c in f["codes"]}:
                errs.append(f"not_in_codes: {f['path']}")
            if f.get("pattern") and not re.fullmatch(str(f["pattern"]), s):
                errs.append(f"pattern: {f['path']}")
            t = f.get("type")
            if t == "number" and not re.fullmatch(r"-?\d+(\.\d+)?", s):
                errs.append(f"wrong_type: {f['path']}")
            if t == "date" and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(T[\d:.]+(Z|[+-][\d:]+)?)?", s):
                errs.append(f"wrong_type: {f['path']}")
            if t == "boolean" and s not in ("true", "false", "1", "0"):
                errs.append(f"wrong_type: {f['path']}")
    return errs


# ------------------------------------------------------------------ output
def _serialize(tree: Any, defn: dict) -> str:
    from .transform import formats
    fmt = defn["format"] if defn["format"] in ("json", "xml", "csv", "yaml") else "json"
    opts = dict(defn.get("options") or {})
    if fmt == "xml":
        if defn.get("root") and not (isinstance(tree, dict) and list(tree) == [defn["root"]]):
            tree = {defn["root"]: tree}
        return formats.serialize(tree, "xml", {k: v for k, v in opts.items() if k in ("namespace", "namespaces")})
    if fmt == "csv":
        rows = next((v for v in (tree.values() if isinstance(tree, dict) else []) if isinstance(v, list)), None)
        return formats.serialize(rows if rows is not None else [tree], "csv", {})
    return formats.serialize(tree, fmt, {})


def generate(defn: dict, valid: int = 10, invalid: int = 10, seed: int | None = None) -> dict:
    valid, invalid = max(0, min(int(valid), MAX_COUNT)), max(0, min(int(invalid), MAX_COUNT))
    if not valid and not invalid:
        raise GenError("Ask for at least one message")
    fields = leaves(defn["fields"])
    seed = random.randrange(1, 10 ** 6) if seed is None else int(seed)
    rng = random.Random(seed)
    trie = _trie(fields)
    ext = defn["format"] if defn["format"] in ("json", "xml", "csv", "yaml") else "json"
    messages = []
    for i in range(1, valid + 1):
        tree = _build(trie, i, rng)
        messages.append({"n": i, "valid": True, "defect": None, "tree": tree})
    candidates = [(f, rule, text) for f in fields for rule, text in defects_for(f)]
    if invalid and not candidates:
        raise GenError("The definition has no rules to break (no mandatory fields, lengths, codes, patterns or types)")
    for j in range(invalid):
        f, rule, text = candidates[j % len(candidates)]
        n = valid + j + 1
        tree = break_one(_build(trie, n, rng), f, rule)
        messages.append({"n": n, "valid": False, "defect": {"rule": rule, "path": f["path"], "text": text},
                         "tree": tree})
    for m in messages:
        m["payload"] = _serialize(m.pop("tree"), defn)
    rules: dict[str, int] = {}
    for m in messages:
        if m["defect"]:
            rules[m["defect"]["rule"]] = rules.get(m["defect"]["rule"], 0) + 1
    return {"definition": defn["name"], "format": ext, "seed": seed, "fields": len(fields),
            "valid": valid, "invalid": invalid, "defects": rules, "rules_covered": len(candidates),
            "messages": messages}


def zip_bytes(result: dict) -> bytes:
    buf = io.BytesIO()
    man = io.StringIO()
    w = csv.writer(man)
    w.writerow(["file", "valid", "rule broken", "field", "description"])
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for m in result["messages"]:
            if m["valid"]:
                name = f"valid/{m['n']:04d}.{result['format']}"
            else:
                d = m["defect"]
                name = f"invalid/{m['n']:04d}-{d['rule']}.{result['format']}"
            z.writestr(name, m["payload"])
            w.writerow([name, "yes" if m["valid"] else "no", (m["defect"] or {}).get("rule", ""),
                        (m["defect"] or {}).get("path", ""), (m["defect"] or {}).get("text", "")])
        z.writestr("manifest.csv", man.getvalue())
        z.writestr("README.txt", f"Test data generated by Parley from {result['definition']} (seed {result['seed']}).\n"
                   f"{result['valid']} valid and {result['invalid']} invalid messages; each invalid one breaks one rule,\n"
                   "listed in manifest.csv. All values are fictional.\n")
    return buf.getvalue()


def try_on(integration_id: str, result: dict) -> dict:
    """Run generated messages through an integration without storing or delivering them."""
    from .main import dry_run
    from .registry import registry
    integ = registry.get(integration_id)
    if not integ:
        raise GenError("Integration not found")
    msgs = result["messages"][:MAX_TRY]
    out = {"integration": integration_id, "tried": len(msgs), "valid_ok": 0, "valid_failed": [],
           "invalid_rejected": 0, "invalid_accepted": [], "validation": integ.validation.mode}
    for m in msgs:
        r = dry_run(integ, m["payload"])
        if m["valid"]:
            if r["ok"]:
                out["valid_ok"] += 1
            else:
                out["valid_failed"].append({"n": m["n"], "stage": r.get("stage"), "error": str(r.get("error"))[:300]})
        elif r["ok"]:
            out["invalid_accepted"].append({"n": m["n"], **m["defect"]})
        else:
            out["invalid_rejected"] += 1
    return out
