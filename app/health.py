"""Integration health report (roadmap item 42).

A housekeeping report over the whole estate, for a period (default the last 30 days):

  idle            integrations that received nothing in the period (and disabled ones still configured)
  connectors      inbound connectors that brought nothing in; outbound connectors that delivered nothing
  tables          active reference tables that no integration uses
  versions        integrations pinned to an older format version than the newest active one, and old active
                  versions that nothing uses any more (candidates to retire)
  duplicates      near-duplicate mappings: two integrations with (almost) the same field rules
  unsigned        running configurations that don't match a signed-off specification

Every finding says what was found and what to do about it. Nothing is changed: it is a report.
On the first day of each month the nightly check sends a summary to alert rules of kind "health_report".
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from .db import AlertRule, Message, SessionLocal
from .registry import registry

log = logging.getLogger("parley.health")
DUPLICATE_SIMILARITY = 0.8
DUPLICATE_MIN_RULES = 4
SECTIONS = [("idle", "Integrations with no traffic"), ("connectors", "Connectors with no traffic"),
            ("tables", "Reference tables nobody uses"), ("versions", "Old format versions"),
            ("duplicates", "Near-duplicate mappings"), ("unsigned", "Configurations without a signed spec")]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(d) -> str | None:
    if not d:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.isoformat()


def _integrations() -> list[tuple]:
    out = []
    for integ, path, err in registry.all():
        if integ is not None and not err:
            out.append((integ, path.read_text(encoding="utf-8")))
    return out


# ------------------------------------------------------------------ traffic
def _traffic(since: datetime) -> tuple[dict, dict, dict]:
    with SessionLocal() as db:
        recent = dict(db.execute(select(Message.integration_id, func.count()).where(
            Message.created_at >= since, Message.channel != "test").group_by(Message.integration_id)).all())
        delivered = dict(db.execute(select(Message.integration_id, func.count()).where(
            Message.created_at >= since, Message.status == "delivered").group_by(Message.integration_id)).all())
        last = dict(db.execute(select(Message.integration_id, func.max(Message.created_at)).where(
            Message.channel != "test").group_by(Message.integration_id)).all())
    return recent, delivered, last


def _idle(integs, recent, last, days) -> list[dict]:
    out = []
    for integ, _t in integs:
        if integ.template:
            continue
        if not integ.enabled:
            out.append({"integration": integ.id, "state": "disabled", "last_message": _ts(last.get(integ.id)),
                        "what": f"{integ.id} is switched off but still configured.",
                        "suggestion": "Delete it (through Approvals) if it is no longer needed."})
        elif not recent.get(integ.id):
            seen = last.get(integ.id)
            out.append({"integration": integ.id, "state": "idle", "last_message": _ts(seen),
                        "what": f"No messages in the last {days} days" + (
                            f" (last one {seen:%d %b %Y})." if seen else "; it has never received one."),
                        "suggestion": "Check with the sender, or switch it off or delete it if it is retired."})
    return out


def _connectors(integs, recent, delivered, days) -> list[dict]:
    out = []
    for integ, _t in integs:
        if integ.template or not integ.enabled:
            continue
        kind_in, kind_out = integ.inbound.type, integ.outbound.type
        if kind_in not in ("http", "none") and not recent.get(integ.id):
            out.append({"integration": integ.id, "side": "inbound", "type": kind_in,
                        "what": f"The {kind_in.replace('_', ' ')} connector brought in nothing in {days} days.",
                        "suggestion": "Use Test connection on the integration; check the source still writes there."})
        if kind_out != "none" and recent.get(integ.id) and not delivered.get(integ.id):
            out.append({"integration": integ.id, "side": "outbound", "type": kind_out,
                        "what": f"Messages arrived but the {kind_out.replace('_', ' ')} connector delivered none "
                                f"in {days} days.",
                        "suggestion": "Open the failed messages (Dashboard › Why messages are failing) "
                                      "and use Test connection."})
    return out


# ------------------------------------------------------------------ reference tables
def tables_used(text: str, names: set[str]) -> set[str]:
    """Reference tables a configuration uses: lookup_table, {table: …} specs and ref('name', …) calls."""
    found = set(re.findall(r"""lookup_table:\s*["']?([\w\-.]+)""", text))
    found |= set(re.findall(r"""\btable:\s*["']?([\w\-.]+)""", text))
    found |= set(re.findall(r"""\bref\(\s*["']([\w\-.]+)""", text))
    return found & names


def _tables(integs) -> list[dict]:
    from .reference_tables import list_tables
    active = [t for t in list_tables() if t.get("status") == "active"]
    names = {t["name"] for t in active}
    used: set[str] = set()
    for _i, text in integs:
        used |= tables_used(text, names)
    return [{"table": t["name"], "version": t.get("version"), "rows": t.get("row_count"),
             "what": f"No integration uses {t['name']} (v{t.get('version')}, {t.get('row_count') or 0} rows).",
             "suggestion": "Retire it under Data maintenance › Reference tables if nothing outside Parley needs it."}
            for t in active if t["name"] not in used]


