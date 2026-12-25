"""Declarative mapping between canonical trees.

Paths use dots, `[n]` for an index and `[*]` for "every element":
    batch.payments[*].amount   ->   Document.PmtInf.CdtTrfTxInf[*].Amt.InstdAmt

Mapping config (all keys optional):

    mapping:
      mode: explicit | passthrough   # explicit = only mapped fields; passthrough = copy all, then apply rules
      rename:                        # rename tags/keys anywhere in the tree (no code change needed)
        customerName: SoldToParty
      drop: [internalNotes, "@debug"]
      fields:
        - from: batch.id
          to: Document.GrpHdr.MsgId
        - from: batch.payments[*].amount
          to: Document.PmtInf.CdtTrfTxInf[*].Amt.InstdAmt.#text
          transform: "fixed:2"
        - to: Document.PmtInf.PmtMtd
          value: TRF                  # constant
        - from: batch.payments[*].purpose
          to: Document.PmtInf.CdtTrfTxInf[*].Purp.Cd
          default: OTHR
          lookup: {salary: SALA, supplier: SUPP}  # value translation table
        - from: stmt.line                 # 'prepare' runs before the lookup, 'transform' after it
          to: Document.Ntry.CdtDbtInd
          prepare: "slice:0:1"
          lookup: {C: CRDT, D: DBIT}
        - from: [a.date, {from: a.ccy, transform: upper}]   # several fields joined into one value
          join: ""
        - from: order.country                 # translate through a maintained reference table
          to: Order.CountryName
          lookup_table: {table: countries, column: name, on_missing: reject}   # reject|default|keep|skip
        - to: items[*].total                  # calculation (see calc.py): exact decimals, rounding, ref()
          calc: "round({items[*].qty} * {items[*].price}, 2)"
"""
from __future__ import annotations

import contextlib
import contextvars
import copy
import re
from datetime import datetime, timezone
from typing import Any, Iterator

_TOKEN = re.compile(r"([^.\[\]]+)|\[(\*|-?\d+)\]")      # [-1]: the last item (reading)


from . import calc, reference
from .errors import MappingError  # noqa: F401  (re-exported: callers use mapping.MappingError)


def tokenize(path: str) -> list[str | int]:
    tokens: list[str | int] = []
    for name, idx in _TOKEN.findall(path):
        if name:
            tokens.append(name)
        elif idx == "*":
            tokens.append("*")
        else:
            tokens.append(int(idx))
    if not tokens:
        raise MappingError(f"Empty path '{path}'")
    return tokens


def resolve(data: Any, tokens: list, _idx: tuple = ()) -> Iterator[tuple[tuple, Any]]:
    """Yield (wildcard_indices, value) for every match of the path."""
    if not tokens:
        yield _idx, data
        return
    head, rest = tokens[0], tokens[1:]
    if head == "*":
        items = data if isinstance(data, list) else ([] if data is None else [data])
        for i, item in enumerate(items):
            yield from resolve(item, rest, _idx + (i,))
    elif isinstance(head, int):
        if isinstance(data, list) and -len(data) <= head < len(data):
            yield from resolve(data[head], rest, _idx)
        elif head == 0 and data is not None and not isinstance(data, list):
            yield from resolve(data, rest, _idx)  # single XML element treated as 1-item list
    else:
        if isinstance(data, dict) and head in data:
            yield from resolve(data[head], rest, _idx)


_PARAMS: contextvars.ContextVar[dict] = contextvars.ContextVar("parley_params", default={})

# ------------------------------------------------------------------ lineage (roadmap item 24)
# When a trace list is active, every rule records how each target value was produced: the source path and
# value, each transform, lookup, reference-table lookup (table, version, key) and calculation (inputs, result).
_TRACE: contextvars.ContextVar[list | None] = contextvars.ContextVar("parley_trace", default=None)
_CURRENT: contextvars.ContextVar[dict | None] = contextvars.ContextVar("parley_trace_current", default=None)
TRACE_ROOM = 5                                  # entries kept beyond TRACE_LIMIT for the failing step
TRACE_LIMIT = 2000


