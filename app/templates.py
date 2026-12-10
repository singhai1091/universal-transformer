"""Partner templates (roadmap item 21): one base integration, small per-partner differences.

    # retailer-orders-base.yaml               # the template
    id: retailer-orders-base
    template: true
    ...mapping with {from: $params.buyer_code, to: Order.Buyer}...

    # retailer-acme.yaml                      # one partner
    id: retailer-acme
    name: ACME orders
    extends: retailer-orders-base
    params: {buyer_code: ACME01}
    outbound: {url: https://acme.example/orders}
    mapping:
      fields:
        - {from: po_ref, to: Order.Ref, transform: upper}   # replaces the template's rule for Order.Ref
      remove_fields: [Order.Notes]                          # drops the template's rule for Order.Notes

Objects merge key by key (the partner's value wins); lists are replaced, except mapping.fields, which
merge by their target (`to`). A template can itself extend another template (up to 5 levels).
"""
from __future__ import annotations

import copy
from typing import Any

MAX_DEPTH = 5


def merge(base: dict, child: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in child.items():
        if k == "mapping" and isinstance(v, dict) and isinstance(out.get("mapping"), dict):
            out["mapping"] = merge_mapping(out["mapping"], v)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v) if k != "mapping" else v
        else:
            out[k] = copy.deepcopy(v)
    return out


def finish(cfg: dict) -> dict:
    """After merging: drop what a partner config doesn't inherit or keep."""
    if isinstance(cfg.get("mapping"), dict):
        cfg["mapping"].pop("remove_fields", None)
    return cfg


def merge_mapping(base: dict, child: dict) -> dict:
    out = copy.deepcopy(base)
    fields = list(out.get("fields") or [])
    remove = set(child.get("remove_fields") or [])
    for rule in child.get("fields") or []:
        to = rule.get("to") if isinstance(rule, dict) else None
        pos = next((i for i, r in enumerate(fields) if isinstance(r, dict) and r.get("to") == to), None)
        if pos is None:
            fields.append(copy.deepcopy(rule))
        else:
            fields[pos] = copy.deepcopy(rule)
    out["fields"] = [r for r in fields if not (isinstance(r, dict) and r.get("to") in remove)]
    for k, v in child.items():
        if k in ("fields", "remove_fields"):
            continue
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def set_path(cfg: dict, dotted: str, value: Any) -> None:
    """outbound.url = https://...  ->  cfg["outbound"]["url"] (used by bulk onboarding)."""
    node = cfg
    parts = dotted.split(".")
    for p in parts[:-1]:
        node = node.setdefault(p, {})
        if not isinstance(node, dict):
            raise ValueError(f"'{dotted}': {p} is not an object")
    node[parts[-1]] = value