# ------------------------------------------------------------------ format versions
def _versions(integs) -> list[dict]:
    from .db import FormatEntry
    with SessionLocal() as db:
        entries = db.scalars(select(FormatEntry).where(FormatEntry.status == "active")
                             .order_by(FormatEntry.id)).all()
    by_family: dict[str, list] = {}
    for e in entries:
        by_family.setdefault(e.family, []).append(e)
    pinned: dict[tuple[str, str], list[str]] = {}
    out = []
    for integ, _t in integs:
        for side, ref in (integ.directory or {}).items():
            fam, _, ver = str(ref).partition("@")
            if ver:
                pinned.setdefault((fam, ver), []).append(integ.id)
            versions = by_family.get(fam) or []
            if ver and len(versions) > 1 and versions[-1].version != ver and any(v.version == ver for v in versions):
                out.append({"kind": "behind", "integration": integ.id, "side": side, "family": fam,
                            "version": ver, "latest": versions[-1].version,
                            "what": f"{integ.id} ({side}) uses {fam} {ver}; {versions[-1].version} is the newest.",
                            "suggestion": "Check Format directory › version impact and plan the upgrade."})
    for fam, versions in by_family.items():
        for e in versions[:-1]:
            if not pinned.get((fam, e.version)):
                out.append({"kind": "unused", "family": fam, "version": e.version, "entry": e.id,
                            "latest": versions[-1].version,
                            "what": f"{fam} {e.version} is still active, {versions[-1].version} is newer, and no "
                                    "integration is pinned to it.",
                            "suggestion": "Retire it in the Format directory if no partner still sends it."})
    return out


# ------------------------------------------------------------------ near-duplicate mappings
def _rule_set(integ) -> set[str]:
    out = set()
    for r in (integ.mapping or {}).get("fields") or []:
        if isinstance(r, dict) and r.get("to"):
            out.add(json.dumps({k: r[k] for k in sorted(r) if k != "description"}, sort_keys=True, default=str))
    return out


def _duplicates(integs) -> list[dict]:
    cands = [(i, _rule_set(i)) for i, _t in integs if not i.template]
    cands = [(i, s) for i, s in cands if len(s) >= DUPLICATE_MIN_RULES]
    out = []
    for n, (a, sa) in enumerate(cands):
        for b, sb in cands[n + 1:]:
            if a.extends == b.id or b.extends == a.id or (a.extends and a.extends == b.extends):
                continue                                   # sharing a template is intended
            sim = len(sa & sb) / len(sa | sb)
            if sim >= DUPLICATE_SIMILARITY:
                differ = len(sa ^ sb)
                out.append({"integrations": [a.id, b.id], "similarity": round(sim, 2), "rules": len(sa | sb),
                            "differ": differ,
                            "what": f"{a.id} and {b.id} share {len(sa & sb)} of {len(sa | sb)} field rules"
                                    + (" (identical)." if not differ else f"; {differ} differ."),
                            "suggestion": "Make one a partner template (Build › Templates) and have both extend "
                                          "it, so a fix is made once."})
    return sorted(out, key=lambda d: -d["similarity"])


# ------------------------------------------------------------------ signed specs
def _unsigned(integs) -> list[dict]:
    from .audit_pack import signed_status
    out = []
    for integ, text in integs:
        if integ.template:
            continue
        if signed_status(integ.id, text)["state"] != "signed":
            out.append({"integration": integ.id,
                        "what": f"{integ.id} runs a configuration no signed-off specification matches.",
                        "suggestion": "Generate the specification from the running config and send it for "
                                      "sign-off (Specs)."})
    return out


# ------------------------------------------------------------------ report
def report(days: int = 30) -> dict:
    days = max(1, min(int(days), 366))
    integs = _integrations()
    recent, delivered, last = _traffic(_now() - timedelta(days=days))
    sections = {"idle": _idle(integs, recent, last, days), "connectors": _connectors(integs, recent, delivered, days),
                "tables": _tables(integs), "versions": _versions(integs), "duplicates": _duplicates(integs),
                "unsigned": _unsigned(integs)}
    counts = {k: len(v) for k, v in sections.items()}
    return {"generated_at": _now().isoformat(), "days": days, "integrations": len(integs),
            "total": sum(counts.values()), "counts": counts,
            "titles": dict(SECTIONS), "sections": sections}


def summary_text(r: dict) -> str:
    lines = [f"Parley health report — last {r['days']} days, {r['integrations']} integrations, "
             f"{r['total']} finding(s)."]
    for key, title in SECTIONS:
        items = r["sections"][key]
        if items:
            lines.append(f"\n{title} ({len(items)}):")
            lines += [f"  - {x['what']}" for x in items[:10]]
            if len(items) > 10:
                lines.append(f"  … and {len(items) - 10} more")
    if not r["total"]:
        lines.append("Nothing to tidy up.")
    return "\n".join(lines)


def csv_text(r: dict) -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "subject", "finding", "suggestion"])
    for key, title in SECTIONS:
        for x in r["sections"][key]:
            subject = x.get("integration") or x.get("table") or " + ".join(x.get("integrations") or []) or \
                f"{x.get('family')} {x.get('version')}"
            w.writerow([title, subject, x["what"], x["suggestion"]])
    return buf.getvalue()


def monthly() -> dict | None:
    """Called by the nightly check: on the first day of the month, send the report to health_report alert rules."""
    from zoneinfo import ZoneInfo

    from . import audit, ops
    from .compliance import config
    from .security import get_setting, set_setting
    today = datetime.now(ZoneInfo(config()["timezone"]))
    month = today.strftime("%Y-%m")
    if today.day != 1 or get_setting("health_report_month") == month:
        return None
    set_setting("health_report_month", month)
    r = report(30)
    text = summary_text(r)
    with SessionLocal() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "health_report")).all()
        for rule in rules:
            ops.send(rule, text)
    audit.record("system", "health.report_sent", month, {"findings": r["counts"], "rules": len(rules)})
    return r