_ENRICH: contextvars.ContextVar[dict | None] = contextvars.ContextVar("parley_enrich", default=None)


@contextlib.contextmanager
def enrichment():
    """with enrichment() as e: apply_mapping(...)  -> e = {source label: counts} for the message timeline."""
    found: dict = {}
    token = _ENRICH.set(found)
    try:
        yield found
    finally:
        _ENRICH.reset(token)


def _enriched(label: str, kind: str, outcome: str, ms: float | None = None, cached: bool = False,
              version: Any = None) -> None:
    e = _ENRICH.get()
    if e is None:
        return
    s = e.setdefault(label, {"kind": kind, "found": 0, "missing": 0, "error": 0, "calls": 0, "cached": 0, "ms": 0.0})
    s[outcome] = s.get(outcome, 0) + 1
    if kind != "table":
        s["cached" if cached else "calls"] += 1
        s["ms"] += ms or 0.0
    if version is not None:
        s["version"] = version


@contextlib.contextmanager
def tracing():
    """with tracing() as steps: apply_mapping(...)  -> steps holds one entry per target value written."""
    steps: list = []
    token = _TRACE.set(steps)
    try:
        yield steps
    finally:
        _TRACE.reset(token)


def _short(v: Any) -> Any:
    if isinstance(v, (dict, list)):
        t = str(v)
        return t if len(t) <= 200 else t[:197] + "..."
    if isinstance(v, str) and len(v) > 200:
        return v[:197] + "..."
    return v


def _concrete(path: str, idx: tuple) -> str:
    """rows[*].amount with index (2,) -> rows[2].amount"""
    out, i = [], 0
    for part in re.split(r"(\[\*\])", path):
        if part == "[*]":
            out.append(f"[{idx[i]}]" if i < len(idx) else "[*]")
            i += 1
        else:
            out.append(part)
    return "".join(out)


def _transform_steps(value: Any, spec: str | list | None) -> list[dict]:
    steps = []
    for s in spec if isinstance(spec, list) else [spec] if spec else []:
        if value is None:
            break
        value = apply_transform(value, s)
        steps.append({"step": "transform", "how": s, "value": _short(value)})
    return steps


def _calc_inputs(data: Any, expr: str, idx: tuple) -> dict:
    out = {}
    for p in re.findall(r"\{\s*([^{}]+?)\s*\}", expr):
        vals = [(i, v) for i, v in source(data, tokenize(p))]
        pick = next((v for i, v in vals if i == idx[:len(i)] or idx[:len(i)] == i), None) if vals else None
        if pick is None and vals and not any(t == "*" for t in tokenize(p)):
            pick = vals[0][1]
        out[_concrete(p, idx)] = _short(pick if pick is not None or not vals else
                                        [v for _, v in vals][:20])
    return out


@contextlib.contextmanager
def params_scope(params: dict | None):
    """Per-partner values ($params.name) visible to the mapping while it runs."""
    token = _PARAMS.set(dict(params or {}))
    try:
        yield
    finally:
        _PARAMS.reset(token)


def source(data: Any, tokens: list) -> Iterator[tuple[tuple, Any]]:
    """Like resolve(), but `$params.x` reads the integration's params instead of the message."""
    if tokens and tokens[0] == "$params":
        return resolve({"$params": _PARAMS.get()}, tokens)
    return resolve(data, tokens)


def get(data: Any, path: str, default: Any = None) -> Any:
    for _, v in source(data, tokenize(path)):
        return v
    return default


