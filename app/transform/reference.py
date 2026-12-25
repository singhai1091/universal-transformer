"""Reference tables used inside mappings (roadmap item 16).

A reference table is a small, versioned table the customer maintains: FX rates, tax codes, branch BICs,
carrier service codes, ICD-9 -> ICD-10. Mappings use it two ways:

    - to: Order.CountryName                        # translate a code
      from: order.country
      lookup_table: {table: countries, column: name, on_missing: reject}

    - to: items[*].priceSgd                         # inside a calculation
      calc: "round({items[*].price} * ref('fx-rates', 'rate', {currency}, 'SGD'), 2)"

Where tables come from, first match wins:
    1. rows written inline in the integration (`reference_tables: {name: {rows: [...]}}`, small code lists)
    2. approved tables in Parley's database (maker-checker, versioned)  -> registered provider
    3. a file the integration names (`reference_tables: {name: {file: ..., key: [...]}}`)
    4. CSV or Excel files next to the integrations: <integrations dir>/reference/<name>.csv
A table without a declared key is keyed by its first column, or by its first N columns when a lookup
gives N values (e.g. ref('fx-rates', 'rate', 'SGD', 'MYR') on columns from, to, rate).

Effective dating: a table with a `valid_from` column (and optionally `valid_to`) returns the row valid on
the date asked for (today by default), so daily FX rates or price lists can sit in one table.
Everything is local; nothing is fetched from the internet.
"""
from __future__ import annotations

import contextlib
import contextvars
import csv
import io
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from .errors import MappingError

DATE_FROM, DATE_TO = "valid_from", "valid_to"


