"""Assisted mapping (roadmap item 35): draft mappings, rules from plain words, gap suggestions.

Off unless an administrator switches it on (Settings, roles.manage), and only people whose role has
`assist.use` can call it. When it is off, nothing changes: people build mappings by hand and use the
format directory as before.

Engines
    builtin   Runs inside Parley with no model and no network: the offline field matcher (matching.py),
              sample-based checks (dates, lengths, codes, minor units) and a phrase reader for rules.
              Always available, also as the fallback when a model is unreachable.
    local     A language model the bank runs inside its own network (roadmap 35.2), e.g. Ollama, vLLM or
              llama.cpp, reached through an OpenAI-compatible URL. Hosts outside the bank's network are
              refused unless the administrator explicitly allows them.

Every suggestion is a draft with a confidence and a reason. Nothing is applied until a person accepts
it, and accepted rules go through the usual maker-checker approval.
"""
from __future__ import annotations

import re
from typing import Any

from . import matching
from .security import get_setting, set_setting

DEFAULT_NAME = "Envoy"
ENGINES = ("builtin", "local")


class AssistError(ValueError):
    pass


# ------------------------------------------------------------------ settings
def config() -> dict:
    return {
        "enabled": get_setting("assist_enabled", "false") == "true",
        "name": get_setting("assist_name", DEFAULT_NAME) or DEFAULT_NAME,
        "engine": get_setting("assist_engine", "builtin") or "builtin",
        "server_type": get_setting("assist_server_type", "ollama") or "ollama",
        "endpoint_url": get_setting("assist_endpoint_url", "") or "",
        "api_key_env": get_setting("assist_api_key_env", "") or "",
        "model": get_setting("assist_model", "") or "",
        "allow_external": get_setting("assist_allow_external", "false") == "true",
        "share_samples": get_setting("assist_share_samples", "false") == "true",
        "last_test": get_setting("assist_last_test", "") or "",
    }


def update(values: dict) -> dict:
    for k, v in values.items():
        if v is None:
            continue
        if k == "engine" and v not in ENGINES:
            raise AssistError(f"Engine must be one of {', '.join(ENGINES)}")
        set_setting(f"assist_{k}", ("true" if v else "false") if isinstance(v, bool) else str(v).strip())
    return config()


def enabled() -> bool:
    return config()["enabled"]


