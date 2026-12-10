"""Bulk partner onboarding (roadmap item 21): one template + a partner list -> one change request each.

The list is a CSV or Excel file with a header row:
    id, name                     required: the new integration's id and name
    description, enabled         optional
    outbound.url, inbound.auth.type, ...  any config setting, by its dotted path
    any other column             becomes a partner parameter ($params.<column> in the template's mapping)

Every partner goes through normal maker-checker approval; nothing goes live from the upload itself.
"""
from __future__ import annotations

import re

import yaml
from fastapi import HTTPException

from . import changes as changes_mod
from .registry import ConfigError, Registry, registry
from .templates import set_path
from .transform import formats

ID = re.compile(r"^[a-zA-Z0-9_\-]{2,64}$")
CONFIG_ROOTS = {"inbound", "outbound", "source", "target", "retry", "retention", "validation", "duplicates",
                "description", "enabled", "tenant", "store_payloads", "mask_fields", "require_repair_approval"}
MAX_PARTNERS = 1000


def _value(v):
    if isinstance(v, str):
        t = v.strip()
        if t.lower() in ("true", "false"):
            return t.lower() == "true"
        return t
    return v


def rows_from_upload(filename: str, data: bytes) -> list[dict]:
    fmt = "xlsx" if filename.lower().endswith((".xlsx", ".xlsm")) else "csv"
    try:
        if fmt == "csv":
            text = data.decode("utf-8-sig")
            delim = ";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ","
            tree = formats.parse(text, "csv", {"delimiter": delim})
        else:
            tree = formats.parse(data, "xlsx", {})
    except (formats.FormatError, UnicodeDecodeError) as e:
        raise HTTPException(422, f"Could not read {filename}: {e}") from e
    rows = tree.get("rows") or []
    if not rows:
        raise HTTPException(422, "The partner list has no rows under its header line")
    if len(rows) > MAX_PARTNERS:
        raise HTTPException(422, f"At most {MAX_PARTNERS} partners per upload")
    return rows


def build_config(template_id: str, row: dict) -> str:
    cfg: dict = {"id": str(row.get("id", "")).strip(), "name": str(row.get("name", "")).strip(),
                 "extends": template_id}
    params: dict = {}
    for col, v in row.items():
        col = str(col).strip()
        if col in ("id", "name") or v in (None, ""):
            continue
        if col.startswith("params."):
            params[col[7:]] = _value(v)
        elif col.split(".")[0] in CONFIG_ROOTS:
            set_path(cfg, col, _value(v))
        else:
            params[col] = _value(v)
    if params:
        cfg["params"] = params
    head = f"# Partner {cfg['id']}: created from template {template_id} by bulk onboarding\n"
    return head + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)


def onboard(template_id: str, filename: str, data: bytes, maker: str, comment: str | None,
            dry_run: bool = False) -> dict:
    base = registry.get(template_id)
    if base is None:
        raise HTTPException(404, f"Template '{template_id}' not found")
    if not base.template:
        raise HTTPException(422, f"'{template_id}' is not marked as a template (template: true)")
    results, seen = [], set()
    for n, row in enumerate(rows_from_upload(filename, data), start=2):
        pid = str(row.get("id", "")).strip()
        res = {"row": n, "id": pid, "ok": False}
        results.append(res)
        if not ID.match(pid) or not str(row.get("name", "")).strip():
            res["error"] = "id (2-64 letters, digits, - or _) and name are required"
            continue
        if pid in seen:
            res["error"] = "id repeated in the list"
            continue
        seen.add(pid)
        if registry.path_for(pid):
            res["error"] = "an integration with this id already exists"
            continue
        try:
            text = build_config(template_id, row)
            Registry.parse_text(text)              # the merged config must be valid
        except (ConfigError, ValueError) as e:
            res["error"] = str(e)[:400]
            continue
        res["config"] = text
        if dry_run:
            res["ok"] = True
            continue
        try:
            cr = changes_mod.propose(pid, "create", text, maker, comment or f"Bulk onboarding from {template_id}")
            res.update(ok=True, change_id=cr.id)
        except HTTPException as e:
            res["error"] = str(e.detail)
    ok = sum(1 for r in results if r["ok"])
    return {"template": template_id, "dry_run": dry_run, "partners": len(results), "ok": ok,
            "failed": len(results) - ok, "results": results}
