"""Validation and safety (roadmap item 7).

* Schema validation of the input and the output: XSD for XML, JSON Schema for JSON (and for the
  parsed tree of CSV/TXT input). Schemas live inline in the integration config, so the approved
  and signed-off config covers them. Nothing is fetched from the network: XSD imports are not
  resolved over the network and JSON Schema only follows local "#/..." references.
* Business rules on any field path (amount > 0, currency in a list, IBAN/BIC/IFSC checks, dates...).
* Duplicate detection on key fields within a time window.
"""
from __future__ import annotations

import functools
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from lxml import etree

from .schemas import BusinessRule, Duplicates, Integration, SchemaRef
from .transform import formats
from .transform.mapping import MappingError, resolve, tokenize

MAX_ERRORS = 20

# ISO 4217 active currency codes (a public code list, kept here so checks work offline).
ISO_CURRENCIES = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD
CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL
GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD
KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO
NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD
SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS VED VES VND VUV
WST XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XTS XUA XXX YER ZAR ZMW ZWG
""".split())

_BIC = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
_IBAN = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")


class ValidationFailed(Exception):
    def __init__(self, stage: str, errors: list[str], http_status: int = 422):
        self.stage, self.errors, self.http_status = stage, errors[:MAX_ERRORS], http_status
        more = f" (+{len(errors) - MAX_ERRORS} more)" if len(errors) > MAX_ERRORS else ""
        super().__init__("; ".join(self.errors) + more)


# ------------------------------------------------------------------ schemas
@functools.lru_cache(maxsize=64)
def _xsd(content: str) -> etree.XMLSchema:
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    try:
        return etree.XMLSchema(etree.fromstring(content.encode(), parser))
    except (etree.XMLSyntaxError, etree.XMLSchemaParseError) as e:
        raise ValueError(f"The XSD in this integration is not valid: {e}") from e


@functools.lru_cache(maxsize=64)
def _jsonschema(content: str):
    import jsonschema
    try:
        schema = json.loads(content)
    except json.JSONDecodeError as e:
        raise ValueError(f"The JSON Schema in this integration is not valid JSON: {e}") from e

    def no_remote(uri):  # never fetch anything over the network
        raise ValueError(f"Remote schema references are not allowed: {uri}")
    cls = jsonschema.validators.validator_for(schema)
    try:
        cls.check_schema(schema)
    except jsonschema.SchemaError as e:
        raise ValueError(f"The JSON Schema in this integration is not valid: {e.message}") from e
    try:
        from referencing import Registry
        return cls(schema, registry=Registry(retrieve=no_remote), format_checker=cls.FORMAT_CHECKER)
    except ImportError:  # pragma: no cover - older jsonschema
        return cls(schema, format_checker=cls.FORMAT_CHECKER)


def check_schema_definition(ref: SchemaRef) -> None:
    """Raise ValueError if the schema itself cannot be compiled (used when saving a config)."""
    (_xsd if ref.type == "xsd" else _jsonschema)(ref.content)


def schema_errors(ref: SchemaRef, text: str | bytes, fmt: str, options: dict | None = None,
                  tree: Any = None) -> list[str]:
    if ref.type == "xsd":
        if fmt != "xml":
            return [f"An XSD can only validate XML, but this side is {fmt.upper()}"]
        schema = _xsd(ref.content)
        data = text.encode() if isinstance(text, str) else text
        try:
            doc = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
        except etree.XMLSyntaxError as e:
            return [f"Not well-formed XML: {e}"]
        if schema.validate(doc):
            return []
        return [f"line {e.line}: {e.message}" for e in schema.error_log][:MAX_ERRORS + 1]
    validator = _jsonschema(ref.content)
    if fmt == "json":
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, TypeError) as e:
            return [f"Not valid JSON: {e}"]
    else:
        data = tree if tree is not None else formats.parse(text, fmt, options or {})
    try:
        errs = sorted(validator.iter_errors(data), key=lambda e: [str(x) for x in e.absolute_path])
    except Exception as e:  # noqa: BLE001 - e.g. a reference that can't be resolved offline
        return [f"The schema could not be applied: {e}"]
    out = []
    for e in errs[:MAX_ERRORS + 1]:
        where = ".".join(str(p) if not isinstance(p, int) else f"[{p}]" for p in e.absolute_path).replace(".[", "[")
        out.append(f"{where or '(root)'}: {e.message}")
    return out


# ------------------------------------------------------------------ rules
def _num(v: Any) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return Decimal(str(v).strip().replace(",", ""))
    except InvalidOperation:
        return None


def _iban_ok(v: str) -> bool:
    s = re.sub(r"\s", "", v).upper()
    if not _IBAN.match(s):
        return False
    digits = "".join(str(int(c, 36)) for c in s[4:] + s[:4])
    return int(digits) % 97 == 1


def _date_ok(v: str, fmt: str | None) -> bool:
    try:
        if fmt:
            datetime.strptime(v, fmt)
        else:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or v == [] or v == {}


def check_value(rule: BusinessRule, v: Any) -> str | None:
    """Return None if fine, else a short reason."""
    c, arg = rule.check, rule.value
    if isinstance(v, dict) and formats.TEXT in v:   # XML element with attributes: use its text
        v = v[formats.TEXT]
    if c == "required":
        return "is missing or empty" if _empty(v) else None
    if _empty(v):
        return None   # other checks only apply when a value is present
    s = str(v).strip()
    if c in ("positive", "min", "max", "numeric"):
        n = _num(v)
        if n is None:
            return f"'{s}' is not a number"
        if c == "positive" and n <= 0:
            return f"must be greater than 0 (got {s})"
        if c == "min" and n < _num(arg):
            return f"must be at least {arg} (got {s})"
        if c == "max" and n > _num(arg):
            return f"must be at most {arg} (got {s})"
        return None
    if c in ("in", "not_in"):
        allowed = [str(x) for x in (arg if isinstance(arg, list) else str(arg or "").split(","))]
        allowed = [a.strip() for a in allowed if a.strip()]
        inside = s in allowed
        if c == "in" and not inside:
            return f"'{s}' is not one of {', '.join(allowed)}"
        if c == "not_in" and inside:
            return f"'{s}' is not allowed"
        return None
    if c == "regex":
        return None if re.fullmatch(str(arg), s) else f"'{s}' does not match the pattern {arg}"
    if c == "max_length":
        return f"is {len(s)} characters, the maximum is {arg}" if len(s) > int(arg) else None
    if c == "min_length":
        return f"is {len(s)} characters, the minimum is {arg}" if len(s) < int(arg) else None
    if c == "iso_currency":
        return None if s in ISO_CURRENCIES else f"'{s}' is not an ISO 4217 currency code"
    if c == "iban":
        return None if _iban_ok(s) else f"'{s}' is not a valid IBAN"
    if c == "bic":
        return None if _BIC.match(s) else f"'{s}' is not a valid BIC (8 or 11 characters)"
    if c == "ifsc":
        return None if _IFSC.match(s) else f"'{s}' is not a valid IFSC code"
    if c == "date":
        return None if _date_ok(s, arg) else f"'{s}' is not a valid date" + (f" in the format {arg}" if arg else "")
    return f"unknown check {c}"


def rule_errors(rules: list[BusinessRule], tree: Any, side: str) -> list[str]:
    errors: list[str] = []
    for rule in rules:
        if rule.on != side:
            continue
        try:
            matches = list(resolve(tree, tokenize(rule.field)))
        except MappingError as e:
            errors.append(f"{rule.field}: {e}")
            continue
        if not matches:
            if rule.check == "required":
                errors.append(rule.message or f"{rule.field} is missing")
            continue
        for idx, value in matches:
            values = value if isinstance(value, list) and rule.check != "required" else [value]
            for v in values:
                why = check_value(rule, v)
                if why:
                    where = rule.field
                    for i in idx:
                        where = where.replace("[*]", f"[{i}]", 1)
                    errors.append(rule.message and f"{where}: {rule.message}" or f"{where} {why}")
    return errors


def describe_rule(rule: BusinessRule) -> str:
    """Plain-words description for the specification document."""
    c, a, f = rule.check, rule.value, rule.field
    text = {
        "required": f"{f} must be present",
        "positive": f"{f} must be greater than zero",
        "min": f"{f} must be at least {a}",
        "max": f"{f} must be at most {a}",
        "numeric": f"{f} must be a number",
        "in": f"{f} must be one of: {', '.join(map(str, a)) if isinstance(a, list) else a}",
        "not_in": f"{f} must not be one of: {', '.join(map(str, a)) if isinstance(a, list) else a}",
        "regex": f"{f} must match the pattern {a}",
        "max_length": f"{f} must be at most {a} characters",
        "min_length": f"{f} must be at least {a} characters",
        "iso_currency": f"{f} must be an ISO 4217 currency code",
        "iban": f"{f} must be a valid IBAN (check digits verified)",
        "bic": f"{f} must be a valid BIC",
        "ifsc": f"{f} must be a valid IFSC code",
        "date": f"{f} must be a valid date" + (f" in the format {a}" if a else " (ISO 8601)"),
    }.get(c, f"{f}: {c}")
    side = "incoming message" if rule.on == "input" else "outgoing message"
    return f"{text} ({side})" + (f'; error text: "{rule.message}"' if rule.message else "")


# ------------------------------------------------------------------ duplicates
def dedup_key(integ: Integration, tree: Any) -> str | None:
    d: Duplicates = integ.duplicates
    if not d.fields:
        return None
    parts = []
    for f in d.fields:
        vals = [v for _, v in resolve(tree, tokenize(f))]
        if not vals or all(_empty(v) for v in vals):
            return None   # no reference in this message: can't judge, so don't block it
        parts.append(json.dumps(vals, sort_keys=True, default=str))
    h = hashlib.sha256((integ.id + "\x1f" + "\x1f".join(parts)).encode()).hexdigest()
    return f"{integ.id}:{h[:40]}"


def fuzzy_text(integ: Integration, tree: Any) -> str | None:
    """Normalised text of the fuzzy duplicate fields (names, addresses), or None if they are empty."""
    from .recordmatch import norm_text
    if not integ.duplicates.fuzzy or tree is None:
        return None
    parts = []
    for f in integ.duplicates.fuzzy:
        vals = [v for _, v in resolve(tree, tokenize(f)) if not _empty(v)]
        parts.append(norm_text(" ".join(str(v) for v in vals)))
    text = " | ".join(parts)
    return text if text.replace("|", "").strip() else None


def find_fuzzy_duplicate(db, integ: Integration, text: str, exclude_id: str | None = None):
    """The most similar recent message (same integration, within the window) at or above the threshold."""
    from sqlalchemy import select
    from .db import Message
    from .recordmatch import text_score
    since = datetime.now(timezone.utc) - timedelta(minutes=integ.duplicates.window_minutes)
    q = (select(Message.id, Message.dedup_text, Message.created_at)
         .where(Message.integration_id == integ.id, Message.dedup_text.is_not(None), Message.created_at >= since,
                Message.status.in_(COUNTED_STATUSES)).order_by(Message.created_at.desc()).limit(2000))
    best = None
    mine = text.split(" | ")
    for mid, other, at in db.execute(q):
        if mid == exclude_id:
            continue
        theirs = other.split(" | ")
        if len(theirs) != len(mine):
            continue
        s = min(text_score(a, b, integ.duplicates.fuzzy_across_scripts) if (a or b) else 100.0
                for a, b in zip(mine, theirs))
        if s >= integ.duplicates.fuzzy_threshold and (best is None or s > best[1]):
            best = (mid, s, at)
    return best


COUNTED_STATUSES = ("received", "transformed", "delivered", "routed", "retry_scheduled", "retrying", "merging", "waiting",
                    "merged")


def find_duplicate(db, integ: Integration, key: str, exclude_id: str | None = None):
    from sqlalchemy import select
    from .db import Message
    since = datetime.now(timezone.utc) - timedelta(minutes=integ.duplicates.window_minutes)
    q = (select(Message).where(Message.dedup_key == key, Message.created_at >= since,
                               Message.status.in_(COUNTED_STATUSES))
         .order_by(Message.created_at.desc()).limit(1))
    if exclude_id:
        q = q.where(Message.id != exclude_id)
    return db.scalars(q).first()


# ------------------------------------------------------------------ one-call helpers
def parse_input(integ: Integration, raw: str | bytes) -> Any:
    try:
        return formats.parse(raw, integ.source.format, integ.source.options)
    except formats.FormatError:
        return None


def check_input(integ: Integration, raw: str | bytes, tree: Any) -> tuple[list[str], list[str]]:
    """Return (schema_errors, rule_errors) for the incoming message."""
    v = integ.validation
    s_err = schema_errors(v.input_schema, raw, integ.source.format, integ.source.options, tree) if v.input_schema else []
    r_err = rule_errors(v.rules, tree, "input") if tree is not None and v.rules else []
    return s_err, r_err


def check_output(integ: Integration, output: str, tree: Any) -> tuple[list[str], list[str]]:
    v = integ.validation
    s_err = schema_errors(v.output_schema, output, integ.target.format, integ.target.options) if v.output_schema else []
    r_err = rule_errors(v.rules, tree, "output") if tree is not None and v.rules else []
    return s_err, r_err


def active(integ: Integration) -> bool:  # noqa: D401
    v = integ.validation
    return bool(v.input_schema or v.output_schema or v.rules)