def assign(target: dict, tokens: list, idx: tuple, value: Any) -> None:
    node: Any = target
    idx = list(idx)
    for i, tok in enumerate(tokens):
        last = i == len(tokens) - 1
        nxt = None if last else tokens[i + 1]
        empty = lambda: [] if (nxt == "*" or isinstance(nxt, int)) else {}  # noqa: E731
        if tok == "*" or isinstance(tok, int):
            if isinstance(tok, int) and tok < 0:
                raise MappingError(f"[{tok}] can be read but not written: give the position from the start, e.g. [0]")
            pos = idx.pop(0) if tok == "*" else tok
            if not isinstance(node, list):
                raise MappingError(f"Cannot index non-list at '{tok}'")
            while len(node) <= pos:
                node.append(None)
            if last:
                node[pos] = value
            else:
                if node[pos] is None:
                    node[pos] = empty()
                node = node[pos]
        else:
            if not isinstance(node, dict):
                raise MappingError(f"Cannot set key '{tok}' on non-object")
            if last:
                node[tok] = value
            else:
                if node.get(tok) is None:
                    node[tok] = empty()
                node = node[tok]


# ------------------------------------------------------------ value transforms
def _date(value: Any, spec: str) -> str:
    """date:%Y-%m-%d->%d.%m.%Y; also month names in French, Greek, Thai, Arabic and Chinese (%B, %b), Thai
    Buddhist years (%BY) and digits of any script; output month names in a language with @fr, @el, @th, @ar or
    @zh at the end (date:%Y-%m-%d->%d %B %Y@fr). Roadmap item 57."""
    from ..text import format_date, parse_date
    src, dst = spec.split(":", 1)[1].split("->")
    lang = None
    if re.search(r"@[a-z]{2}$", dst):
        dst, lang = dst[:-3], dst[-2:]
    return format_date(parse_date(value, src), dst, lang)


def _num(v: Any, decimal: str = ".") -> str:
    from ..text import number_text
    return number_text(v, decimal)


TRANSFORMS = {
    "upper": lambda v: str(v).upper(),
    "lower": lambda v: str(v).lower(),
    "trim": lambda v: str(v).strip(),
    "str": lambda v: "" if v is None else str(v),
    "int": lambda v: int(float(_num(v))),
    "float": lambda v: float(_num(v)),
    "digits": lambda v: __import__("app.text", fromlist=["ascii_digits"]).ascii_digits(str(v)),   # ١٢٣ → 123
    "nfc": lambda v: __import__("app.text", fromlist=["nfc"]).nfc(str(v)),
    "bool": lambda v: str(v).strip().lower() in ("1", "true", "yes", "y", "x"),
    "list": lambda v: v if isinstance(v, list) else [v],
    "count": lambda v: len(v) if isinstance(v, list) else 1,
}


