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
"""
from __future__ import annotations

import copy
import re
from datetime import datetime
from typing import Any, Iterator

_TOKEN = re.compile(r"([^.\[\]]+)|\[(\*|\d+)\]")


class MappingError(ValueError):
    pass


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


def get(data: Any, path: str, default: Any = None) -> Any:
    for _, v in resolve(data, tokenize(path)):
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
    # spec: "date:%Y-%m-%d->%d.%m.%Y"
    src, dst = spec.split(":", 1)[1].split("->")
    return datetime.strptime(str(value), src).strftime(dst)


TRANSFORMS = {
    "upper": lambda v: str(v).upper(),
    "lower": lambda v: str(v).lower(),
    "trim": lambda v: str(v).strip(),
    "str": lambda v: "" if v is None else str(v),
    "int": lambda v: int(float(v)),
    "float": lambda v: float(v),
    "bool": lambda v: str(v).strip().lower() in ("1", "true", "yes", "y", "x"),
    "list": lambda v: v if isinstance(v, list) else [v],
    "count": lambda v: len(v) if isinstance(v, list) else 1,
}


def apply_transform(value: Any, spec: str | list | None) -> Any:
    if spec is None or value is None:
        return value
    for s in spec if isinstance(spec, list) else [spec]:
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


def apply_mapping(data: Any, mapping: dict | None) -> Any:
    if not mapping:
        return data
    mode = mapping.get("mode", "explicit" if mapping.get("fields") else "passthrough")
    out: Any = copy.deepcopy(data) if mode == "passthrough" else {}

    for rule in mapping.get("fields") or []:
        to = rule.get("to")
        if not to:
            raise MappingError(f"Mapping rule missing 'to': {rule}")
        to_tokens = tokenize(to)
        if "value" in rule:
            matches = [((), rule["value"])]
        else:
            src = rule.get("from")
            if not src:
                raise MappingError(f"Mapping rule needs 'from' or 'value': {rule}")
            matches = list(resolve(data, tokenize(src)))
            if not matches and "default" in rule:
                matches = [((), rule["default"])]
        if not matches and rule.get("required"):
            raise MappingError(f"Required field '{rule.get('from')}' not found in source")
        lookup = rule.get("lookup")
        for idx, value in matches:
            if lookup is not None:
                value = lookup.get(str(value), lookup.get("*", value))
            value = apply_transform(value, rule.get("transform"))
            wild = sum(1 for t in to_tokens if t == "*")
            if len(idx) < wild:
                idx = idx + (0,) * (wild - len(idx))
            assign(out, to_tokens, idx[:wild] if wild else (), value)

    out = drop_keys(out, set(mapping.get("drop") or []))
    out = rename_keys(out, mapping.get("rename") or {})
    if mapping.get("wrap"):
        out = {mapping["wrap"]: out}
    return out
