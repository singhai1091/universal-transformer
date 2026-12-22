"""Content-based routing and one-to-many delivery (roadmap item 18).

    id: stock-updates
    source: {format: csv}
    routing:
      split: rows[*]                 # optional: each row becomes its own message (header kept)
      mode: all                      # all matching routes (one-to-many), or first
      on_no_route: reject            # a message no route takes fails visibly instead of disappearing
      routes:
        - {to: stock-shopee, when: "{rows[0].channel} in ('shopee', 'all')"}
        - {to: stock-lazada, when: "{rows[0].channel} in ('lazada', 'all')"}
        - {to: stock-wms}            # no condition: always

Each route hands the message AS RECEIVED (this integration's input, one item at a time when split; not
this integration's mapped output) to another integration, which applies its own mapping, validation,
delivery, retries and repair. Route conditions are tested on the input too. The routed messages are linked to this one (parent) and share its correlation id. An
integration with routing and no mapping or delivery of its own is a pure router.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any

from .schemas import Integration
from .transform import formats
from .transform.mapping import MappingError, keep_if, resolve, tokenize

MAX_DEPTH = 5


class RoutingError(ValueError):
    pass


@dataclass
class RouteResult:
    route: str
    integration: str
    item: int | None
    message_id: str | None = None
    ok: bool = False
    status: int = 0
    detail: str = ""


@dataclass
class RoutingOutcome:
    results: list[RouteResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    def summary(self) -> str:
        return json.dumps({"routed": [r.__dict__ for r in self.results]}, indent=2)


def units(tree: Any, split: str | None) -> list[tuple[int | None, Any]]:
    """The message, or one copy per item of the split list (other fields kept as header)."""
    if not split:
        return [(None, tree)]
    toks = tokenize(split)
    if toks[-1] != "*" or toks.count("*") != 1 or len(toks) < 2 or not isinstance(toks[-2], str):
        raise RoutingError(f"routing.split '{split}' must end with one [*], e.g. orders[*] or rows[*]")
    items = [v for _, v in resolve(tree, toks)]
    out = []
    for i, item in enumerate(items):
        t = copy.deepcopy(tree)
        parents = [p for _, p in resolve(t, toks[:-2])] if len(toks) > 2 else [t]
        parent = parents[0] if parents else None
        if not isinstance(parent, dict):
            raise RoutingError(f"routing.split '{split}': cannot find the list")
        parent[toks[-2]] = [item]
        out.append((i, t))
    return out


def route(integ: Integration, raw: str | bytes, *, parent_id: str, correlation_id: str, headers: dict,
          user: str | None, depth: int) -> RoutingOutcome:
    from .pipeline import process
    from .registry import registry
    r = integ.routing
    if depth >= MAX_DEPTH:
        raise RoutingError(f"Routing deeper than {MAX_DEPTH} levels (check for a loop between integrations)")
    try:
        tree = formats.parse(raw, integ.source.format, integ.source.options)
    except formats.FormatError as e:
        raise RoutingError(f"parse: {e}") from e
    out = RoutingOutcome()
    for idx, unit in units(tree, r.split):
        taken = False
        for rt in r.routes:
            try:
                if rt.when and not keep_if(unit, rt.when):
                    continue
            except MappingError as e:
                raise RoutingError(f"route to {rt.to}: {e}") from e
            taken = True
            res = RouteResult(route=rt.name or rt.to, integration=rt.to, item=idx)
            out.results.append(res)
            child = registry.get(rt.to)
            if child is None or not child.enabled or child.template:
                res.detail = f"integration '{rt.to}' not found, disabled or a template"
                if r.mode == "first":
                    break
                continue
            if r.split or child.source.format != integ.source.format:
                if child.source.format in formats.BINARY:
                    raise RoutingError(f"cannot hand items to '{rt.to}': its source format is {child.source.format}")
                payload = formats.serialize(unit, child.source.format, child.source.options)
            else:
                payload = raw
            o = process(child, payload, headers=headers, channel="route", parent_id=parent_id, user=user,
                        correlation_id=correlation_id, _depth=depth + 1)
            res.message_id, res.ok, res.status = o.message_id, o.ok, o.http_status
            res.detail = "" if o.ok else (o.body or "")[:300]
            if r.mode == "first":
                break
        if not taken:
            res = RouteResult(route="(none)", integration="", item=idx)
            if r.on_no_route == "ignore":
                res.ok, res.detail = True, "no route matched; ignored"
            else:
                res.detail = "no route matched"
            out.results.append(res)
    if any(not x.ok for x in out.results):         # a route gave up: undo the delivered ones that ask (item 18)
        from . import compensation
        compensation.check_parent(parent_id)
    return out