def apply_transform(value: Any, spec: str | list | None) -> Any:
    if spec is None or value is None:
        return value
    for s in spec if isinstance(spec, list) else [spec]:
        if value is None:
            break
        if s.startswith("date:"):
            value = _date(value, s)
        elif s.startswith("pad:"):  # pad:10:0  -> left-pad to 10 with "0" (account / branch codes)
            _, width, ch = (s.split(":") + ["0"])[:3]
            value = str(value).rjust(int(width), ch or "0")
        elif s.startswith("fixed:"):  # fixed:2 -> "1250.50" (amounts)
            try:
                value = f"{float(value):.{int(s[6:])}f}"
            except (TypeError, ValueError) as e:
                raise MappingError(f"Transform '{s}' failed on value {value!r}") from e
        elif s.startswith("prefix:"):
            value = s[7:] + str(value)
        elif s.startswith("suffix:"):
            value = str(value) + s[7:]
        elif s.startswith("slice:"):     # slice:6:9 -> characters 6..8 (like Python s[6:9]); slice:9 -> from 9
            a, _, b = s[6:].partition(":")
            value = str(value)[int(a) if a else None:int(b) if b else None]
        elif s.startswith("line:"):      # line:1 -> second line of a multi-line value
            lines = str(value).split("\n")
            n = int(s[5:])
            value = lines[n] if -len(lines) <= n < len(lines) else None
        elif s.startswith("lines:"):     # lines:1: -> lines 1..end joined with a space
            a, _, b = s[6:].partition(":")
            value = " ".join(str(value).split("\n")[int(a) if a else None:int(b) if b else None]) or None
        elif s.startswith("strip:"):     # strip:/ -> remove these characters at both ends
            value = str(value).strip(s[6:] or None)
        elif s.startswith("max:"):       # max:35 -> cut to 35 characters, never parting a letter from its marks;
            from ..text import cut       # max:35:bytes:gbk / max:35:display -> in bytes of an encoding / columns
            bits = s[4:].split(":")
            value = cut(str(value), int(bits[0]), bits[1] if len(bits) > 1 else "characters",
                        bits[2] if len(bits) > 2 else None)
        elif s.startswith("regex:"):     # regex:^/(.*) -> first group (or the whole match); no match -> empty
            m = re.search(s[6:], str(value))
            value = (m.group(1) if m.groups() else m.group(0)) if m else None
        elif s.startswith("now"):        # now / now:%Y-%m-%d -> current UTC time (use with value: x)
            fmt = s[4:] if s.startswith("now:") else "%Y-%m-%dT%H:%M:%S"
            value = datetime.now(timezone.utc).strftime(fmt)
        elif s == "decimal_comma":       # "1250,50", "1.250,50", "1 250,50" -> "1250.50" (any script's digits)
            value = _num(value, ",")
        elif s in ("number", "number:comma"):   # "١٬٢٥٠٫٥٠", "๑,๒๕๐.๕๐", "１２５０" -> "1250.50"; :comma for 1 234,56
            value = _num(value, "," if s.endswith("comma") else ".")
            try:
                float(value)
            except ValueError:
                raise MappingError(f"Transform '{s}': {value!r} is not a number") from None
        elif s.startswith("comma_decimal"):   # 1250.5 -> "1250,50" (comma_decimal:2)
            places = int(s.split(":")[1]) if ":" in s else 2
            try:
                value = f"{float(value):.{places}f}".replace(".", ",")
            except (TypeError, ValueError) as e:
                raise MappingError(f"Transform '{s}' failed on value {value!r}") from e
        elif s in TRANSFORMS:
            try:
                value = TRANSFORMS[s](value)
            except (TypeError, ValueError) as e:
                raise MappingError(f"Transform '{s}' failed on value {value!r}: {e}") from e
        else:
            raise MappingError(f"Unknown transform '{s}'")
    return value


# ------------------------------------------------------------ tree-wide rules
def rename_keys(data: Any, renames: dict[str, str]) -> Any:
    if not renames:
        return data
    if isinstance(data, dict):
        return {renames.get(k, k): rename_keys(v, renames) for k, v in data.items()}
    if isinstance(data, list):
        return [rename_keys(x, renames) for x in data]
    return data


def drop_keys(data: Any, drops: set[str]) -> Any:
    if not drops:
        return data
    if isinstance(data, dict):
        return {k: drop_keys(v, drops) for k, v in data.items() if k not in drops}
    if isinstance(data, list):
        return [drop_keys(x, drops) for x in data]
    return data


def _joined(data: Any, parts: list, sep: str) -> list[tuple[tuple, Any]]:
    """from: [pathA, {from: pathB, transform: x}, {value: "/"}] + join: "" -> one value per repeat index.
    Parts are lined up by their repeat index; a part without [*] is shared by every index."""
    resolved = []
    for p in parts:
        if isinstance(p, dict) and "value" in p:
            resolved.append({(): apply_transform(p["value"], p.get("transform"))})
            continue
        path, tf = (p, None) if isinstance(p, str) else (p.get("from"), p.get("transform"))
        resolved.append({idx: apply_transform(v, tf) for idx, v in source(data, tokenize(path))})
    keys: list[tuple] = []
    for r in resolved:
        for k in r:
            if k and k not in keys:
                keys.append(k)
    out = []
    for k in keys or [()]:
        vals = []
        for r in resolved:
            v = r.get(k, r.get(()))
            if v is None:
                v = next((rv for rk, rv in r.items() if rk and k[:len(rk)] == rk), None)
            if v not in (None, ""):
                vals.append(str(v))
        if vals:
            out.append((k, sep.join(vals)))
    return out


