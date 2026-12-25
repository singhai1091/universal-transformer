"""Offline field matching ("smarter mapping").

Works without any external service, so it can run inside a bank's network:
1. Every path segment is split into words (camelCase, snake_case, digits) and
   abbreviations are expanded with a built-in glossary of ISO 20022 and common
   banking short forms (Dbtr -> debtor, Nm -> name, Ccy -> currency, bene -> creditor).
2. Each field becomes a weighted set of concepts: its own name counts fully,
   the parent element counts half (so Dbtr.Nm = "debtor name").
3. Fields are compared with a weighted overlap, penalised for role conflicts
   (debtor vs creditor, credit vs debit), different repeat levels, or
   incompatible data types.
4. Pairs from approved integrations are remembered and suggested first
   ("learned"), so suggestions improve with every integration.
Every suggestion carries a plain-language reason.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select

from .db import MappingMemory, SessionLocal

# ISO 20022 abbreviations and common banking short forms -> words
GLOSSARY = {
    "acct": "account", "acc": "account", "accno": "account", "accountno": "account", "accountnumber": "account",
    "iban": "account", "adr": "address", "addr": "address", "adrline": "address line", "agt": "agent",
    "amt": "amount", "amnt": "amount", "avlbl": "available", "bal": "balance", "bic": "bic", "bicfi": "bic",
    "swift": "bic", "bk": "bank", "brnch": "branch", "bldg": "building", "cd": "code", "cdt": "credit",
    "cdtr": "creditor", "bene": "creditor", "benef": "creditor", "beneficiary": "creditor", "payee": "creditor",
    "dbt": "debit", "dbtr": "debtor", "payer": "debtor", "remitter": "debtor", "ordering": "debtor",
    "orderingcustomer": "debtor", "chrg": "charge", "chrgs": "charges", "chrgbr": "charge bearer",
    "clr": "clearing", "ccy": "currency", "cur": "currency", "curr": "currency", "crncy": "currency",
    "cre": "creation", "ctry": "country", "cntry": "country", "ctct": "contact", "ctrlsum": "control sum",
    "dt": "date", "dttm": "datetime", "dtls": "details", "doc": "document", "desc": "description",
    "dscr": "description", "dob": "birth date", "dtofbirth": "birth date", "endtoendid": "reference",
    "e2e": "reference", "e2eid": "reference", "ref": "reference", "refs": "reference", "fin": "financial",
    "grp": "group", "hdr": "header", "id": "id", "identification": "id", "no": "id", "num": "id",
    "nbr": "id", "instd": "instructed", "instg": "instructing", "instr": "instruction", "instrid": "instruction id",
    "instn": "institution", "inf": "information", "info": "information", "intr": "interbank", "intrbk": "interbank",
    "lcl": "local", "msg": "message", "msgid": "message id", "mndt": "mandate", "nb": "number",
    "nbofTxs": "transaction count", "nboftxs": "transaction count", "nm": "name", "fullname": "name",
    "ntry": "entry", "orgnl": "original", "org": "organisation", "othr": "other", "ownr": "owner",
    "pmt": "payment", "pmtinf": "payment", "pmtid": "payment id", "pmtmtd": "payment method", "pst": "post",
    "pstcd": "postcode", "zip": "postcode", "postalcode": "postcode", "prtry": "proprietary", "prvt": "private",
    "purp": "purpose", "qty": "quantity", "rcvr": "receiver", "sndr": "sender", "rgltry": "regulatory",
    "rmt": "remittance", "rmtinf": "remittance", "rmtinfo": "remittance", "narrative": "remittance",
    "narration": "remittance", "rsn": "reason", "sts": "status", "stat": "status", "stmt": "statement",
    "strd": "structured", "ustrd": "remittance", "strtnm": "street", "street": "street", "svc": "service",
    "svcr": "servicer", "sttlm": "settlement", "tp": "type", "tx": "transaction", "txs": "transactions",
    "txn": "transaction", "trx": "transaction", "txid": "transaction id", "twnnm": "town", "city": "town",
    "val": "value", "valdt": "value date", "reqdexctndt": "requested execution date",
    "reqdcolltndt": "requested collection date", "exctn": "execution", "reqd": "requested",
    "ultmt": "ultimate", "cust": "customer", "cif": "customer id", "custid": "customer id", "mob": "mobile",
    "tel": "phone", "phne": "phone", "emailadr": "email", "nbr": "id", "cdtdbtind": "credit debit indicator",
    "bookgdt": "booking date", "bookg": "booking", "creditor": "creditor", "debtor": "debtor",
    "credttm": "creation datetime", "tm": "time", "created": "creation", "createdat": "creation datetime",
    "exec": "execution", "execdt": "execution date", "e2eref": "reference", "endtoendref": "reference",
    "endtoendreference": "reference", "batchref": "message id", "batchid": "message id",
    "batchreference": "message id", "fileref": "message id", "fileid": "message id",
    "cstmr": "customer", "trf": "transfer", "initn": "initiation", "cdttrftxinf": "credit transfer transaction",
    "drctdbttxinf": "direct debit transaction", "txinf": "transaction", "txinfandsts": "transaction status",
    "orgnlgrpinfandsts": "original group status", "acctsvcrref": "servicer reference",
}
# words that carry little meaning on their own
STOP = {"of", "on", "at", "the", "and", "information", "details", "data", "record", "row", "rows", "item", "items", "text",
        "list", "document", "body", "root", "group", "header"}
# generic element names (Id, Othr, Cd...): the meaning comes from the nearest specific ancestor
GENERIC = {"id", "other", "code", "proprietary", "value", "identification", "number", "type", "scheme", "name_"}
# qualifiers: half weight
SOFT = {"instructed", "interbank", "original", "requested", "ultimate", "local", "total", "other", "proprietary"}
# words that must not be confused with each other
CONFLICTS = [{"debtor", "creditor"}, {"credit", "debit"}, {"instructing", "instructed"}, {"sender", "receiver"},
             {"start", "end"}, {"from", "to"}, {"first", "last"}, {"birth", "creation"}]
SYNONYM = {"transactions": "transaction", "payments": "payment", "charges": "charge", "amounts": "amount",
           "lines": "line", "addresses": "address", "accounts": "account"}


def _split(seg: str) -> list[str]:
    seg = seg.lstrip("@").replace("[*]", "")
    if seg in ("#text", ""):
        return []
    if not seg.isascii():                # 客户名称, ชื่อลูกค้า, اسم_العميل, Όνομα_πελάτη, Numéro (roadmap item 57.4)
        from .fieldwords import words as native
        got = native(seg)
        if got:
            return got
    low = re.sub(r"[^a-z0-9]", "", seg.lower())
    if low in GLOSSARY:
        return GLOSSARY[low].split()
    from .fieldwords import french
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+", seg.replace("_", " ").replace("-", " "))
    words: list[str] = []
    for p in parts or [seg]:
        w = p.lower()
        words += (GLOSSARY.get(w) or french(w) or w).split()   # NomClient, MontantTTC: French words too
    return words


def _foreign(leaf: str) -> bool:
    from .fieldwords import french
    return any(french(p.lower()) for p in re.findall(r"[A-Z]?[a-z]+", leaf))


def _canon(w: str) -> str:
    return SYNONYM.get(w, w)


def concept(path: str) -> dict[str, float]:
    """Weighted words describing a field: its own name 1.0, the parent 0.5, qualifiers halved,
    generic names (Id, Othr, Cd) low; for generic leaves the nearest specific ancestor counts fully
    (DbtrAcct.Id.Othr.Id = debtor account id)."""
    segs = [s for s in path.split(".") if s and s != "#text"]
    if not segs:
        return {}
    out: dict[str, float] = {}

    def add(seg: str, weight: float) -> list[str]:
        words = [w for w in (_canon(x) for x in _split(seg)) if w and w not in STOP]
        for w in words:
            wt = weight * (0.5 if w in SOFT else 1.0) * (0.3 if w in GENERIC else 1.0)
            out[w] = max(out.get(w, 0), wt)
        return words

    i, climbed = len(segs) - 1, False
    while i >= 0:                     # own name, climbing past generic names (Id, Othr...)
        words = add(segs[i], 1.0)
        i -= 1
        if words and not all(w in GENERIC for w in words):
            break
        climbed = True
    if i >= 0 and not climbed:        # plus exactly one parent at half weight
        add(segs[i], 0.5)
    return out


def context(path: str) -> set[str]:
    segs = [s for s in path.split(".") if s and s != "#text"][:-2][-3:]
    return {_canon(w) for s in segs for w in _split(s)} - STOP


def key(path: str) -> str:
    return " ".join(sorted(concept(path)))


def _overlap(a: dict, b: dict) -> float:
    shared = sum(min(a[w], b[w]) for w in a.keys() & b.keys())
    total = sum(a.values()) + sum(b.values())
    return 2 * shared / total if total else 0.0


def _compatible(t1: str | None, t2: str | None) -> bool:
    if not t1 or not t2 or "empty" in (t1, t2) or "text" in (t1, t2):
        return True
    return t1 == t2


def score(src: dict, tgt: dict) -> tuple[float, str]:
    a, b = concept(src["path"]), concept(tgt["path"])
    if not a or not b:
        return 0.0, ""
    s = _overlap(a, b)
    for group in CONFLICTS:
        if (a.keys() & group) and (b.keys() & group) and not (a.keys() & b.keys() & group):
            return round(s * 0.2, 3), "role conflict"
    ca, cb = context(src["path"]), context(tgt["path"])
    if ca and cb:
        s = min(1.0, s + 0.08 * len(ca & cb) / max(len(ca | cb), 1))
    if not _compatible(src.get("type"), tgt.get("type")):
        s *= 0.7
    elif src.get("type") == tgt.get("type") == "date" and s > 0:
        s = min(1.0, s + 0.1)
    shared = [w for w in b if w in a]
    if s >= 0.999:
        reason = "same name" if src["path"].split(".")[-1].lower() == tgt["path"].split(".")[-1].lower() \
            else f"same meaning: {' '.join(shared)}"
    else:
        reason = f"matched by meaning: {' '.join(shared)}"
    readable = " ".join(w for w in b)
    if any(seg.lower() in GLOSSARY for seg in re.split(r"[.@\[\]*]", tgt["path"]) if seg):
        reason += f" ({tgt['path'].split('.')[-1].lstrip('@')} = {readable})"
    leaf = src["path"].split(".")[-1].lstrip("@")
    if not leaf.isascii() or (leaf.lower() != " ".join(a).replace(" ", "") and not any(
            seg.lower() in GLOSSARY for seg in re.split(r"[.@\[\]*]", src["path"]) if seg)
            and _foreign(leaf)):
        reason += f" ({leaf} = {' '.join(a)})"
    return round(s, 3), reason


# ------------------------------------------------------------------ learning
def learned_pairs() -> dict[tuple[str, str], str]:
    with SessionLocal() as db:
        return {(m.src_key, m.tgt_key): m.integration_id for m in db.scalars(select(MappingMemory)).all()}


def learn(config_text: str | None, integration_id: str) -> int:
    """Remember the field pairs of an approved integration."""
    import yaml
    try:
        cfg = yaml.safe_load(config_text or "") or {}
    except yaml.YAMLError:
        return 0
    rules = ((cfg.get("mapping") or {}).get("fields") or [])
    n = 0
    with SessionLocal() as db:
        for r in rules:
            if not isinstance(r, dict) or not isinstance(r.get("from"), str) or not r.get("to"):
                continue
            sk, tk = key(r["from"]), key(r["to"])
            if not sk or not tk:
                continue
            m = db.scalar(select(MappingMemory).where(MappingMemory.src_key == sk, MappingMemory.tgt_key == tk))
            if m:
                m.uses += 1
                m.integration_id, m.updated_at = integration_id, datetime.now(timezone.utc)
            else:
                db.add(MappingMemory(src_key=sk, tgt_key=tk, src_path=r["from"], tgt_path=r["to"],
                                     integration_id=integration_id, uses=1))
            n += 1
        db.commit()
    return n


def suggest(source: list[dict], target: list[dict], threshold: float = 0.6) -> list[dict]:
    """For every target field, the best source field with the same number of repeating levels."""
    memory = learned_pairs()
    rows, used = [], set()
    for t in target:
        stars = t["path"].count("[*]")
        tkey = key(t["path"])
        best, best_score, best_reason = None, 0.0, ""
        for s in source:
            if s["path"].count("[*]") != stars:
                continue
            learned = memory.get((key(s["path"]), tkey))
            if learned:
                sc, reason = 0.97, f"learned from approved integration '{learned}'"
            else:
                sc, reason = score(s, t)
            if s["path"] in used:
                sc -= 0.05
            if sc > best_score:
                best, best_score, best_reason = s, sc, reason
        match = best if best_score >= threshold else None
        if match:
            used.add(match["path"])
        rows.append({"to": t["path"], "from": match["path"] if match else None,
                     "target_mandatory": t.get("mandatory"), "target_max_length": t.get("max_length"),
                     "target_codes": t.get("codes"),
                     "score": round(best_score, 3) if match else 0.0, "reason": best_reason if match else None,
                     "target_sample": t.get("sample"), "source_sample": match.get("sample") if match else None})
    return rows