# ------------------------------------------------------------------ 1. draft a mapping
DATE_PATTERNS = [  # (regex, strftime)
    (r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d"), (r"\d{8}", "%Y%m%d"), (r"\d{2}/\d{2}/\d{4}", "%d/%m/%Y"),
    (r"\d{2}-\d{2}-\d{4}", "%d-%m-%Y"), (r"\d{2}\.\d{2}\.\d{4}", "%d.%m.%Y"), (r"\d{6}", "%y%m%d"),
    (r"\d{2}-[A-Za-z]{3}-\d{4}", "%d-%b-%Y"), (r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", "%Y-%m-%dT%H:%M:%S"),
]
MINOR_WORDS = ("paise", "cents", "minor", "sen", "fils")


def date_format(sample: str | None) -> str | None:
    s = str(sample or "").strip()
    for rx, fmt in DATE_PATTERNS:
        if re.fullmatch(rx, s):
            return fmt
    return None


def _kind(f: dict) -> str | None:
    words = set(matching._split(re.split(r"[.\[]", f["path"].replace("[*]", ""))[-1]))
    if words & {"amount", "paise", "cents"} or f.get("type") in ("amount", "decimal"):
        return "amount"
    if words & {"date", "datetime"} or f.get("type") == "date" \
            or (date_format(f.get("sample")) and len(str(f.get("sample"))) >= 8):
        return "date"
    return None


def _ref(path: str) -> str:
    return "{" + path + "}"


def _sample_checks(src: dict, tgt: dict) -> tuple[dict, list[str], float]:
    """Extra rule keys, reasons and a confidence adjustment from the two fields' samples and metadata."""
    rule, notes, adj = {}, [], 0.0
    ss, ts = src.get("sample"), tgt.get("sample")
    sname = src["path"].lower()
    # dates in different layouts
    sf, tf = date_format(ss), date_format(ts)
    if sf and tf and sf != tf:
        rule["transform"] = [f"date:{sf}->{tf}"]
        notes.append(f"date {ss} is {sf}, target uses {tf}")
    elif sf and not tf and (tgt.get("type") == "date"):
        if sf != "%Y-%m-%d":
            rule["transform"] = [f"date:{sf}->%Y-%m-%d"]
            notes.append("target is an ISO date")
    # amounts in minor units (paise, cents)
    if any(w in sname for w in MINOR_WORDS) and str(ss or "").isdigit():
        if ts is None or "." in str(ts) or tgt.get("type") in ("number", "amount", "decimal"):
            rule["calc"] = f"round({_ref(src['path'])} / 100, 2)"
            notes.append("source is in minor units (paise/cents): divided by 100")
    # upper-case codes
    codes = tgt.get("codes") or []
    if codes and ss and str(ss).upper() in {str(c).upper() for c in codes} and str(ss) not in codes:
        rule.setdefault("transform", []).append("upper")
        notes.append("target codes are upper case")
    elif codes and ss and str(ss).upper() not in {str(c).upper() for c in codes}:
        notes.append(f"sample {ss!r} is not one of the target codes: a lookup may be needed")
        adj -= 0.1
    # same letters, different case (e.g. "inr" -> "INR")
    if not codes and ss and ts and str(ss) != str(ts) and str(ts).isupper() and str(ss).upper() == str(ts):
        rule.setdefault("transform", []).append("upper")
        notes.append("target sample is upper case")
    # zero-padded identifiers
    if ts and ss and str(ts).isdigit() and str(ss).isdigit() and len(str(ts)) > len(str(ss)) \
            and str(ts).startswith("0"):
        rule.setdefault("transform", []).append(f"pad:{len(str(ts))}:0")
        notes.append(f"target is zero-padded to {len(str(ts))}")
    # length
    ml = tgt.get("max_length")
    if ml and ss and len(str(ss)) > int(ml):
        rule.setdefault("transform", []).append(f"max:{int(ml)}")
        notes.append(f"sample is longer than the target's {ml} characters: cut")
        adj -= 0.05
    if "transform" in rule and len(rule["transform"]) == 1:
        rule["transform"] = rule["transform"][0]
    return rule, notes, adj


def draft_mapping(source: list[dict], target: list[dict], threshold: float = 0.45) -> dict:
    """A proposed rule for every target field, each with a confidence (0-100) and a reason."""
    rows = matching.suggest(source, target, threshold=threshold)
    by_s = {f["path"]: f for f in source}
    by_t = {f["path"]: f for f in target}
    # second pass: a target still empty and exactly one unused source of the same kind (date, amount)
    taken = {r["from"] for r in rows if r["from"]}
    for r in rows:
        if r["from"]:
            continue
        kind = _kind(by_t[r["to"]])
        same = [f for f in source if f["path"] not in taken and kind and _kind(f) == kind
                and f["path"].count("[*]") == r["to"].count("[*]")]
        if len(same) == 1:
            r["from"], r["score"] = same[0]["path"], 0.5
            r["reason"] = f"the only unused {kind} field"
            taken.add(same[0]["path"])
    out = []
    for r in rows:
        t = by_t[r["to"]]
        if not r["from"]:
            only = t.get("codes") or []
            if len(only) == 1:
                out.append({"to": r["to"], "rule": {"to": r["to"], "value": only[0]}, "confidence": 70,
                            "reason": "no source field; the target allows only one code", "status": "suggested"})
            else:
                out.append({"to": r["to"], "rule": None, "confidence": 0, "status": "no_match",
                            "mandatory": bool(t.get("mandatory")),
                            "reason": "no source field found" + (" (mandatory: needs a value)" if t.get("mandatory")
                                                                 else "")})
            continue
        s = by_s[r["from"]]
        extra, notes, adj = _sample_checks(s, t)
        rule = {"to": r["to"]}
        if "calc" in extra:
            rule["calc"] = extra.pop("calc")
        else:
            rule["from"] = r["from"]
        rule.update(extra)
        if t.get("mandatory"):
            rule["required"] = True
        conf = max(1, min(99, round((r["score"] + adj) * 100)))
        out.append({"to": r["to"], "from": r["from"], "rule": rule, "confidence": conf,
                    "reason": "; ".join([r["reason"] or "similar name", *notes]),
                    "source_sample": s.get("sample"), "target_sample": t.get("sample"),
                    "status": "suggested", "engine": "builtin"})
    return {"rules": out, "summary": summarise(out)}


def summarise(rules: list[dict]) -> dict:
    matched = sum(1 for x in rules if x["rule"])
    return {"targets": len(rules), "suggested": matched,
            "high": sum(1 for x in rules if x["rule"] and x["confidence"] >= 85),
            "review": sum(1 for x in rules if x["rule"] and x["confidence"] < 85),
            "unmatched": len(rules) - matched}


# ------------------------------------------------------------------ 2. rule from plain words
_NUM = r"(\d+(?:\.\d+)?)"
_DATE_TOKENS = [("YYYY", "%Y"), ("YY", "%y"), ("MMM", "%b"), ("MM", "%m"), ("DD", "%d"),
                ("HH", "%H"), ("mm", "%M"), ("ss", "%S")]


def _strftime(layout: str) -> str:
    if not re.search(r"[Hh]", layout):                     # no hours: "mm" can only be the month
        layout = layout.replace("mm", "MM")
    out, i = "", 0
    while i < len(layout):
        for tok, code in _DATE_TOKENS:
            if layout[i:i + len(tok)] == tok or (tok not in ("MM", "mm", "MMM") and
                                                  layout[i:i + len(tok)].upper() == tok):
                out += code
                i += len(tok)
                break
        else:
            out += layout[i]
            i += 1
    return out


def _find_field(text: str, fields: list[str]) -> str | None:
    m = re.search(r"\{([^}]+)\}", text)
    if m:
        return m.group(1).strip()
    m = re.search(r"(?:field|from|of|source)\s+[`'\"]?([A-Za-z_][\w.\[\]*@#]*)[`'\"]?", text)
    named = m.group(1) if m else None
    low = text.lower()
    for f in sorted(fields, key=len, reverse=True):          # full path, then the last segment
        if f.lower() in low or (named and named.lower() == f.lower()):
            return f
    for f in fields:
        leaf = re.split(r"[.\[]", f.replace("[*]", ""))[-1]
        if leaf and (re.search(rf"\b{re.escape(leaf.lower())}\b", low) or (named and named.lower() == leaf.lower())):
            return f
    best, best_n = None, 0                                  # every word of a field's name appears
    for f in fields:
        leaf = re.split(r"[.\[]", f.replace("[*]", ""))[-1]
        parts = [w for w in matching._split(leaf) if len(w) >= 3]
        if parts and all(re.search(rf"\b{re.escape(w)}\b", low) for w in parts) and len(parts) > best_n:
            best, best_n = f, len(parts)
    if best:
        return best
    for w in MINOR_WORDS:                                   # "paise to rupees" names the amount in paise
        if re.search(rf"\b{w}\b", low):
            cand = [f for f in fields if w in f.lower()]
            if len(cand) == 1:
                return cand[0]
    if named and named.lower() not in {"the", "a", "an", "it", "field", "value"} and not fields:
        return named
    return None


def rule_from_words(text: str, target: str, source_fields: list[str] | None = None) -> dict:
    """Read a plain-language instruction into a mapping rule. Unknown words lower the confidence and are
    listed, never guessed."""
    words = (text or "").strip()
    if not words:
        raise AssistError("Describe the rule, e.g. 'convert INR paise to rupees, round to 2 decimals'")
    low = words.lower()
    fields = source_fields or []
    rule: dict[str, Any] = {"to": target}
    did: list[str] = []
    used: list[tuple[int, int]] = []

    def hit(rx: str) -> re.Match | None:
        m = re.search(rx, low)
        if m:
            used.append(m.span())
        return m

    # constants
    m = re.search(r"(?:always|fixed value|constant|set (?:it )?to|hard ?code)\s*[:=]?\s*['\"]?([^'\",;]+)['\"]?", words, re.I)
    if m and not re.search(r"\bdefault\b", low):
        rule["value"] = m.group(1).strip()
        used.append(m.span())
        did.append(f"always the value {rule['value']!r}")
        return _finish(rule, did, low, used, words)

    # join
    m = re.search(r"join\s+([\w.\[\]*]+)\s+(?:and|with|\+)\s+([\w.\[\]*]+)(?:\s+(?:with|using|separated by)\s+"
                  r"(?:a\s+)?(space|comma|dash|hyphen|slash|nothing|['\"].*?['\"]))?", words, re.I)
    if m:
        sep = {"space": " ", "comma": ",", "dash": "-", "hyphen": "-", "slash": "/", "nothing": "", None: " "}
        raw = (m.group(3) or "").lower() or None
        rule["from"] = [m.group(1), m.group(2)]
        rule["join"] = sep.get(raw, (m.group(3) or " ").strip("'\""))
        used.append(m.span())
        did.append(f"{m.group(1)} and {m.group(2)} joined with {rule['join']!r}")

    src = rule.get("from") if "from" in rule else _find_field(words, fields)
    expr = _ref(src) if isinstance(src, str) else None

    # arithmetic
    if expr:
        if hit(r"(paise|cents|minor units?|sen|fils)\s+(?:in)?to\s+(rupees|dollars|major units?|ringgit|units?)"):
            expr, _ = f"{expr} / 100", did.append("minor units to major units (÷ 100)")
        elif hit(r"(rupees|dollars|major units?)\s+(?:in)?to\s+(paise|cents|minor units?)"):
            expr, _ = f"{expr} * 100", did.append("major units to minor units (× 100)")
        if m := hit(rf"divided?\s+by\s+{_NUM}"):
            expr, _ = f"{expr} / {m.group(1)}", did.append(f"divided by {m.group(1)}")
        if m := hit(rf"(?:multipl(?:y|ied)\s+by|times)\s+{_NUM}"):
            expr, _ = f"{expr} * {m.group(1)}", did.append(f"multiplied by {m.group(1)}")
        if m := hit(rf"(?:add|plus|with|incl(?:uding)?)\s+{_NUM}\s*%\s*(gst|vat|tax|sst)?"):
            pct = m.group(1)
            expr, _ = f"{expr} * (1 + {pct} / 100)", did.append(f"plus {pct}% {(m.group(2) or 'tax').upper()}")
        if m := hit(rf"(?:less|minus|discount(?: of)?)\s+{_NUM}\s*%"):
            expr, _ = f"{expr} * (1 - {m.group(1)} / 100)", did.append(f"less {m.group(1)}%")
        if m := hit(r"(?:convert|change)?\s*(?:in)?to\s+([A-Z]{3}|[a-z]{3})\s+using\s+(?:table\s+)?([\w\-]+)"):
            ccy_field = next((f for f in fields if re.search(r"(ccy|currency|curr)\b", f.lower())), None)
            key = _ref(ccy_field) if ccy_field else "'<currency field>'"
            expr = f"{expr} * ref('{m.group(2)}', 'rate', {key}, '{m.group(1).upper()}')"
            did.append(f"converted to {m.group(1).upper()} with reference table {m.group(2)}")
        if m := hit(r"round(?:ed)?\s+(?:it\s+)?(?:to\s+)?(?:the\s+)?nearest\s+" + _NUM):
            expr, _ = f"round_to({expr}, {m.group(1)})", did.append(f"rounded to the nearest {m.group(1)}")
        elif m := hit(r"round(?:ed)?\s+(up|down)(?:\s+to\s+(\d+)\s*(?:decimals?|dp|decimal places|places))?"):
            fn = "ceil" if m.group(1) == "up" else "floor"
            expr, _ = f"{fn}({expr}, {m.group(2) or 0})", did.append(f"rounded {m.group(1)}")
        elif m := hit(r"(banker'?s?|half[- ]even)\s+round\w*(?:\s+to\s+(\d+))?"):
            expr, _ = f"round_even({expr}, {m.group(2) or 2})", did.append("banker's rounding")
        elif m := hit(r"round(?:ed|ing)?\s+(?:it\s+)?(?:off\s+)?(?:to\s+)?(\d+)\s*(?:decimals?|dp|decimal places|places|digits)"):
            expr, _ = f"round({expr}, {m.group(1)})", did.append(f"rounded to {m.group(1)} decimals (half up)")
        if expr != _ref(src) and isinstance(src, str):
            rule["calc"] = expr
        elif isinstance(src, str):
            rule["from"] = src

    # transforms
    tf: list[str] = []
    if m := re.search(r"date\s+(?:from\s+)?([YMDHSy/\-. :T]{6,})\s+(?:in)?to\s+([YMDHSy/\-. :T]{6,})", words, re.I):
        used.append(m.span())
        a, b = words[m.start(1):m.end(1)].strip(), words[m.start(2):m.end(2)].strip()
        tf.append(f"date:{_strftime(a)}->{_strftime(b)}")
        did.append(f"date from {a} to {b}")
    if hit(r"\b(upper ?case|uppercase|capitals|upper)\b"):
        tf.append("upper"), did.append("upper case")
    if hit(r"\b(lower ?case|lowercase|lower)\b"):
        tf.append("lower"), did.append("lower case")
    if hit(r"\b(trim|remove (?:leading|trailing|extra) spaces|strip spaces)\b"):
        tf.append("trim"), did.append("spaces trimmed")
    if m := hit(r"(?:left[- ])?pad(?:ded)?\s+(?:it\s+)?(?:to\s+)?(\d+)(?:\s+(?:digits|characters|chars))?\s*(?:with\s+)?(zeros?|0|spaces?)?"):
        ch = " " if (m.group(2) or "").startswith("space") else "0"
        tf.append(f"pad:{m.group(1)}:{ch}"), did.append(f"left-padded to {m.group(1)} with {'zeros' if ch == '0' else 'spaces'}")
    if m := hit(r"(?:first|max(?:imum)?|cut to|truncate(?:d)? to|at most|no more than)\s+(\d+)\s*(?:characters|chars|letters)"):
        tf.append(f"max:{m.group(1)}"), did.append(f"cut to {m.group(1)} characters")
    if m := hit(r"(\d+)\s*decimals?\s+as\s+text|fixed\s+(\d+)\s*decimals?"):
        n = m.group(1) or m.group(2)
        tf.append(f"fixed:{n}"), did.append(f"written with {n} decimals")
    if m := re.search(r"prefix\s+['\"]?([^'\",;\s]+)['\"]?", words, re.I):
        used.append(m.span()), tf.append(f"prefix:{m.group(1)}"), did.append(f"prefixed with {m.group(1)!r}")
    if m := re.search(r"suffix\s+['\"]?([^'\",;\s]+)['\"]?", words, re.I):
        used.append(m.span()), tf.append(f"suffix:{m.group(1)}"), did.append(f"suffixed with {m.group(1)!r}")
    if tf:
        rule["transform"] = tf[0] if len(tf) == 1 else tf
        if "from" not in rule and "calc" not in rule and isinstance(src, str):
            rule["from"] = src

    # look-ups
    if m := re.search(r"look\s*up\s+(?:(?:it|[\w.\[\]*]+)\s+)?(?:in|from|using)\s+(?:the\s+)?(?:reference\s+)?"
                      r"(?:table\s+)?([\w\-]+)(?:,?\s+(?:column|and take|take)\s+([\w\-]+))?", words, re.I) \
            or re.search(r"look\s*up\s+(?:the\s+)?(?:table\s+)?([\w\-]+)(?:,?\s+(?:column|take)\s+([\w\-]+))?", words, re.I):
        used.append(m.span())
        spec: dict[str, Any] = {"table": m.group(1)}
        if m.group(2):
            spec["column"] = m.group(2)
        if hit(r"reject (?:if|when) (?:not found|missing|unknown)"):
            spec["on_missing"] = "reject"
        rule["lookup_table"] = spec if len(spec) > 1 else m.group(1)
        did.append(f"looked up in reference table {m.group(1)}" + (f", column {m.group(2)}" if m.group(2) else ""))
        if "from" not in rule and "calc" not in rule and isinstance(src, str):
            rule["from"] = src

    # default / required
    if m := re.search(r"(?:default(?:\s+(?:to|is|of))?|if (?:empty|missing|blank|not found)\s*(?:,\s*)?(?:use|then|set(?: to)?)?)"
                      r"\s*[:=]?\s*['\"]?([^'\",;]+?)['\"]?(?=$|[,;]|\s+and\b)", words, re.I):
        used.append(m.span())
        rule["default"] = m.group(1).strip()
        did.append(f"{rule['default']!r} when the source is empty")
    if hit(r"\b(required|mandatory|must be present|reject if (?:missing|empty))\b"):
        rule["required"] = True
        did.append("required: the message is rejected without it")

    if "from" not in rule and "calc" not in rule and "value" not in rule:
        if isinstance(src, str):
            rule["from"] = src
            did.insert(0, f"copied from {src}")
    elif isinstance(src, str) and did and not did[0].startswith(("copied", "minor", "major")):
        did.insert(0, f"from {src}")
    elif isinstance(src, str):
        did.insert(0, f"from {src}")
    return _finish(rule, did, low, used, words)


_FILLER = {"convert", "the", "a", "an", "and", "then", "to", "it", "field", "value", "from", "of", "into", "in",
           "please", "make", "take", "use", "using", "with", "inr", "sgd", "usd", "eur", "amount", "is", "be",
           "should", "source", "target", "set", "as", "on", "by", "for", "decimal", "decimals", "places", "s"}


def _finish(rule: dict, did: list[str], low: str, used: list[tuple[int, int]], words: str) -> dict:
    mask = list(low)
    for a, b in used:
        for i in range(a, min(b, len(mask))):
            mask[i] = " "
    leftover = [w for w in re.findall(r"[a-z]{3,}", "".join(mask)) if w not in _FILLER
                and not any(w in str(v).lower() for v in rule.values())]
    has_source = any(k in rule for k in ("from", "calc", "value"))
    conf = 95 if has_source else 30
    conf -= 8 * len(leftover)
    if "<currency field>" in str(rule.get("calc", "")):
        conf -= 25
    problems = []
    if not has_source:
        problems.append("Name the source field, e.g. 'from AmountPaise' or {AmountPaise}.")
    if leftover:
        problems.append("Not understood: " + ", ".join(dict.fromkeys(leftover)) + ". Check the rule before accepting it.")
    if "<currency field>" in str(rule.get("calc", "")):
        problems.append("No currency field found: replace '<currency field>' in the calculation.")
    return {"rule": rule, "confidence": max(5, min(99, conf)), "explanation": did, "problems": problems,
            "status": "suggested" if has_source else "incomplete"}


def preview(rule: dict, sample: Any) -> dict:
    """Run one rule on a parsed sample: what it would write."""
    from .transform import mapping
    try:
        out = mapping.apply_mapping(sample, {"mode": "explicit", "fields": [rule]})
        return {"ok": True, "value": mapping.get(out, str(rule["to"]).replace("[*]", "[0]"))}
    except Exception as e:  # noqa: BLE001 - shown to the person, who decides
        return {"ok": False, "error": str(e)[:300]}


# ------------------------------------------------------------------ 3. gap suggestions
def gap_suggestions(report: dict, threshold: float = 0.3) -> list[dict]:
    """For each mandatory field the comparison could not fill, the likeliest of the unused fields."""
    to_dir = report.get("direction", "to_directory") == "to_directory"
    spare = report.get("extra") or []
    out = []
    for miss in report.get("missing_mandatory") or []:
        best, best_sc, best_reason = None, 0.0, ""
        for f in spare:
            s, t = (f, miss) if to_dir else (miss, f)
            sc, reason = matching.score(s, t)
            if sc > best_sc:
                best, best_sc, best_reason = f, sc, reason
        item = {"field": miss["path"], "type": miss.get("type")}
        codes = miss.get("codes") or []
        if best and best_sc >= threshold:
            pct = round(best_sc * 100)
            item.update(suggestion="source", source=best["path"], confidence=pct, reason=best_reason,
                        sample=best.get("sample"),
                        rule={"to": miss["path"], "from": best["path"], "required": True},
                        message=f"Missing {miss['path']}; suggested source {best['path']}; confidence {pct}%")
        elif len(codes) == 1:
            item.update(suggestion="constant", confidence=70, rule={"to": miss["path"], "value": codes[0]},
                        reason="the format allows only one code",
                        message=f"Missing {miss['path']}; suggested constant {codes[0]!r}; confidence 70%")
        elif re.search(r"(cre|creation|created)\w*(dt|date|tm|time)", miss["path"].lower().replace(".", "")):
            item.update(suggestion="generated", confidence=60, rule={"to": miss["path"], "value": "x",
                                                                    "transform": "now"},
                        reason="a creation time can be set when Parley sends the message",
                        message=f"Missing {miss['path']}; suggested: time of sending; confidence 60%")
        else:
            item.update(suggestion=None, confidence=0, rule=None, reason="no similar field in your format",
                        message=f"Missing {miss['path']}; no suggestion: agree a constant or add the field "
                                "to your system")
        out.append(item)
    return out