def _norm(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if v is None:
        return ""
    s = str(v).strip()
    return s if s.isascii() else __import__("unicodedata").normalize("NFC", s)   # é one way (item 57)


def _day(v: Any) -> str:
    """A date as YYYY-MM-DD; also accepts YYYYMMDD and full timestamps."""
    s = _norm(v)
    if len(s) >= 8 and s[:8].isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


@dataclass
class Table:
    name: str
    columns: list[str]
    rows: list[dict]
    key: list[str] = field(default_factory=list)
    version: int | None = None
    source: str = "inline"
    _index: dict | None = field(default=None, repr=False)
    key_given: bool = True

    def __post_init__(self) -> None:
        if not self.columns:
            self.columns = list(self.rows[0]) if self.rows else []
        if not self.key:
            self.key_given = False
            self.key = [c for c in self.columns if c not in (DATE_FROM, DATE_TO)][:1]
        missing = [k for k in self.key if k not in self.columns]
        if missing:
            raise MappingError(f"Reference table '{self.name}': key column(s) {missing} not in {self.columns}")

    @property
    def dated(self) -> bool:
        return DATE_FROM in self.columns

    def value_columns(self) -> list[str]:
        return [c for c in self.columns if c not in self.key and c not in (DATE_FROM, DATE_TO)]

    def find(self, keys: list | tuple, as_of: Any = None) -> dict | None:
        if len(keys) != len(self.key) and not self.key_given:
            # no key was declared: a lookup with 2 values uses the first 2 columns (e.g. from, to)
            cols = [c for c in self.columns if c not in (DATE_FROM, DATE_TO)]
            if 0 < len(keys) < len(cols):
                self.key, self._index = cols[:len(keys)], None
        if self._index is None:
            idx: dict[tuple, list[dict]] = {}
            for r in self.rows:
                idx.setdefault(tuple(_norm(r.get(k)) for k in self.key), []).append(r)
            if self.dated:
                for lst in idx.values():
                    lst.sort(key=lambda r: _day(r.get(DATE_FROM)))
            self._index = idx
        if len(keys) != len(self.key):
            raise MappingError(f"Reference table '{self.name}' is keyed by {self.key}: give {len(self.key)} "
                               f"key value(s), got {len(keys)}")
        rows = self._index.get(tuple(_norm(k) for k in keys))
        if not rows:
            return None
        if not self.dated:
            return rows[0]
        day = _day(as_of) if as_of not in (None, "") else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        best = None
        for r in rows:
            if _day(r.get(DATE_FROM)) <= day and (not _norm(r.get(DATE_TO)) or _day(r.get(DATE_TO)) >= day):
                best = r
        return best

    def lookup(self, column: str | None, keys: list | tuple, as_of: Any = None) -> Any:
        """Value of `column` for the key, or raise a clear MappingError."""
        col = column or (self.value_columns() or [None])[0]
        if col not in self.columns:
            raise MappingError(f"Reference table '{self.name}' has no column '{col}' (columns: {self.columns})")
        row = self.find(keys, as_of)
        if row is None:
            when = f" on {_day(as_of) or 'today'}" if self.dated else ""
            raise LookupMissing(f"No row in reference table '{self.name}' for "
                                f"{', '.join(f'{k}={_norm(v)!r}' for k, v in zip(self.key, keys))}{when}")
        return row.get(col)


class LookupMissing(MappingError):
    """The key isn't in the reference table (mapping rules decide: reject, default, keep or skip)."""


def from_csv(name: str, text: str, key: list[str] | str | None = None, delimiter: str = ",", **kw) -> Table:
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    cols = [c.strip() for c in (reader.fieldnames or [])]
    rows = [{c: (v or "").strip() for c, v in zip(cols, r.values())} for r in reader
            if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    return Table(name, cols, rows, [key] if isinstance(key, str) else list(key or []), **kw)


def from_xlsx(name: str, data: bytes, key: list[str] | str | None = None, sheet: str | None = None, **kw) -> Table:
    from .formats import parse_xlsx
    tree = parse_xlsx(data, {"sheet": sheet} if sheet else {})
    rows = [{k: ("" if v is None else str(v)) for k, v in r.items()} for r in tree["rows"]]
    cols = list(rows[0]) if rows else []
    return Table(name, cols, rows, [key] if isinstance(key, str) else list(key or []), **kw)


# --------------------------------------------------------------------------------- where tables come from
_providers: list[Callable[[str], Table | None]] = []
_scope: contextvars.ContextVar[dict | None] = contextvars.ContextVar("parley_reference_scope", default=None)


def register_provider(fn: Callable[[str], Table | None]) -> None:
    """The app registers the database provider (approved tables) at start-up."""
    if fn not in _providers:
        _providers.append(fn)


def clear_providers() -> None:
    _providers.clear()


def _inline(name: str, spec: Any, base_dir: Path | None) -> Table:
    if isinstance(spec, list):
        return Table(name, [], spec, source="inline")
    spec = dict(spec or {})
    key = spec.get("key")
    if spec.get("file"):
        path = Path(spec["file"])
        if not path.is_absolute() and base_dir is not None:
            path = base_dir / path
        if not path.is_file():
            raise MappingError(f"Reference table '{name}': file {spec['file']} not found")
        if path.suffix.lower() == ".xlsx":
            return from_xlsx(name, path.read_bytes(), key, spec.get("sheet"), source=str(path.name))
        return from_csv(name, path.read_text(encoding="utf-8-sig"), key, spec.get("delimiter", ","),
                        source=str(path.name))
    return Table(name, list(spec.get("columns") or []), list(spec.get("rows") or []),
                 [key] if isinstance(key, str) else list(key or []), source="inline")


@contextlib.contextmanager
def scope(inline: dict | None, base_dir: Path | None) -> Iterator[None]:
    """Make the integration's inline tables and its folder's reference/ files visible while it transforms."""
    token = _scope.set({"inline": inline or {}, "base_dir": base_dir, "cache": {}})
    try:
        yield
    finally:
        _scope.reset(token)


def get(name: str) -> Table:
    s = _scope.get() or {"inline": {}, "base_dir": None, "cache": {}}
    if name in s["cache"]:
        return s["cache"][name]
    table = None
    spec = s["inline"].get(name)
    if spec is not None and not (isinstance(spec, dict) and spec.get("file")):
        table = _inline(name, spec, s["base_dir"])        # rows written in the integration itself
    if table is None:
        for p in _providers:                               # approved in Parley
            table = p(name)
            if table is not None:
                break
    if table is None and spec is not None:                 # a file named by the integration
        table = _inline(name, spec, s["base_dir"])
    if table is None and s["base_dir"] is not None:        # reference/<name>.csv next to the integrations
        for ext in (".csv", ".xlsx"):
            f = Path(s["base_dir"]) / "reference" / f"{name}{ext}"
            if f.is_file():
                table = _inline(name, {"file": str(f)}, None)
                break
    if table is None:
        raise MappingError(f"Reference table '{name}' not found: add it under Reference tables, inline in the "
                           f"integration, or as reference/{name}.csv")
    s["cache"][name] = table
    return table