def _table_lookup(value: Any, spec: Any, data: Any) -> tuple[bool, Any]:
    """lookup_table: name | {table, column, on_missing: reject|default|keep|skip, default, as_of}.
    Returns (keep the field?, value)."""
    spec = {"table": spec} if isinstance(spec, str) else dict(spec or {})
    if not spec.get("table"):
        raise MappingError("lookup_table needs a table name")
    table = reference.get(str(spec["table"]))
    as_of = get(data, spec["as_of"]) if spec.get("as_of") else None
    keys = value if isinstance(value, list) and len(table.key) > 1 else [value]
    try:
        out = table.lookup(spec.get("column"), keys, as_of)
        _enriched(f"table {spec['table']}", "table", "found", version=getattr(table, "version", None))
        return True, out
    except reference.LookupMissing as e:
        action = spec.get("on_missing", "default" if "default" in spec else "reject")
        _enriched(f"table {spec['table']}", "table", "missing", version=getattr(table, "version", None))
        if action == "default":
            return True, spec.get("default")
        if action == "keep":
            return True, value
        if action == "skip":
            return False, None
        raise MappingError(str(e)) from None


def _rule_values(data: Any, rule: dict, wild: int = 0) -> list[tuple[tuple, Any]]:
    """Final (index, value) pairs one rule produces: lookups and transforms applied."""
    if "calc" in rule:
        matches = calc.evaluate(data, str(rule["calc"]), wild, source, tokenize)
        if not matches and "default" in rule:
            matches = [((), rule["default"])]
    elif "value" in rule:
        matches = [((), rule["value"])]
    elif isinstance(rule.get("from"), list):
        matches = _joined(data, rule["from"], str(rule.get("join", "")))
    else:
        src = rule.get("from")
        if not src:
            raise MappingError(f"Mapping rule needs 'from', 'value' or 'calc': {rule}")
        matches = list(source(data, tokenize(src)))
        if not matches and "default" in rule:
            matches = [((), rule["default"])]
    if not matches and rule.get("required"):
        raise MappingError(f"Required field '{rule.get('from')}' not found in source")
    lookup, out = rule.get("lookup"), []
    trace = _TRACE.get()
    for idx, value in matches:
        original = value
        steps: list[dict] | None = [] if trace is not None else None
        if steps is not None:                    # if this value fails, the trace keeps the steps so far (item 38)
            _CURRENT.set({"to": _concrete(str(rule.get("to")), idx), "rule_to": rule.get("to"), "steps": steps})
        if steps is not None:
            if "calc" in rule:
                steps.append({"step": "calculation", "how": str(rule["calc"]),
                              "inputs": _calc_inputs(data, str(rule["calc"]), idx), "value": _short(value)})
            elif "value" in rule:
                steps.append({"step": "fixed value", "value": _short(value)})
            elif isinstance(rule.get("from"), list):
                steps.append({"step": "joined", "how": [p if isinstance(p, str) else p.get("from") or p.get("value")
                                                        for p in rule["from"]], "value": _short(value)})
            elif not list(source(data, tokenize(rule["from"]))):
                steps.append({"step": "default", "how": f"{rule['from']} not found", "value": _short(value)})
            else:
                steps.append({"step": "source", "path": _concrete(str(rule["from"]), idx), "value": _short(value)})
        if rule.get("prepare"):                 # transform applied before the lookup
            value = apply_transform(value, rule["prepare"])
            if steps is not None:
                steps.append({"step": "prepare", "how": rule["prepare"], "value": _short(value)})
        if lookup is not None and value is not None:
            before = value
            value = lookup.get(str(value), lookup.get("*", value))
            if steps is not None:
                steps.append({"step": "lookup", "how": f"{before} -> {value}", "value": _short(value)})
        if rule.get("lookup_table") and value is not None:
            before = value
            keep, value = _table_lookup(value, rule["lookup_table"], data)
            if steps is not None:
                spec = rule["lookup_table"]
                spec = {"table": spec} if isinstance(spec, str) else spec
                try:
                    t = reference.get(str(spec["table"]))
                    ver = t.version
                except Exception:  # noqa: BLE001
                    ver = None
                steps.append({"step": "reference table", "table": spec["table"], "version": ver,
                              "key": _short(before), "column": spec.get("column"),
                              "value": _short(value) if keep else None, **({} if keep else {"how": "skipped"})})
            if not keep:
                continue
        for kind in ("lookup_api", "lookup_db"):
            if rule.get(kind) and value is not None:
                from . import live
                before = value
                lbl = live.label(kind, rule[kind])
                try:
                    keep, value, info = live.lookup(kind, rule[kind], value)
                except MappingError as e:
                    outcome = "missing" if "no entry" in str(e) or "no row" in str(e) or "not in the reply" in str(e) \
                        or "empty reply" in str(e) else "error"
                    _enriched(lbl, "api" if kind == "lookup_api" else "database", outcome)
                    raise
                _enriched(lbl, "api" if kind == "lookup_api" else "database", info["outcome"], info.get("ms"),
                          info.get("cached", False))
                if steps is not None:
                    steps.append({"step": "live lookup", "source": lbl, "key": _short(before),
                                  "value": _short(value) if keep else None,
                                  "how": ("from cache" if info.get("cached") else f"{info.get('ms', 0):g} ms")
                                  if info["outcome"] == "found" else f"{info['outcome']}: {info.get('detail')} → {info.get('action')}"})
                if not keep:
                    break
        else:
            keep = True
        if not keep:
            continue
        if steps is not None and rule.get("transform"):
            steps += _transform_steps(value, rule.get("transform"))
        value = apply_transform(value, rule.get("transform"))
        if value is None and original is not None:
            continue                            # a transform found nothing (e.g. regex, line): leave it out
        if steps is not None and len(trace) < TRACE_LIMIT:
            trace.append({"to": _concrete(str(rule.get("to")), idx), "rule_to": rule.get("to"),
                          "value": _short(value), "steps": steps})
        out.append((idx, value))
    return out


