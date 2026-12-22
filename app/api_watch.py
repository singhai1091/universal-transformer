"""Watch the partner's published API definition (roadmap item 39).

An integration that calls or polls an API names the partner's OpenAPI or WSDL definition:

    api_definition:
      url: https://api.partner.example.com/openapi.json # approved with the integration (maker-checker)
      operation: POST /orders                            # or a WSDL operation name; none: every operation
      secret: PARTNER_API_TOKEN                          # optional: name of the secret with a token

Every night (with the compliance check and schema drift) and on demand, Parley fetches it and compares it, field by
field, with the version the integration was built on (the baseline: the first one fetched or uploaded, or the one
accepted last). Each change opens a schema-drift finding of kind "api" before any message fails: a field removed,
now mandatory, shorter, another type, codes no longer allowed, or an operation gone. A change in a field the mapping
reads or writes is marked "high". A removed field with a look-alike added one gets a suggested replacement, and
Propose fix turns it into a normal change request, tested on recent messages before anyone approves it. Installations
without internet access upload the definition instead (no url). Parley never follows $ref outside the file.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone

import httpx
import yaml
from fastapi import HTTPException
from lxml import etree
from sqlalchemy import select

from . import audit, secret_store
from .db import ApiDefinitionCopy, DriftFinding, SessionLocal
from .registry import registry

log = logging.getLogger("parley.api_watch")
MAX_BYTES = 5_000_000
TIMEOUT = 30.0
METHODS = ("get", "put", "post", "patch", "delete")
WSDL = "http://schemas.xmlsoap.org/wsdl/"
XS = "http://www.w3.org/2001/XMLSchema"


class DefinitionError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------------------------------------ reading
def _openapi(doc: dict) -> dict[str, dict]:
    from .schema_import import SchemaError, jsonschema_fields
    defs = {**((doc.get("components") or {}).get("schemas") or {}), **(doc.get("definitions") or {})}

    def fields(schema) -> list[dict]:
        if not schema:
            return []
        try:
            return jsonschema_fields(json.dumps({**schema, "definitions": defs}))["fields"]
        except SchemaError as e:
            if "no fields" in str(e):
                return []
            raise DefinitionError(str(e)) from e

    def json_schema(content: dict | None):
        content = content or {}
        for ctype in ("application/json", "application/*+json", "*/*"):
            if ctype in content:
                return content[ctype].get("schema")
        return next((v.get("schema") for k, v in content.items() if "json" in k), None)

    ops = {}
    for path, item in (doc.get("paths") or {}).items():
        for method in METHODS:
            op = (item or {}).get(method)
            if not isinstance(op, dict):
                continue
            params = [*(item.get("parameters") or []), *(op.get("parameters") or [])]
            req = json_schema((op.get("requestBody") or {}).get("content"))             # OpenAPI 3
            if req is None:                                                              # Swagger 2: body parameter
                req = next((p.get("schema") for p in params if isinstance(p, dict) and p.get("in") == "body"), None)
            res = None
            for code, r in sorted((op.get("responses") or {}).items(), key=lambda kv: str(kv[0])):
                if str(code).startswith("2") and isinstance(r, dict):
                    res = json_schema(r.get("content")) or r.get("schema")
                    break
            q = [{"path": f"{p['in']}.{p['name']}", "type": "text", "mandatory": bool(p.get("required"))}
                 for p in params if isinstance(p, dict) and p.get("in") in ("query", "header", "path") and p.get("name")]
            ops[f"{method.upper()} {path}"] = {"request": q + fields(req), "response": fields(res)}
    if not ops:
        raise DefinitionError("The OpenAPI definition has no operations under paths")
    return ops


def _wsdl(root) -> dict[str, dict]:
    from .schema_import import SchemaError, xsd_fields
    schemas = root.findall(f"{{{WSDL}}}types/{{{XS}}}schema")
    if not schemas:
        raise DefinitionError("The WSDL has no types (xs:schema)")
    texts = [etree.tostring(s) for s in schemas]
    messages = {m.get("name"): [p.get("element") for p in m.findall(f"{{{WSDL}}}part") if p.get("element")]
                for m in root.findall(f"{{{WSDL}}}message")}

    def fields(qname: str | None) -> list[dict]:
        if not qname:
            return []
        name = qname.split(":")[-1]
        for t in texts:
            try:
                return xsd_fields(t, name)["fields"]
            except SchemaError:
                continue
        return []

    ops = {}
    for pt in root.findall(f"{{{WSDL}}}portType"):
        for op in pt.findall(f"{{{WSDL}}}operation"):
            io = {}
            for side, tag in (("request", "input"), ("response", "output")):
                el = op.find(f"{{{WSDL}}}{tag}")
                msg = (el.get("message") or "").split(":")[-1] if el is not None else ""
                io[side] = [f for part in messages.get(msg, []) for f in fields(part)]
            ops[op.get("name")] = io
    if not ops:
        raise DefinitionError("The WSDL has no operations (portType)")
    return ops


def read(text: str) -> tuple[str, dict[str, dict]]:
    """('openapi' | 'wsdl', {operation: {request: [fields], response: [fields]}})."""
    head = text.lstrip()[:200]
    if head.startswith("<"):
        try:
            root = etree.fromstring(text.encode("utf-8"),
                                    etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True))
        except etree.XMLSyntaxError as e:
            raise DefinitionError(f"Not a valid WSDL file: {e}") from e
        if etree.QName(root).localname != "definitions":
            raise DefinitionError("Not a WSDL 1.1 file: the root element must be wsdl:definitions")
        return "wsdl", _wsdl(root)
    try:
        doc = json.loads(text) if head.startswith("{") else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as e:
        raise DefinitionError(f"Not valid JSON or YAML: {e}") from e
    if not isinstance(doc, dict) or not (doc.get("openapi") or doc.get("swagger")):
        raise DefinitionError("Not an OpenAPI definition: it needs an openapi or swagger version")
    return "openapi", _openapi(doc)


# ------------------------------------------------------------------------------------------------ comparing
def _mapping_paths(integ) -> set[str]:
    out = set()
    for r in ((integ.mapping or {}).get("fields") or []):
        if not isinstance(r, dict):
            continue
        for k in ("from", "to"):
            v = r.get(k)
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, str):
                    out.add(x)
                elif isinstance(x, dict) and isinstance(x.get("from"), str):
                    out.add(x["from"])
    return out


def compare(integ, old: dict[str, dict], new: dict[str, dict]) -> list[dict]:
    """The changes from the baseline to the latest definition, for the watched operation(s)."""
    from .drift import _suggest, _touches, version_diff
    watch = (integ.api_definition.operation or "").strip() if integ.api_definition else ""
    names = [watch] if watch else sorted(set(old) | set(new))
    used = _mapping_paths(integ)
    out = []
    for name in names:
        o, n = old.get(name), new.get(name)
        if o is None and n is None:
            out.append({"operation": name, "side": "-", "path": "", "change": "missing",
                        "detail": "the operation isn't in the definition", "risk": "high"})
            continue
        if n is None:
            out.append({"operation": name, "side": "-", "path": "", "change": "removed",
                        "detail": "the operation was removed", "risk": "high"})
            continue
        if o is None:
            out.append({"operation": name, "side": "-", "path": "", "change": "added",
                        "detail": "a new operation", "risk": "low"})
            continue
        for side in ("request", "response"):
            diff = version_diff(o[side], n[side])
            added = [d["path"] for d in diff if d["change"] == "added"]
            for d in diff:
                touches = _touches(d["path"], used)
                breaking = d["change"] == "removed" or (d["change"] == "added" and d["mandatory"] and side == "request") \
                    or (d["change"] == "changed" and any(w in d["detail"] for w in ("now mandatory", "shorter", "type",
                                                                                    "codes no longer")))
                risk = "high" if breaking and (touches or side == "request") else "check" if breaking or touches \
                    else "low"
                row = {"operation": name, "side": side, "path": d["path"], "change": d["change"],
                       "detail": d["detail"], "risk": risk, "read_by_mapping": touches}
                if d["change"] == "removed":
                    row["suggestion"] = _suggest(d["path"], added)
                out.append(row)
    return out


# ------------------------------------------------------------------------------------------------ storing
def _copy(db, iid: str, role: str):
    return db.get(ApiDefinitionCopy, (iid, role))


def _store(db, iid: str, role: str, text: str, kind: str, source: str, user: str | None) -> None:
    row = _copy(db, iid, role) or ApiDefinitionCopy(integration_id=iid, role=role)
    row.content, row.sha256, row.kind, row.source = text, hashlib.sha256(text.encode()).hexdigest(), kind, source
    row.fetched_at, row.fetched_by = _now(), user
    db.merge(row)


def fetch(integ) -> str:
    a = integ.api_definition
    headers = {"Accept": "application/json, application/yaml, application/xml;q=0.9, */*;q=0.5"}
    if a.secret:
        token = secret_store.get(a.secret)
        if token is None:
            raise DefinitionError(f"The secret {a.secret} isn't set")
        headers[a.header] = f"Bearer {token}" if a.header.lower() == "authorization" else token
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as c, c.stream("GET", a.url, headers=headers) as r:
            if r.status_code != 200:
                raise DefinitionError(f"{a.url} answered {r.status_code}")
            body = b""
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise DefinitionError(f"The definition is larger than {MAX_BYTES // 1_000_000} MB")
    except httpx.HTTPError as e:
        raise DefinitionError(f"{a.url} could not be read: {type(e).__name__}") from e
    return body.decode("utf-8-sig", errors="replace")


def take(iid: str, text: str, source: str, user: str | None) -> dict:
    """A new copy of the definition (fetched or uploaded): stored as the latest, as the baseline if there is none
    yet, and compared; findings are opened, refreshed or resolved."""
    integ = registry.get(iid)
    if integ is None:
        raise HTTPException(404, "Integration not found")
    if not integ.api_definition:
        raise HTTPException(409, "The integration has no api_definition: add it to its configuration first")
    kind, new = read(text)
    with SessionLocal() as db:
        base = _copy(db, iid, "baseline")
        first = base is None
        _store(db, iid, "latest", text, kind, source, user)
        if first:
            _store(db, iid, "baseline", text, kind, source, user)
        db.commit()
        base_text = text if first else base.content
    changes = [] if first else compare(integ, read(base_text)[1], new)
    if integ.api_definition.operation and integ.api_definition.operation not in new and first:
        changes = compare(integ, new, new)            # the watched operation isn't there at all: say so at once
    opened, resolved = _findings(iid, changes)
    out = {"integration": iid, "kind": kind, "operations": len(new), "baseline": "set now" if first else "kept",
           "changes": len(changes), "new": opened, "resolved": resolved}
    audit.record(user or "system", "api_definition.checked", iid, {k: v for k, v in out.items() if k != "integration"})
    return out


def _key(c: dict) -> str:
    return f"{c['operation']} · {c['side']} · {c['path']}" if c["path"] else f"{c['operation']}"


def _findings(iid: str, changes: list[dict]) -> tuple[int, int]:
    from .drift import _alert
    now = _now()
    relevant = [c for c in changes if c["risk"] != "low"]
    with SessionLocal() as db:
        rows = {f.path: f for f in db.scalars(select(DriftFinding).where(
            DriftFinding.integration_id == iid, DriftFinding.kind == "api",
            DriftFinding.status.in_(["open", "dismissed"]))).all()}
        seen, opened = set(), []
        for c in relevant:
            k = _key(c)[:400]
            seen.add(k)
            if k in rows:
                rows[k].detail, rows[k].last_seen = c, now
            else:
                f = DriftFinding(integration_id=iid, kind="api", path=k, detail=c, first_seen=now, last_seen=now)
                db.add(f)
                opened.append(f)
        resolved = 0
        for k, f in rows.items():
            if k not in seen and f.status == "open":
                f.status, f.decided_at, f.note = "resolved", now, "The definition no longer differs"
                resolved += 1
        db.commit()
        new_list = [{"integration": iid, "kind": "api", "path": f.path, "id": f.id} for f in opened]
    for f in new_list:
        audit.record("system", "drift.detected", iid, {"finding": f["id"], "kind": "api", "field": f["path"]})
    if new_list:
        _alert(new_list)
    return len(new_list), resolved


# ------------------------------------------------------------------------------------------------ actions
def check(iid: str, user: str | None = None) -> dict:
    integ = registry.get(iid)
    if integ is None or not integ.api_definition:
        raise HTTPException(404, "No integration with an api_definition by that id")
    if not integ.api_definition.url:
        raise HTTPException(409, "This definition is uploaded by hand (no url): upload the new version")
    try:
        return take(iid, fetch(integ), "url", user)
    except DefinitionError as e:
        audit.record(user or "system", "api_definition.failed", iid, {"error": str(e)})
        raise HTTPException(422, str(e)) from e


def check_all(user: str | None = None) -> dict:
    done, failed = [], []
    for integ, _p, err in registry.all():
        if integ is None or err or not integ.api_definition or not integ.api_definition.url:
            continue
        try:
            done.append(take(integ.id, fetch(integ), "url", user))
        except (DefinitionError, HTTPException) as e:
            failed.append({"integration": integ.id, "error": getattr(e, "detail", None) or str(e)})
            audit.record(user or "system", "api_definition.failed", integ.id, {"error": failed[-1]["error"]})
        except Exception as e:  # noqa: BLE001
            log.exception("api definition of %s", integ.id)
            failed.append({"integration": integ.id, "error": type(e).__name__})
    return {"checked": len(done), "failed": failed, "new": sum(d["new"] for d in done),
            "resolved": sum(d["resolved"] for d in done)}


def upload(iid: str, text: str, user: str) -> dict:
    if not text.strip():
        raise HTTPException(422, "The file is empty")
    if len(text.encode()) > MAX_BYTES:
        raise HTTPException(413, f"The definition is larger than {MAX_BYTES // 1_000_000} MB")
    try:
        return take(iid, text, "upload", user)
    except DefinitionError as e:
        raise HTTPException(422, str(e)) from e


def accept(iid: str, note: str | None, user: str, ip: str | None = None) -> dict:
    """The latest definition becomes the one the integration is built on (after its fix was approved, or when the
    changes don't matter to it): the open findings are resolved."""
    if not (note or "").strip():
        raise HTTPException(422, "Say why the new definition is accepted (recorded in the audit log)")
    now = _now()
    with SessionLocal() as db:
        latest = _copy(db, iid, "latest")
        if latest is None:
            raise HTTPException(404, "No definition was fetched or uploaded for this integration")
        _store(db, iid, "baseline", latest.content, latest.kind, latest.source, user)
        n = 0
        for f in db.scalars(select(DriftFinding).where(DriftFinding.integration_id == iid, DriftFinding.kind == "api",
                                                       DriftFinding.status.in_(["open", "dismissed"]))).all():
            f.status, f.decided_by, f.decided_at, f.note = "resolved", user, now, f"New definition accepted: {note.strip()}"
            n += 1
        db.commit()
        sha = latest.sha256
    audit.record(user, "api_definition.accepted", iid, {"sha256": sha, "resolved": n, "note": note.strip()}, ip)
    return {"integration": iid, "resolved": n, "sha256": sha}


def status() -> list[dict]:
    """Every integration with an api_definition: where it comes from, the baseline and latest copies."""
    out = []
    with SessionLocal() as db:
        copies = {(c.integration_id, c.role): c for c in db.scalars(select(ApiDefinitionCopy)).all()}
        open_n = {}
        for f in db.scalars(select(DriftFinding).where(DriftFinding.kind == "api", DriftFinding.status == "open")):
            open_n[f.integration_id] = open_n.get(f.integration_id, 0) + 1
    for integ, _p, err in registry.all():
        if integ is None or err or not integ.api_definition:
            continue
        b, l_ = copies.get((integ.id, "baseline")), copies.get((integ.id, "latest"))
        out.append({"integration": integ.id, "url": integ.api_definition.url,
                    "operation": integ.api_definition.operation,
                    "baseline": {"sha256": b.sha256, "at": b.fetched_at.isoformat(), "by": b.fetched_by} if b else None,
                    "latest": {"sha256": l_.sha256, "at": l_.fetched_at.isoformat(), "source": l_.source} if l_ else None,
                    "differs": bool(b and l_ and b.sha256 != l_.sha256), "open_findings": open_n.get(integ.id, 0)})
    return out
