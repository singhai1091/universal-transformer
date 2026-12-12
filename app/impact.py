"""Impact analysis (roadmap item 25).

where_used(term)      every place a field is used: mapping rules (read or written), routes and filters,
                      validation rules, duplicate checks, masked fields, schemas, partner integrations,
                      reference-table columns, format-directory entries, and the signed specifications that
                      describe those integrations.
change_impact(...)    what a proposed change does to fields (removed, renamed, added, changed) and what that
                      breaks: output rules, masking and the output schema still naming a removed field;
                      routed integrations when the source format or split changes (routes hand on the input,
                      not the mapped output); partners of a template; routes to a deleted integration.
                      Shown to the approver before approval.

A term matches a path when it is the whole path or its last part(s): "customer_name" matches
"order.customer_name" and "rows[*].customer_name"; "customer.name" matches "order.customer.name".
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

from .db import FormatEntry, ReferenceTableVersion as ReferenceTable, SessionLocal, Spec
from .registry import ConfigError, Registry, registry

_BRACES = re.compile(r"\{\s*([A-Za-z_@#$][\w.@#\[\]*$-]*)\s*\}")
_IDX = re.compile(r"\[(?:\d+|\*|n)\]")
CATEGORIES = [
    ("mappings", "Mapping rules"),
    ("partner_integrations", "Partner integrations"),
    ("routes", "Routes and filters"),
    ("validation", "Validation and duplicate checks"),
    ("masking", "Masked fields"),
    ("schemas", "Schemas"),
    ("reference_tables", "Reference tables"),
    ("format_directory", "Format directory entries"),
    ("signed_specs", "Signed specifications to re-sign"),
]


def norm(path: str | None) -> str:
    p = _IDX.sub("", str(path or "")).replace("$params.", "params.")
    return p.strip().strip(".").lower()


def matches(path: str | None, term: str) -> bool:
    p, t = norm(path), norm(term)
    return bool(p and t) and (p == t or p.endswith("." + t) or p.endswith("@" + t))


def _leaf(term: str) -> str:
    return norm(term).split(".")[-1].lstrip("@#")


def paths_in_expr(expr: str | None) -> list[str]:
    return _BRACES.findall(expr or "")


# ------------------------------------------------------------------ rules of one integration
def rule_uses(mapping: dict | None) -> list[dict]:
    """Every field reference in a mapping: {side: read|write, path, rule_to, how}."""
    out: list[dict] = []
    if not mapping:
        return out
    for r in mapping.get("fields") or []:
        to = r.get("to")
        if to:
            out.append({"side": "write", "path": to, "rule_to": to, "how": "target"})
        if r.get("from"):
            out.append({"side": "read", "path": r["from"], "rule_to": to, "how": "source"})
        for p in paths_in_expr(r.get("calc")):
            out.append({"side": "read", "path": p, "rule_to": to, "how": "calculation"})
        lt = r.get("lookup_table")
        if isinstance(lt, dict):
            for p in paths_in_expr(str(lt.get("as_of") or "")):
                out.append({"side": "read", "path": p, "rule_to": to, "how": "lookup date"})
    for f in mapping.get("filter") or []:
        for p in [f.get("items")] + paths_in_expr(f.get("keep_if")):
            if p:
                out.append({"side": "read", "path": p, "rule_to": None, "how": "filter"})
    for n in mapping.get("name_from") or []:
        for p in (n.get("items"), n.get("key")):
            if p:
                out.append({"side": "read", "path": p, "rule_to": None, "how": "names from data"})
    for k, v in (mapping.get("rename") or {}).items():
        out.append({"side": "read", "path": k, "rule_to": v, "how": "rename"})
        out.append({"side": "write", "path": v, "rule_to": v, "how": "rename"})
    for d in mapping.get("drop") or []:
        out.append({"side": "read", "path": d, "rule_to": None, "how": "dropped"})
    return out


def _schema_mentions(content: str, term: str) -> bool:
    leaf = _leaf(term)
    return bool(leaf) and re.search(rf"""(name=["']{re.escape(leaf)}["']|["']{re.escape(leaf)}["']\s*:)""",
                                    content, re.I) is not None


def _uses_in(integ, term: str) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {k: [] for k, _ in CATEGORIES}
    iid = integ.id
    for u in rule_uses(integ.mapping):
        if matches(u["path"], term):
            cat = "routes" if u["how"] == "filter" else "mappings"
            found[cat].append({"integration": iid, "where": "request mapping", **u})
    if integ.response and integ.response.mapping:
        for u in rule_uses(integ.response.mapping):
            if matches(u["path"], term):
                found["mappings"].append({"integration": iid, "where": "response mapping", **u})
    if integ.routing:
        if integ.routing.split and matches(integ.routing.split, term):
            found["routes"].append({"integration": iid, "side": "read", "path": integ.routing.split, "how": "split"})
        for r in integ.routing.routes:
            for p in paths_in_expr(r.when):
                if matches(p, term):
                    found["routes"].append({"integration": iid, "side": "read", "path": p, "how": f"route to {r.to}",
                                            "condition": r.when})
    for rule in integ.validation.rules:
        if matches(rule.field, term):
            found["validation"].append({"integration": iid, "side": "read" if rule.on == "input" else "write",
                                        "path": rule.field, "how": f"rule {rule.check} on {rule.on}"})
    for p in integ.duplicates.fields + integ.duplicates.fuzzy:
        if matches(p, term):
            found["validation"].append({"integration": iid, "side": "read", "path": p, "how": "duplicate check"})
    for k in integ.mask_fields:
        if matches(k, term):
            found["masking"].append({"integration": iid, "path": k, "how": "masked in stored copies"})
    for side, ref in (("input", integ.validation.input_schema), ("output", integ.validation.output_schema)):
        if ref and _schema_mentions(ref.content, term):
            found["schemas"].append({"integration": iid, "how": f"{side} schema ({ref.type})", "name": ref.name})
    return found


# ------------------------------------------------------------------ where used
def where_used(term: str, exclude: str | None = None) -> dict:
    """Where a field is used. A business term from the glossary (item 44) searches all of its field names."""
    term = (term or "").strip()
    if not term:
        raise ValueError("Give a field name or path")
    from . import glossary
    g = glossary.lookup(term)
    if g and g["fields"]:
        return _merge([_where_used(f, exclude) for f in g["fields"]], term,
                      {"term": g["term"], "definition": g["definition"], "fields": g["fields"], "searched": "term"})
    out = _where_used(term, exclude)
    hit = glossary.term_for(term)
    if hit:
        t = glossary.lookup(hit["term"]) or {}
        out["glossary"] = {"term": hit["term"], "definition": hit["definition"], "fields": t.get("fields", []),
                           "searched": "field"}
    return out


def _merge(parts: list[dict], term: str, gloss: dict) -> dict:
    details: dict[str, list] = {k: [] for k, _ in CATEGORIES}
    integrations: set[str] = set()
    for p in parts:
        integrations |= set(p["integrations"])
        for k, v in p["details"].items():
            for item in v:
                if item not in details[k]:
                    details[k].append(item)
    counts = {k: len(v) for k, v in details.items()}
    return {"term": term, "integrations": sorted(integrations), "counts": counts, "labels": dict(CATEGORIES),
            "details": details, "summary": _summary(counts), "glossary": gloss}


def _where_used(term: str, exclude: str | None = None) -> dict:
    result: dict[str, list[dict]] = {k: [] for k, _ in CATEGORIES}
    touched: set[str] = set()
    templates_hit: set[str] = set()
    integs = [i for i, _, err in registry.all() if not err and i]
    for integ in integs:
        if integ.id == exclude:
            continue
        found = _uses_in(integ, term)
        if any(found.values()):
            touched.add(integ.id)
            if integ.template:
                templates_hit.add(integ.id)
        for k, v in found.items():
            result[k].extend(v)
    # partner integrations: integrations whose use comes from (or sits on) a partner template
    for integ in integs:
        if integ.extends and (integ.id in touched or integ.extends in templates_hit):
            result["partner_integrations"].append({"integration": integ.id, "template": integ.extends,
                                                   "name": integ.name})
            touched.add(integ.id)
    leaf = _leaf(term)
    with SessionLocal() as db:
        for t in db.scalars(select(ReferenceTable).where(ReferenceTable.status == "active")).all():
            cols = [c for c in (t.columns or []) if str(c).lower() == leaf]
            if cols:
                result["reference_tables"].append({"table": t.name, "version": t.version, "column": cols[0]})
        for e in db.scalars(select(FormatEntry).where(FormatEntry.status == "active")).all():
            hits = [f.get("path") for f in (e.fields or []) if isinstance(f, dict) and matches(f.get("path"), term)]
            if hits:
                result["format_directory"].append({"entry": e.id, "title": e.title, "standard": e.standard,
                                                   "message_type": e.message_type, "version": e.version,
                                                   "paths": hits[:5], "count": len(hits)})
        if touched:
            for s in db.scalars(select(Spec).where(Spec.integration_id.in_(sorted(touched)),
                                                   Spec.status == "signed_off")).all():
                result["signed_specs"].append({"spec": s.id, "integration": s.integration_id, "version": s.version})
    counts = {k: len(v) for k, v in result.items()}
    return {"term": term, "integrations": sorted(touched), "counts": counts,
            "labels": dict(CATEGORIES), "details": result,
            "summary": _summary(counts)}


def _summary(counts: dict) -> list[str]:
    return [f"{label.lower()}: {n}" for k, label in CATEGORIES if (n := counts.get(k))]


# ------------------------------------------------------------------ impact of a proposed change
def _parse(text: str | None):
    if not text:
        return None
    try:
        return Registry.parse_text(text)
    except ConfigError:
        return None


def _rules_by_target(integ) -> dict[str, dict]:
    return {r.get("to"): r for r in ((integ.mapping or {}).get("fields") or []) if r.get("to")} if integ else {}


def _reads(integ) -> set[str]:
    return {norm(u["path"]) for u in rule_uses(integ.mapping if integ else None) if u["side"] == "read"}


def change_impact(integration_id: str, action: str, before_text: str | None, after_text: str | None) -> dict:
    before = _parse(before_text) if before_text else None
    after = _parse(after_text) if action != "delete" else None
    b_rules, a_rules = _rules_by_target(before), _rules_by_target(after)
    removed = [t for t in b_rules if t not in a_rules]
    added = [t for t in a_rules if t not in b_rules]
    changed = [t for t in a_rules if t in b_rules and a_rules[t] != b_rules[t]]
    renamed = []
    for t in list(removed):        # same source rule, new target name = a rename
        twin = next((a for a in added if {k: v for k, v in a_rules[a].items() if k != "to"}
                     == {k: v for k, v in b_rules[t].items() if k != "to"}), None)
        if twin:
            renamed.append({"from": t, "to": twin})
            removed.remove(t)
            added.remove(twin)
    reads_before, reads_after = _reads(before), _reads(after)
    fields = {"removed": removed, "renamed": renamed, "added": added, "changed": changed,
              "no_longer_read": sorted(reads_before - reads_after), "newly_read": sorted(reads_after - reads_before)}

    breaks: list[dict] = []
    integs = {i.id: i for i, _, err in registry.all() if not err and i}
    gone = removed + [r["from"] for r in renamed]
    # Routed integrations receive this integration's INPUT (not its mapped output), so mapping changes
    # don't reach them; a change to the source format or the split does.
    routes_to = [r.to for r in (before.routing.routes if before and before.routing else [])]
    if before and after and routes_to:
        b_split = before.routing.split if before.routing else None
        a_split = after.routing.split if after.routing else None
        if before.source != after.source or b_split != a_split:
            what = "source format" if before.source != after.source else f"split ({b_split} -> {a_split})"
            for rid in routes_to:
                if rid in integs:
                    breaks.append({"kind": "routed_input", "integration": rid,
                                   "text": f"{rid} receives this integration's input as routed; the {what} "
                                           f"changes, so check {rid}'s mapping"})
    # the changed integration itself still refers to a field it no longer writes
    # (output rules run on the output; masked names match the keys of the stored output)
    if after:
        for g in gone:
            own = _uses_in(after, g)
            for u in own["validation"]:
                if u["side"] == "write":
                    breaks.append({"kind": "own_rule", "path": g, "text": f"its own {u['how']} still checks {u['path']}"})
            for u in own["masking"]:
                breaks.append({"kind": "own_mask", "path": g,
                               "text": f"{u['path']} is listed in mask_fields but is no longer written, so the new "
                                       f"name is stored unmasked"})
    # the target schema still expects a removed field
    if after and after.validation.output_schema:
        for g in gone:
            if _schema_mentions(after.validation.output_schema.content, g):
                breaks.append({"kind": "schema", "path": g,
                               "text": f"the output schema still describes {g}; output validation may fail"})
    # templates: every partner inherits the change
    partners = [i.id for i in integs.values() if i.extends == integration_id]
    if (before and before.template) or partners:
        if action == "delete":
            for p in partners:
                breaks.append({"kind": "partner", "integration": p,
                               "text": f"partner {p} extends this template and can't load without it"})
    # deleting an integration other integrations route to
    if action == "delete":
        for i in integs.values():
            for r in (i.routing.routes if i.routing else []):
                if r.to == integration_id:
                    breaks.append({"kind": "route", "integration": i.id,
                                   "text": f"{i.id} routes messages to this integration"})
    # other places that use the fields this change removes or renames
    elsewhere = {}
    for g in gone + [c for c in changed]:
        w = where_used(g.split(".")[-1], exclude=integration_id)
        if any(w["counts"].values()):
            elsewhere[g] = {"counts": w["counts"], "summary": w["summary"], "integrations": w["integrations"]}
    from .specs import signed_spec_for
    signed_before = signed_spec_for(before_text) is not None if before_text else False
    return {"integration": integration_id, "action": action, "fields": fields, "breaks": breaks,
            "partners_affected": partners, "routes_to": routes_to, "elsewhere": elsewhere,
            "spec_needs_resign": signed_before and action != "delete",
            "risk": "high" if breaks else ("medium" if partners or elsewhere or removed or renamed else "low")}
