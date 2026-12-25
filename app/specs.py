"""Integration specifications: generated from the config, edited in the portal,
signed off by reviewers the author chooses, exported as PDF or Word.

Lifecycle of one version:
    draft -> in_review -> signed_off
                       -> changes_requested -> (edit) -> in_review ...
A newer signed-off version marks the older one as superseded.

The spec is tied to an exact config (config_hash). When the admin setting
"require_signed_spec" is on, a config change can only be approved if a
signed-off spec describes exactly that config.
"""
from __future__ import annotations

import hashlib
import html
import io
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select

from . import settings
from .db import ChangeRequest, SessionLocal, Spec, SpecSignoff, User
from .registry import ConfigError, Registry, registry
from .schemas import AuthConfig, Endpoint, Integration
from .transform import TransformError, transform

EDITABLE = {
    "purpose": "What this integration is for and which business process it supports.",
    "source_system": "",
    "target_system": "",
    "business_owner": "",
    "technical_owner": "",
    "volumes": "Expected volumes, peak times and response-time targets.",
    "assumptions": "Assumptions, dependencies and open points.",
    "sample_input": "",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def config_hash(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()


def require_signed_spec() -> bool:
    from .security import get_setting
    return get_setting("require_signed_spec", "false") == "true"


# ------------------------------------------------------------------ describing a config in words
def describe_auth(a: AuthConfig, inbound: bool) -> str:
    t = a.type
    if t == "none":
        return "None (open endpoint; use only inside a trusted network)" if inbound else "None"
    if t == "api_key":
        return f"API key in header {a.header}"
    if t == "basic":
        return f"HTTP Basic authentication (user {a.username or '-'})"
    if t == "bearer":
        return "Static bearer token"
    if t == "jwt":
        parts = ["JWT bearer token" + (" verified" if inbound else " signed") + f" with {', '.join(a.algorithms)}"]
        if a.audience:
            parts.append(f"audience '{a.audience}'")
        if a.issuer:
            parts.append(f"issuer '{a.issuer}'")
        if a.required_scopes:
            parts.append(f"required scopes: {', '.join(a.required_scopes)}")
        return "; ".join(parts)
    if t == "oauth2":
        how = "token introspection" if a.introspection_url else "JWKS signature check"
        s = f"OAuth2 bearer token, validated by {how}"
        return s + (f"; required scopes: {', '.join(a.required_scopes)}" if a.required_scopes else "")
    if t == "oauth2_client_credentials":
        return f"OAuth2 client credentials (client '{a.client_id}', token URL {a.token_url}" + \
               (f", scope '{a.scope}'" if a.scope else "") + ")"
    return t


def describe_endpoint(ep: Endpoint, integration_id: str, inbound: bool) -> str:
    if ep.type == "http":
        return f"HTTPS POST /api/v1/ingest/{integration_id}" if inbound else f"HTTP {ep.method} {ep.url or '(URL not set)'}"
    if ep.type == "kafka":
        return f"Kafka topic '{ep.topic}' on {ep.bootstrap_servers}" + (f", consumer group '{ep.group_id}'" if inbound and ep.group_id else "")
    if ep.type == "rabbitmq":
        return f"RabbitMQ queue '{ep.queue or ep.routing_key}'"
    return "Result returned directly to the caller" if not inbound else "None"


def describe_format(fmt: str, options: dict) -> str:
    names = {"json": "JSON", "xml": "XML", "csv": "CSV (delimited text)", "txt": "Text"}
    s = names.get(fmt, fmt)
    if fmt == "csv":
        s += f", delimiter '{options.get('delimiter', ',')}'" + (", with header row" if options.get("header", True) else "")
    if fmt == "txt":
        mode = options.get("mode", "lines")
        s += {"lines": ", one record per line", "key_value": ", key=value lines",
              "fixed_width": ", fixed-width records"}.get(mode, "")
    if fmt == "xml" and options.get("root"):
        s += f", root element <{options['root']}>"
    return s


TRANSFORM_WORDS = {"upper": "convert to upper case", "lower": "convert to lower case", "trim": "remove spaces",
                   "int": "convert to whole number", "float": "convert to number", "str": "convert to text",
                   "bool": "convert to true/false", "list": "make a list", "count": "count the items",
                   "digits": "digits of any script as 0-9", "nfc": "one Unicode form",
                   "number": "read as a number (any script's digits)",
                   "number:comma": "read as a number with a decimal comma (any script's digits)"}


def _describe_transform(t: str) -> str:
    if t.startswith("date:"):
        a, b = t[5:].split("->")
        return f"reformat date {a} → {b}"
    if t.startswith("pad:"):
        bits = t.split(":")
        return f"left-pad to {bits[1]} with '{bits[2] if len(bits) > 2 else '0'}'"
    simple = {"fixed:": "format with {} decimals", "prefix:": "add prefix '{}'", "suffix:": "add suffix '{}'",
              "max:": "cut to {} characters", "line:": "take line {} (0 = first)", "lines:": "take lines {} joined",
              "slice:": "take characters {}", "strip:": "strip '{}'", "regex:": "extract with pattern {}",
              "now:": "current time as {}", "comma_decimal:": "decimal comma with {} decimals"}
    for k, text in simple.items():
        if t.startswith(k):
            return text.format(t[len(k):])
    return {"decimal_comma": "decimal comma → point", "now": "current time", "comma_decimal": "decimal comma"}.get(
        t, TRANSFORM_WORDS.get(t, t))


def _source_text(rule: dict) -> str:
    src = rule.get("from")
    if isinstance(src, list):
        bits = [p if isinstance(p, str) else (f"'{p['value']}'" if "value" in p else p.get("from", "?")) for p in src]
        sep = rule.get("join", "")
        return " + ".join(bits) + (f" (joined with {sep!r})" if sep else "")
    if not src and "calc" in rule:
        import re as _re
        return ", ".join(dict.fromkeys(_re.findall(r"\{([^{}]+)\}", str(rule["calc"])))) or "(calculated)"
    return src or "—"


def _describe_calc(expr: str) -> str:
    """Plain-words version of a calculation: fields named by their last part, functions in words."""
    import re as _re
    text = _re.sub(r"\{([^{}]+)\}", lambda m: "[" + m.group(1).split(".")[-1].replace("[*]", "") + "]", expr)
    words = {"round_to(": "round to nearest step(", "round_even(": "round half-even(", "ref_at(": "reference value on date(",
             "ref(": "reference value(", "sum_if(": "sum where(", "count_if(": "count where(", "coalesce(": "first present(",
             "**": "^", "//": " whole-divide "}
    for k, v in words.items():
        text = text.replace(k, v)
    return text


def _describe_table(spec) -> str:
    spec = {"table": spec} if isinstance(spec, str) else dict(spec or {})
    s = f"Look up in reference table '{spec.get('table')}'" + (f" (column {spec['column']})" if spec.get("column") else "")
    action = spec.get("on_missing", "default" if "default" in spec else "reject")
    s += {"reject": "; reject the message if not found", "keep": "; keep the original value if not found",
          "skip": "; leave the field out if not found",
          "default": f"; use '{spec.get('default')}' if not found"}.get(action, "")
    return s


def describe_rule(rule: dict) -> str:
    parts = []
    if "calc" in rule:
        parts.append("Calculate " + _describe_calc(str(rule["calc"])) + " (exact decimals)")
    if "value" in rule:
        parts.append(f"Fixed value '{rule['value']}'")
    if isinstance(rule.get("from"), list):
        parts.append("Combine " + _source_text(rule))
    prep = rule.get("prepare")
    for t in (prep if isinstance(prep, list) else [prep] if prep else []):
        parts.append(_describe_transform(t))
    if rule.get("lookup"):
        pairs = [f"{k} → {v}" for k, v in rule["lookup"].items() if k != "*"]
        s = "Translate " + ", ".join(pairs[:8]) + (" …" if len(pairs) > 8 else "")
        if "*" in rule["lookup"]:
            s += f"; anything else → {rule['lookup']['*']}"
        parts.append(s)
    if rule.get("lookup_table"):
        parts.append(_describe_table(rule["lookup_table"]))
    for kind in ("lookup_api", "lookup_db"):
        if isinstance(rule.get(kind), dict):
            from .transform import live
            sp = rule[kind]
            what = f"the value '{sp['result']}' of the reply" if sp.get("result") else "the reply"
            if kind == "lookup_db":
                what = "the first column of the first row"
            parts.append(f"look up live in {live.label(kind, sp)} and use {what}"
                         + f"; if not found: {sp.get('on_missing', 'reject')}; if it fails: {sp.get('on_error', 'reject')}"
                         + (f" (default '{sp['default']}')" if "default" in sp else "")
                         + (f"; answers kept {sp.get('cache_seconds', 300)} s" if sp.get("cache_seconds", 300) else ""))
    tr = rule.get("transform")
    for t in (tr if isinstance(tr, list) else [tr] if tr else []):
        parts.append(_describe_transform(t))
    if "default" in rule:
        parts.append(f"default '{rule['default']}' when missing")
    if rule.get("note"):
        parts.append(str(rule["note"]))
    if not parts:
        parts.append("Copy as is")
    s = "; ".join(parts)
    return s[0].upper() + s[1:]


def _business_terms(rules: list[dict]) -> list[dict | None]:
    """The glossary term of each rule's target field (or else its source field), roadmap item 44."""
    try:
        from .glossary import term_for
        return [term_for(r.get("to")) or (term_for(r["from"]) if isinstance(r.get("from"), str) else None)
                for r in rules]
    except Exception:  # noqa: BLE001
        return [None] * len(rules)


def _mapping_blocks(mapping: dict | None, empty_text: str) -> list[dict]:
    if not mapping:
        return [{"type": "p", "text": empty_text}]
    blocks = []
    fields = mapping.get("fields") or []
    if fields:
        rows = [[str(i + 1), _source_text(r) if not isinstance(r.get("from"), list) else "(several)", r["to"], describe_rule(r), "Yes" if r.get("required") else "",
                 r.get("description", "")] for i, r in enumerate(fields)]
        terms = _business_terms(fields)
        if any(terms):
            for row, t in zip(rows, terms):
                row.insert(3, t["term"] if t else "")
            blocks.append({"type": "table", "header": ["#", "Source field", "Target field", "Business term", "Rule",
                                                       "Required", "Notes"],
                           "rows": rows, "widths": [5, 19, 21, 16, 21, 9, 9]})
            used: dict[str, dict] = {}
            for r, t in zip(fields, terms):
                if t:
                    used.setdefault(t["term"], {"definition": t["definition"], "fields": []})["fields"].append(r["to"])
            blocks.append({"type": "h3", "text": "Business terms (from the glossary)"})
            blocks.append({"type": "table", "header": ["Term", "Definition", "Target fields"],
                           "rows": [[k, v["definition"] or "", ", ".join(v["fields"])] for k, v in used.items()],
                           "widths": [24, 46, 30]})
        else:
            blocks.append({"type": "table", "header": ["#", "Source field", "Target field", "Rule", "Required", "Notes"],
                           "rows": rows, "widths": [5, 23, 26, 25, 11, 10]})
    if (mapping.get("mode") or ("explicit" if fields else "passthrough")) == "passthrough":
        blocks.insert(0, {"type": "p", "text": "All source fields are copied to the target, then the rules below apply."})
    if mapping.get("rename"):
        blocks.append({"type": "h3", "text": "Renamed tags / keys (everywhere in the message)"})
        blocks.append({"type": "table", "header": ["Source name", "Target name"],
                       "rows": [[k, v] for k, v in mapping["rename"].items()], "widths": [50, 50]})
    if mapping.get("drop"):
        blocks.append({"type": "p", "text": "Removed from the output: " + ", ".join(mapping["drop"])})
    if mapping.get("wrap"):
        blocks.append({"type": "p", "text": f"Output is wrapped in <{mapping['wrap']}>."})
    return blocks


# ------------------------------------------------------------------ the document
def _gap_blocks(spec: Spec) -> list[dict]:
    if not spec.gap_analysis:
        return []
    from .directory import gap_document
    f = spec.gap_analysis["format"]
    return [{"type": "h2", "text": f"2a. Gap analysis against {f['message_type']} {f['version']}"},
            {"type": "p", "text": "The source format was compared with the format definition held in this "
                                  "organisation's format directory. Findings at the time of the comparison:"},
            *gap_document(spec.gap_analysis)]


def _safety_bullets(integ: Integration) -> list[str]:
    from .validation import describe_rule
    v, d, out = integ.validation, integ.duplicates, []
    verb = "rejected with HTTP 422" if v.mode == "reject" else "accepted but flagged with a warning"
    if v.input_schema:
        out.append(f"Incoming messages are validated against the {'XSD' if v.input_schema.type == 'xsd' else 'JSON Schema'}"
                   f"{' ' + v.input_schema.name if v.input_schema.name else ''}; messages that do not conform are {verb}.")
    if v.output_schema:
        out.append(f"Outgoing messages are validated against the {'XSD' if v.output_schema.type == 'xsd' else 'JSON Schema'}"
                   f"{' ' + v.output_schema.name if v.output_schema.name else ''} before delivery; failures are {verb}.")
    if v.rules:
        out.append(f"Business rules (a breach means the message is {verb}): "
                   + "; ".join(describe_rule(r) for r in v.rules) + ".")
    if d.fields:
        out.append(f"Duplicate check: a message with the same {', '.join(d.fields)} as one accepted in the last "
                   f"{d.window_minutes} minutes is " + ("rejected with HTTP 409." if d.action == "reject"
                                                         else "accepted but flagged as a possible duplicate."))
    if integ.retry.max_attempts:
        out.append(f"If delivery still fails, it is retried automatically up to {integ.retry.max_attempts} more times "
                   f"(starting after {integ.retry.backoff_seconds} seconds, doubling up to "
                   f"{integ.retry.max_backoff_seconds} seconds), then moved to the dead-letter queue.")
    return out


def build_document(spec: Spec, integ: Integration, signoffs: list[SpecSignoff] | None = None) -> list[dict]:
    f = {**{k: "" for k in EDITABLE}, **(spec.fields or {})}
    t = lambda v, placeholder="—": v.strip() if isinstance(v, str) and v.strip() else placeholder  # noqa: E731
    doc: list[dict] = [
        {"type": "title", "text": f"Integration specification: {integ.name}"},
        {"type": "kv", "rows": [
            ["Integration ID", integ.id], ["Version", f"v{spec.version}"],
            ["Status", spec.status.replace("_", " ")], ["Author", spec.author],
            ["Date", (spec.submitted_at or spec.updated_at or spec.created_at or _now()).strftime("%d %b %Y")],
            ["Tenant", integ.tenant],
            ["Describes config", f"{spec.config_source or 'live'}, fingerprint {(spec.config_hash or '')[:12]}"],
        ]},
        {"type": "h2", "text": "1. Purpose and scope"},
        {"type": "p", "text": t(f["purpose"], integ.description or "—")},
        {"type": "kv", "rows": [["Source system", t(f["source_system"])], ["Target system", t(f["target_system"])],
                                ["Business owner", t(f["business_owner"])], ["Technical owner", t(f["technical_owner"])]]},
        {"type": "h2", "text": "2. Interface overview"},
        {"type": "kv", "rows": [
            ["Inbound channel", describe_endpoint(integ.inbound, integ.id, True)],
            ["Inbound authentication", describe_auth(integ.inbound.auth, True)],
            ["Source format", describe_format(integ.source.format, integ.source.options)],
            ["Target format", describe_format(integ.target.format, integ.target.options)],
            ["Outbound channel", describe_endpoint(integ.outbound, integ.id, False)],
            ["Outbound authentication", describe_auth(integ.outbound.auth, False) if integ.outbound.type != "none" else "—"],
        ] + ([["XSLT", ", ".join(x for x in (integ.xslt.pre and f"before mapping: {integ.xslt.pre}",
                                               integ.xslt.post and f"after mapping: {integ.xslt.post}") if x)]]
             if integ.xslt.pre or integ.xslt.post else [])},
        *_gap_blocks(spec),
        {"type": "h2", "text": "3. Field mapping (request)"},
        *_mapping_blocks(integ.mapping, "No field mapping: the message is converted between formats unchanged."
                         if not (integ.xslt.pre or integ.xslt.post) else "The XSLT stylesheet defines the mapping."),
        {"type": "h2", "text": "4. Response handling"},
    ]
    if integ.outbound.type == "none":
        doc.append({"type": "p", "text": "There is no downstream call; the transformed message is returned to the caller."})
    elif integ.response and integ.response.enabled:
        doc.append({"type": "p", "text": f"The target's {integ.response.source.format.upper()} response is converted to "
                                         f"{integ.response.target.format.upper()} for the caller:"})
        doc += _mapping_blocks(integ.response.mapping, "Formats are converted without field changes.")
    else:
        doc.append({"type": "p", "text": "The target system's response is returned to the caller unchanged."})
    doc += [
        {"type": "h2", "text": "5. Error handling and retries"},
        {"type": "bullets", "items": [
            "Invalid input is rejected with HTTP 422 and the failing stage (parse, mapping, serialize, xslt).",
            f"Delivery to the target is retried up to {settings.DELIVERY_RETRIES} times with back-off on "
            "server errors, timeouts, 401 and 429.",
            "Every message is stored with its request, transformed payload and response; failed messages can be "
            "corrected and resent by authorised operators, with a full audit trail.",
        ] + _safety_bullets(integ)},
        {"type": "h2", "text": "6. Security and data protection"},
        {"type": "bullets", "items": [
            f"Inbound: {describe_auth(integ.inbound.auth, True)}.",
            f"Outbound: {describe_auth(integ.outbound.auth, False) if integ.outbound.type != 'none' else 'not applicable'}.",
            "Secrets are held in environment variables, never in the configuration.",
            ("Payloads are stored for issue analysis" + (f"; these fields are masked: {', '.join(integ.mask_fields)}"
             if integ.mask_fields else "; no fields are masked")
             + (f"; these fields are encrypted and shown masked: {', '.join(_protected(integ))}"
                if _protected(integ) else "")) if integ.store_payloads else "Payloads are not stored.",
            "Credentials in request headers are never stored.",
        ]},
        {"type": "h2", "text": "7. Volumes and service levels"},
        {"type": "p", "text": t(f["volumes"])},
        {"type": "h2", "text": "8. Example"},
    ]
    sample = (f.get("sample_input") or "").strip()
    if sample:
        doc.append({"type": "h3", "text": f"Input ({integ.source.format.upper()})"})
        doc.append({"type": "code", "text": sample[:6000]})
        try:
            out = transform(sample, integ.request_spec(), registry.dir).output
            doc.append({"type": "h3", "text": f"Output ({integ.target.format.upper()})"})
            doc.append({"type": "code", "text": out[:6000]})
        except TransformError as e:
            doc.append({"type": "p", "text": f"The sample could not be transformed: {e}"})
    else:
        doc.append({"type": "p", "text": "No sample message has been added."})
    doc += [{"type": "h2", "text": "9. Assumptions and open points"}, {"type": "p", "text": t(f["assumptions"])}]
    doc.append({"type": "h2", "text": "10. Sign-off"})
    if signoffs:
        names = _full_names([s.reviewer for s in signoffs])
        doc.append({"type": "table", "header": ["Reviewer", "Decision", "Date", "Comment"],
                    "rows": [[names.get(s.reviewer, s.reviewer), s.decision.capitalize(),
                              s.decided_at.strftime("%d %b %Y %H:%M") if s.decided_at else "",
                              s.comment or ""] for s in signoffs], "widths": [28, 14, 20, 38]})
    else:
        doc.append({"type": "p", "text": "Not yet sent for sign-off."})
    return doc


def _full_names(usernames: list[str]) -> dict[str, str]:
    with SessionLocal() as db:
        rows = db.execute(select(User.username, User.full_name).where(User.username.in_(usernames))).all()
    return {u: f"{n} ({u})" if n else u for u, n in rows}


# ------------------------------------------------------------------ renderers
HTML_STYLE = ("<style>body{font:14px/1.5 system-ui,Segoe UI,Roboto,sans-serif;color:#1B2A2C;max-width:960px;margin:0 auto;"
              "padding:0 24px 40px}.brandbar{display:flex;align-items:center;gap:12px;background:#0B2F35;color:#fff;"
              "padding:12px 20px;margin:0 -24px 20px}.brandbar svg{height:28px;width:auto}.brandbar b{font-size:20px}"
              ".brandbar span{color:#9dbdbe;font-size:13px}h1,h2{color:#0B2F35}table{border-collapse:collapse;width:100%;"
              "margin:6px 0 14px;font-size:12.5px}th,td{border:1px solid #E2DDD2;padding:4px 6px;text-align:left;"
              "vertical-align:top}thead th{background:#0B2F35;color:#fff}table.kv th{background:#F6F4EF;width:30%}"
              "pre{background:#F6F4EF;padding:10px;overflow:auto;font-size:12px}</style>")


def brand_header_html() -> str:
    from . import brand
    return (f'<div class="brandbar">{brand.mark_svg(dark=True)}<b>{html.escape(brand.NAME)}</b>'
            f'<span>{html.escape(brand.TAGLINE)}</span></div>')


def render_html(doc: list[dict], branded: bool = False) -> str:
    e = html.escape
    out = [HTML_STYLE, brand_header_html()] if branded else []
    for b in doc:
        t = b["type"]
        if t == "title":
            out.append(f"<h1>{e(b['text'])}</h1>")
        elif t in ("h2", "h3"):
            out.append(f"<{t}>{e(b['text'])}</{t}>")
        elif t == "p":
            out.append("".join(f"<p>{e(line)}</p>" for line in b["text"].split("\n\n")))
        elif t == "bullets":
            out.append("<ul>" + "".join(f"<li>{e(i)}</li>" for i in b["items"]) + "</ul>")
        elif t == "code":
            out.append(f"<pre>{e(b['text'])}</pre>")
        elif t == "kv":
            out.append('<table class="kv">' + "".join(f"<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>"
                                                       for k, v in b["rows"]) + "</table>")
        elif t == "table":
            out.append("<table><thead><tr>" + "".join(f"<th>{e(h)}</th>" for h in b["header"]) + "</tr></thead><tbody>" +
                       "".join("<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in r) + "</tr>" for r in b["rows"]) +
                       "</tbody></table>")
    return "\n".join(out)


def _protected(integ) -> list[str]:
    from .protect_rules import fields_for
    return fields_for(integ)


from .brand import INK, LINE, MUTED, PETROL, TEAL  # noqa: E402,F401  (one place for brand colours)


def render_pdf(doc: list[dict]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (ListFlowable, ListItem, Paragraph, Preformatted, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    ss = getSampleStyleSheet()
    from . import pdftext                 # Thai, Arabic, Chinese and Greek shown, not boxes (roadmap item 57.5)
    F, FB = pdftext.body_fonts()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontName=F, fontSize=10, leading=14, textColor=INK)
    small = ParagraphStyle("s", parent=body, fontSize=8.5, leading=11)
    small_b = ParagraphStyle("sb", parent=small, fontName=FB, textColor=colors.white)
    title = ParagraphStyle("t", parent=body, fontName=FB, fontSize=18, leading=22, textColor=PETROL,
                           spaceAfter=8)
    h2 = ParagraphStyle("h2", parent=body, fontName=FB, fontSize=13, leading=17, textColor=PETROL,
                        spaceBefore=12, spaceAfter=5)
    h3 = ParagraphStyle("h3", parent=body, fontName=FB, fontSize=10.5, textColor=INK, spaceBefore=6)
    code = ParagraphStyle("c", parent=body, fontName="Courier", fontSize=7.8, leading=9.5,
                          backColor=colors.HexColor("#F6F4EF"), borderPadding=6, leftIndent=4, rightIndent=4)
    width = A4[0] - 36 * mm
    esc = lambda s: pdftext.runs(html.escape(str(s)))  # noqa: E731
    story = []
    for b in doc:
        t = b["type"]
        if t == "title":
            story.append(Paragraph(esc(b["text"]), title))
        elif t == "h2":
            story.append(Paragraph(esc(b["text"]), h2))
        elif t == "h3":
            story.append(Paragraph(esc(b["text"]), h3))
        elif t == "p":
            for para in b["text"].split("\n\n"):
                story.append(Paragraph(esc(para).replace("\n", "<br/>"), body))
        elif t == "bullets":
            story.append(ListFlowable([ListItem(Paragraph(esc(i), body), leftIndent=12) for i in b["items"]],
                                      bulletType="bullet", start="•", leftIndent=12))
        elif t == "code":
            story.append(Spacer(1, 3))
            if b["text"].isascii():
                story.append(Preformatted(b["text"], code, maxLineLength=110))
            else:                         # a configuration with Chinese or Arabic field names: their fonts too
                from reportlab.platypus import XPreformatted
                story.append(XPreformatted(pdftext.runs(html.escape(b["text"])), code))
            story.append(Spacer(1, 6))
        elif t in ("kv", "table"):
            if t == "kv":
                data = [[Paragraph(f"<b>{esc(k)}</b>", small), Paragraph(esc(v), small)] for k, v in b["rows"]]
                cw = [width * 0.3, width * 0.7]
                style = [("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F6F4EF"))]
            else:
                data = [[Paragraph(esc(h), small_b) for h in b["header"]]] + \
                       [[Paragraph(esc(c), small) for c in r] for r in b["rows"]]
                w = b.get("widths") or [100 / len(b["header"])] * len(b["header"])
                cw = [width * x / sum(w) for x in w]
                style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(PETROL))]
            tbl = Table(data, colWidths=cw, repeatRows=1 if t == "table" else 0)
            tbl.setStyle(TableStyle(style + [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor(LINE)),
                                             ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
            story.append(Spacer(1, 3))
            story.append(tbl)
            story.append(Spacer(1, 6))

    from . import brand
    logo = brand.mark_on_dark_png()

    def frame(canvas, d):
        canvas.saveState()
        band = 11 * mm
        canvas.setFillColor(colors.HexColor(PETROL))
        canvas.rect(0, A4[1] - band, A4[0], band, stroke=0, fill=1)
        x = 18 * mm
        if logo:
            canvas.drawImage(str(logo), x, A4[1] - band + 2 * mm, width=7.8 * mm, height=7 * mm, mask="auto")
            x += 10 * mm
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 11)
        canvas.drawString(x, A4[1] - band + 4 * mm, brand.NAME)
        canvas.setFillColor(colors.HexColor("#9DBDBE"))
        canvas.setFont("Helvetica", 8.5)
        canvas.drawString(x + canvas.stringWidth(brand.NAME, "Helvetica-Bold", 11) + 3 * mm, A4[1] - band + 4 * mm,
                          brand.TAGLINE)
        canvas.setStrokeColor(colors.HexColor(LINE))
        canvas.line(18 * mm, 14 * mm, A4[0] - 18 * mm, 14 * mm)
        canvas.setFillColor(colors.HexColor(MUTED))
        foot = (doc[0]["text"] if doc else "")[:110]
        canvas.setFont(pdftext.font_for(foot), 8)
        canvas.drawString(18 * mm, 10 * mm, pdftext.line(foot))
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{brand.NAME} · Page {d.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=20 * mm,
                      bottomMargin=20 * mm, title=doc[0]["text"] if doc else "Specification", author=brand.NAME,
                      creator=f"{brand.NAME} - {brand.CATEGORY}").build(
        story, onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()


def _right_to_left(d, qn, OxmlElement) -> None:
    """Arabic runs marked right to left, and paragraphs that are mostly Arabic laid out right to left (item 57.5)."""
    import re as _re
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    ar = _re.compile(r"[\u0600-\u06ff\u0750-\u077f\ufb50-\ufeff]")
    paras = list(d.paragraphs) + [p for t in d.tables for row in t.rows for c in row.cells for p in c.paragraphs]
    for p in paras:
        text = p.text
        if not ar.search(text):
            continue
        for r in p.runs:
            if ar.search(r.text):
                r._element.get_or_add_rPr().append(OxmlElement("w:rtl"))
        letters = [c for c in text if c.isalpha()]
        if letters and sum(1 for c in letters if ar.match(c)) * 2 > len(letters):
            p._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT


def render_docx(doc: list[dict]) -> bytes:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    from docx.shared import Mm

    from . import brand
    d = Document()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    rf = st.element.get_or_add_rPr().get_or_add_rFonts()      # Chinese, Thai and Arabic fonts (roadmap item 57.5)
    rf.set(qn("w:eastAsia"), "Microsoft YaHei")
    rf.set(qn("w:cs"), "Tahoma")
    petrol = RGBColor.from_string(PETROL.lstrip("#").upper())
    sec = d.sections[0]
    hp = sec.header.paragraphs[0]
    if brand.mark_png():
        hp.add_run().add_picture(str(brand.mark_png()), height=Mm(6))
        hp.add_run("  ")
    r = hp.add_run(brand.NAME)
    r.bold, r.font.size, r.font.color.rgb = True, Pt(13), petrol
    r = hp.add_run(f"   {brand.TAGLINE}")
    r.font.size, r.font.color.rgb = Pt(9), RGBColor.from_string(MUTED.lstrip("#").upper())
    fp = sec.footer.paragraphs[0]
    r = fp.add_run(f"{brand.NAME} · {brand.CATEGORY}" + (f" · {doc[0]['text']}" if doc else ""))
    r.font.size, r.font.color.rgb = Pt(8), RGBColor.from_string(MUTED.lstrip("#").upper())
    d.core_properties.author = brand.NAME
    if doc:
        d.core_properties.title = doc[0]["text"]

    def shade(cell, hex_color):
        tc = cell._tc.get_or_add_tcPr()
        sh = OxmlElement("w:shd")
        sh.set(qn("w:val"), "clear")
        sh.set(qn("w:color"), "auto")
        sh.set(qn("w:fill"), hex_color)
        tc.append(sh)

    for b in doc:
        t = b["type"]
        if t == "title":
            h = d.add_heading(b["text"], level=0)
            for r in h.runs:
                r.font.color.rgb = petrol
        elif t in ("h2", "h3"):
            h = d.add_heading(b["text"], level=1 if t == "h2" else 2)
            for r in h.runs:
                r.font.color.rgb = petrol
        elif t == "p":
            for para in b["text"].split("\n\n"):
                d.add_paragraph(para)
        elif t == "bullets":
            for i in b["items"]:
                d.add_paragraph(i, style="List Bullet")
        elif t == "code":
            p = d.add_paragraph()
            run = p.add_run(b["text"])
            run.font.name, run.font.size = "Consolas", Pt(8)
        elif t in ("kv", "table"):
            rows = b["rows"]
            header = None if t == "kv" else b["header"]
            ncols = 2 if t == "kv" else len(header)
            tbl = d.add_table(rows=(len(rows) + (1 if header else 0)), cols=ncols)
            tbl.style = "Table Grid"
            tbl.alignment = WD_TABLE_ALIGNMENT.LEFT
            r0 = 0
            if header:
                for j, h in enumerate(header):
                    c = tbl.rows[0].cells[j]
                    c.text = ""
                    run = c.paragraphs[0].add_run(h)
                    run.bold, run.font.color.rgb, run.font.size = True, RGBColor(0xFF, 0xFF, 0xFF), Pt(9)
                    shade(c, "0B2F35")
                r0 = 1
            for i, row in enumerate(rows):
                for j, val in enumerate(row):
                    c = tbl.rows[r0 + i].cells[j]
                    c.text = ""
                    run = c.paragraphs[0].add_run(str(val))
                    run.font.size = Pt(9)
                    if t == "kv" and j == 0:
                        run.bold = True
                        shade(c, "F6F4EF")
            d.add_paragraph()
    buf = io.BytesIO()
    _right_to_left(d, qn, OxmlElement)
    d.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ workflow
def _config_for(integration_id: str) -> tuple[str, str]:
    """Spec describes the pending change if there is one (that's what is about to go live), else the live config."""
    with SessionLocal() as db:
        cr = db.scalar(select(ChangeRequest).where(ChangeRequest.integration_id == integration_id,
                                                   ChangeRequest.status == "pending"))
    if cr and cr.action != "delete":
        return cr.content, f"change #{cr.id}"
    live = registry.raw_text(integration_id)
    if live is None:
        raise HTTPException(404, "Integration not found")
    return live, "live"


def parse_config(text: str) -> Integration:
    try:
        return Registry.parse_text(text)
    except ConfigError as e:
        raise HTTPException(422, f"The config this spec describes is not valid: {e}") from e


def get_spec(db, spec_id: int) -> Spec:
    s = db.get(Spec, spec_id)
    if not s:
        raise HTTPException(404, "Specification not found")
    return s


def current_signoffs(db, spec: Spec) -> list[SpecSignoff]:
    return db.scalars(select(SpecSignoff).where(SpecSignoff.spec_id == spec.id, SpecSignoff.round == spec.round)
                      .order_by(SpecSignoff.id)).all() if spec.round else []


def create(integration_id: str, author: str, gap_analysis: dict | None = None,
           prefill: dict | None = None) -> Spec:
    text, source = _config_for(integration_id)
    parse_config(text)
    with SessionLocal() as db:
        open_spec = db.scalar(select(Spec).where(Spec.integration_id == integration_id,
                                                 Spec.status.in_(("draft", "in_review", "changes_requested"))))
        if open_spec:
            raise HTTPException(409, f"Version v{open_spec.version} is still {open_spec.status.replace('_', ' ')}. "
                                     "Finish or edit that one first.")
        last = db.scalar(select(Spec).where(Spec.integration_id == integration_id).order_by(Spec.version.desc()))
        fields = dict(last.fields or {}) if last else {k: "" for k in EDITABLE}
        for k, v in (prefill or {}).items():
            if k in EDITABLE and v and not (fields.get(k) or "").strip():
                fields[k] = v
        if gap_analysis is None and last is not None:
            gap_analysis = last.gap_analysis           # a new version keeps the gap analysis it was based on
        s = Spec(integration_id=integration_id, version=(last.version + 1) if last else 1, status="draft",
                 fields=fields, config_text=text, config_hash=config_hash(text), config_source=source, author=author,
                 gap_analysis=gap_analysis)
        db.add(s)
        db.commit()
        db.refresh(s)
        return s


def _editable(spec: Spec) -> None:
    if spec.status not in ("draft", "changes_requested"):
        raise HTTPException(409, f"This version is {spec.status.replace('_', ' ')} and can't be edited. "
                                 "Create a new version instead.")


def update_fields(spec_id: int, fields: dict) -> Spec:
    with SessionLocal() as db:
        s = get_spec(db, spec_id)
        _editable(s)
        clean = {k: str(v)[:20000] for k, v in fields.items() if k in EDITABLE}
        s.fields = {**(s.fields or {}), **clean}
        db.commit()
        db.refresh(s)
        return s


def refresh_config(spec_id: int) -> Spec:
    with SessionLocal() as db:
        s = get_spec(db, spec_id)
        _editable(s)
        text, source = _config_for(s.integration_id)
        parse_config(text)
        s.config_text, s.config_hash, s.config_source = text, config_hash(text), source
        db.commit()
        db.refresh(s)
        return s


def submit(spec_id: int, author: str, reviewers: list[str]) -> Spec:
    from .security import role_permissions
    reviewers = list(dict.fromkeys(r.strip().lower() for r in reviewers if r.strip()))
    if not reviewers:
        raise HTTPException(422, "Choose at least one reviewer")
    with SessionLocal() as db:
        s = get_spec(db, spec_id)
        _editable(s)
        if author in reviewers:
            raise HTTPException(422, "You can't sign off your own specification. Choose other reviewers.")
        users = {u.username: u for u in db.scalars(select(User).where(User.username.in_(reviewers))).all()}
        missing = [r for r in reviewers if r not in users or not users[r].active]
        if missing:
            raise HTTPException(422, f"These reviewers don't exist or are disabled: {missing}")
        no_access = [r for r in reviewers if "integrations.view" not in role_permissions(users[r].role)]
        if no_access:
            raise HTTPException(422, f"These reviewers can't see integrations: {no_access}")
        s.round = (s.round or 0) + 1
        for r in reviewers:
            db.add(SpecSignoff(spec_id=s.id, round=s.round, reviewer=r))
        s.status, s.submitted_at, s.document = "in_review", _now(), None
        db.commit()
        db.refresh(s)
        return s


def decide(spec_id: int, reviewer: str, approve: bool, comment: str | None) -> Spec:
    if not approve and not (comment or "").strip():
        raise HTTPException(422, "Say what needs to change when you request changes")
    with SessionLocal() as db:
        s = get_spec(db, spec_id)
        if s.status != "in_review":
            raise HTTPException(409, f"This specification is {s.status.replace('_', ' ')}, not waiting for sign-off")
        row = db.scalar(select(SpecSignoff).where(SpecSignoff.spec_id == s.id, SpecSignoff.round == s.round,
                                                  SpecSignoff.reviewer == reviewer))
        if not row:
            raise HTTPException(403, "You are not a reviewer of this specification")
        if row.decision != "pending":
            raise HTTPException(409, "You have already given your decision")
        row.decision, row.comment, row.decided_at = ("approved" if approve else "rejected"), \
            (comment or "").strip() or None, _now()
        db.flush()
        rows = current_signoffs(db, s)
        if not approve:
            s.status = "changes_requested"
        elif all(r.decision == "approved" for r in rows):
            s.status, s.signed_off_at = "signed_off", _now()
            for old in db.scalars(select(Spec).where(Spec.integration_id == s.integration_id, Spec.id != s.id,
                                                     Spec.status == "signed_off")).all():
                old.status = "superseded"
            # freeze the signed document
            s.document = build_document(s, parse_config(s.config_text), rows)
        db.commit()
        db.refresh(s)
        return s


def withdraw(spec_id: int, user: str) -> Spec:
    with SessionLocal() as db:
        s = get_spec(db, spec_id)
        if s.status != "in_review":
            raise HTTPException(409, "Only a specification waiting for sign-off can be withdrawn")
        if s.author != user:
            raise HTTPException(403, "Only the author can withdraw it")
        s.status = "draft"
        db.commit()
        db.refresh(s)
        return s


def document_for(spec: Spec) -> list[dict]:
    if spec.status in ("signed_off", "superseded") and spec.document:
        return spec.document
    with SessionLocal() as db:
        rows = current_signoffs(db, spec)
    return build_document(spec, parse_config(spec.config_text), rows)


def signed_spec_for(content: str | None) -> Spec | None:
    h = config_hash(content)
    with SessionLocal() as db:
        return db.scalar(select(Spec).where(Spec.config_hash == h, Spec.status == "signed_off"))


def public(spec: Spec, signoffs: list[SpecSignoff] | None = None) -> dict[str, Any]:
    names = _full_names([x.reviewer for x in signoffs or []]) if signoffs else {}
    return {"id": spec.id, "integration_id": spec.integration_id, "version": spec.version, "status": spec.status,
            "author": spec.author, "fields": {**{k: "" for k in EDITABLE}, **(spec.fields or {})},
            "config_source": spec.config_source, "config_fingerprint": (spec.config_hash or "")[:12],
            "created_at": spec.created_at.isoformat() if spec.created_at else None,
            "submitted_at": spec.submitted_at.isoformat() if spec.submitted_at else None,
            "signed_off_at": spec.signed_off_at.isoformat() if spec.signed_off_at else None,
            "signoffs": [{"reviewer": x.reviewer, "name": names.get(x.reviewer, x.reviewer), "decision": x.decision,
                          "comment": x.comment, "decided_at": x.decided_at.isoformat() if x.decided_at else None}
                         for x in signoffs or []]}


def pending_count_for(username: str) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(SpecSignoff).join(Spec, Spec.id == SpecSignoff.spec_id)
                         .where(SpecSignoff.reviewer == username, SpecSignoff.decision == "pending",
                                Spec.status == "in_review", SpecSignoff.round == Spec.round)) or 0