def keep_if(item: Any, expr: str) -> bool:
    """True when the condition holds for this item (fields in the condition are relative to the item)."""
    vals = calc.evaluate(item, expr, 0, source, tokenize)
    return bool(vals and vals[0][1] not in (False, None, 0, ""))


def apply_filters(data: Any, filters: list) -> Any:
    """filter: [{items: rows, keep_if: "{opt_in} == 'Y'"}] keeps only the items where the condition holds."""
    if not filters:
        return data
    data = copy.deepcopy(data)
    for f in filters:
        if not isinstance(f, dict) or not f.get("items") or not f.get("keep_if"):
            raise MappingError("Each filter needs 'items' (path to a list) and 'keep_if' (a condition)")
        toks = tokenize(str(f["items"]).removesuffix("[*]"))
        if not isinstance(toks[-1], str) or toks[-1] == "*":
            raise MappingError(f"filter items '{f['items']}' must end with a field name, e.g. orders or rows")
        parents = [p for _, p in resolve(data, toks[:-1])] if len(toks) > 1 else [data]
        for parent in parents:
            if isinstance(parent, dict) and toks[-1] in parent:
                items = parent[toks[-1]]
                items = items if isinstance(items, list) else [items]
                parent[toks[-1]] = [it for it in items if keep_if(it, str(f["keep_if"]))]
    return data


def _trace_failure(rule: dict, e: Exception) -> None:
    """Record the step that failed, with the steps that led to it, so a failed message shows where it stopped."""
    trace = _TRACE.get()
    if trace is None or len(trace) >= TRACE_LIMIT + TRACE_ROOM:
        return
    cur = _CURRENT.get()
    if not cur or cur.get("rule_to") != rule.get("to"):
        cur = {"to": str(rule.get("to")), "rule_to": rule.get("to"), "steps": []}
        if rule.get("from") and not isinstance(rule.get("from"), list):
            cur["steps"].append({"step": "source", "path": str(rule["from"]), "value": None})
    trace.append({"to": cur["to"], "rule_to": cur["rule_to"], "value": None, "failed": True, "error": str(e),
                  "steps": list(cur["steps"]) + [{"step": "failed", "how": str(e)}]})
    _CURRENT.set(None)


def apply_mapping(data: Any, mapping: dict | None) -> Any:
    if not mapping:
        return data
    data = apply_filters(data, mapping.get("filter") or [])
    mode = mapping.get("mode", "explicit" if mapping.get("fields") else "passthrough")
    base: Any = copy.deepcopy(data) if mode == "passthrough" else {}

    planned = []                                # (to_tokens, wildcards in target, values, broadcast?)
    for rule in mapping.get("fields") or []:
        to = rule.get("to")
        if not to:
            raise MappingError(f"Mapping rule missing 'to': {rule}")
        to_tokens = tokenize(to)
        wild = sum(1 for t in to_tokens if t == "*")
        try:
            values = _rule_values(data, rule, wild)
        except MappingError as e:
            _trace_failure(rule, e)
            raise
        depth = max((len(idx) for idx, _ in values), default=0)
        planned.append((to_tokens, wild, values, bool(values) and depth < wild))

    # A fixed value, or a single (header) value, mapped into a repeating group goes to EVERY item of
    # that group, not just the first. Find which items exist by placing all the other rules first.
    existing: dict[int, list[tuple]] = {}
    if any(b for *_, b in planned):
        scratch: Any = copy.deepcopy(base)
        for to_tokens, wild, values, b in planned:
            if not b:
                for idx, value in values:
                    assign(scratch, to_tokens, (idx + (0,) * wild)[:wild], value)
        for n, (to_tokens, wild, values, b) in enumerate(planned):
            if b:
                stars = [k for k, t in enumerate(to_tokens) if t == "*"]
                existing[n] = [idx for idx, _ in resolve(scratch, to_tokens[:stars[-1] + 1])]

    out = base
    for n, (to_tokens, wild, values, b) in enumerate(planned):
        for idx, value in values:
            if b:
                targets = [e for e in existing.get(n, []) if e[:len(idx)] == idx] or [(idx + (0,) * wild)[:wild]]
                for t in targets:
                    assign(out, to_tokens, t, copy.deepcopy(value))
            else:
                assign(out, to_tokens, (idx + (0,) * wild)[:wild] if wild else (), value)

    for spec in mapping.get("name_from") or []:
        out = _name_from(out, spec)
    out = drop_keys(out, set(mapping.get("drop") or []))
    out = rename_keys(out, mapping.get("rename") or {})
    if mapping.get("wrap"):
        out = {mapping["wrap"]: out}
    if mapping.get("unwrap"):                   # e.g. a JSON list as the whole output (JSON Patch)
        found = [v for _, v in resolve(out, tokenize(str(mapping["unwrap"])))]
        out = found[0] if found else []
    return out


def _name_from(out: Any, spec: dict) -> Any:
    """name_from: {items: xbrl.fact, key: concept} turns a list of items into elements named by a field:
    [{concept: "ifrs-full:Revenue", "#text": 5}] -> {"ifrs-full:Revenue": {"#text": 5}} (XBRL facts,
    dynamic JSON keys). Items with the same name become a list."""
    if not isinstance(spec, dict) or not spec.get("items") or not spec.get("key"):
        raise MappingError("name_from needs 'items' (path to a list) and 'key' (the field holding the name)")
    toks = tokenize(str(spec["items"]).removesuffix("[*]"))
    if not isinstance(toks[-1], str):
        raise MappingError("name_from items must end with a field name")
    parents = [p for _, p in resolve(out, toks[:-1])] if len(toks) > 1 else [out]
    for parent in parents:
        if not isinstance(parent, dict) or toks[-1] not in parent:
            continue
        items = parent.pop(toks[-1])
        for it in items if isinstance(items, list) else [items]:
            if not isinstance(it, dict) or it.get(spec["key"]) in (None, ""):
                raise MappingError(f"name_from: an item has no '{spec['key']}'")
            it = dict(it)
            name = str(it.pop(spec["key"]))
            val = it if (len(it) != 1 or "#text" not in it) or spec.get("keep_objects") else it["#text"]
            if name in parent:
                if not isinstance(parent[name], list):
                    parent[name] = [parent[name]]
                parent[name].append(val)
            else:
                parent[name] = val
    return out
