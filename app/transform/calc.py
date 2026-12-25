"""Calculations inside mappings (roadmap items 16 and 19): tax, FX conversion, totals, rounding.

    - to: items[*].lineTotal
      calc: "round({items[*].qty} * {items[*].price}, 2)"
    - to: invoice.total                         # a repeating field inside a header-level rule is a list
      calc: "sum({items[*].lineTotal})"
    - to: items[*].priceSgd
      calc: "round({items[*].price} * ref('fx-rates', 'rate', {currency}, 'SGD'), 2)"
    - to: shelfPrice
      calc: "round_to({price} * 1.09, 0.05)"    # 9% tax, cash rounding to 5 cents

`{path}` reads a field of the message. Fields line up by repeat index like `from:`; a field that repeats
more deeply than the target becomes a list for sum / count / avg / min / max.

Arithmetic is exact decimal arithmetic (no binary-float surprises): 0.1 + 0.2 = 0.3.
Missing fields make the result empty and the field is left out; use coalesce({x}, 0) to treat them as 0.
Only the operators and functions listed here can run: there is no access to Python itself.

Functions:
    round(x, n=0)   half-up, the usual business rule     round_even(x, n=0)  banker's rounding
    round_to(x, step)  nearest multiple (0.05 cash rounding) ceil(x, n=0)  floor(x, n=0)  abs(x)
    sum(list)  count(list)  avg(list)  min(...)  max(...)   coalesce(a, b, ...)  num(x)  text(x)
    sum_if(values, keys, match)  count_if(keys, match)   totals for one group, e.g. per level or currency
    ref(table, column, key, ...)        value from a reference table (today's row if it is dated)
    ref_at(table, column, date, key, ...)  value valid on that date (e.g. the trade date's FX rate)
    fuzzy_ref(table, column, match_column, value, min_score=90)  best similar row (names, addresses),
                    e.g. the golden id of a supplier or a patient's master index number; empty below min_score
Operators: + - * / // % **, comparisons, and / or / not, `a if condition else b`, `x in ('A', 'B')`.
"""
from __future__ import annotations

import ast
import functools
import re
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Callable

from . import reference
from .errors import MappingError

_PH = re.compile(r"\{([^{}]+)\}")
_BIN = {ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow}
_CMP = {ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn}


@functools.lru_cache(maxsize=512)
def _compile(expr: str) -> tuple[ast.Expression, tuple[str, ...]]:
    paths: list[str] = []

    def sub(m: re.Match) -> str:
        paths.append(m.group(1).strip())
        return f"_v{len(paths) - 1}"

    src = _PH.sub(sub, expr)
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except SyntaxError as e:
        raise MappingError(f"Calculation '{expr}' is not valid: {e.msg}") from e
    for node in ast.walk(tree):
        ok = isinstance(node, (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp,
                               ast.Compare, ast.BoolOp, ast.IfExp, ast.Call, ast.Tuple, ast.List,
                               ast.And, ast.Or, ast.Not, ast.USub, ast.UAdd)) or type(node) in _BIN | _CMP
        if not ok:
            raise MappingError(f"Calculation '{expr}': '{type(node).__name__}' is not allowed")
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id not in FUNCS
                                           or node.keywords):
            name = getattr(node.func, "id", "?")
            raise MappingError(f"Calculation '{expr}': unknown function '{name}' "
                               f"(available: {', '.join(sorted(FUNCS))})")
        if isinstance(node, ast.Name) and not node.id.startswith("_v") and node.id not in FUNCS:
            raise MappingError(f"Calculation '{expr}': unknown name '{node.id}' (write fields as {{path}} "
                               "and text in quotes)")
    return tree, tuple(paths)


def num(v: Any, expr: str = "") -> Decimal | None:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, bool):
        raise MappingError(f"Calculation '{expr}': true/false is not a number")
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    s = str(v).strip()
    if s == "":
        return None
    if not s.isascii():              # ١٢٥٠٫٥٠, ๑๒๕๐.๕๐, １２５０, 1 250.50 (roadmap item 57)
        from ..text import number_text
        s = number_text(s)
    try:
        return Decimal(s)
    except InvalidOperation:
        raise MappingError(f"Calculation '{expr}': {v!r} is not a number") from None


def plain(v: Any) -> Any:
    """Decimal -> int when whole, else float; other values unchanged."""
    if isinstance(v, Decimal):
        if not v.is_finite():
            raise MappingError(f"Calculation gave {v}")
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def _q(n: Any) -> Decimal:
    return Decimal(1).scaleb(-int(num(n) or 0))


def _rounder(mode: str) -> Callable:
    def f(x: Any, n: Any = 0) -> Decimal | None:
        x = num(x)
        return None if x is None else x.quantize(_q(n), rounding=mode)
    return f


def _round_to(x: Any, step: Any) -> Decimal | None:
    x, step = num(x), num(step)
    if x is None or step is None:
        return None
    if step <= 0:
        raise MappingError("round_to needs a step above 0")
    return (x / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step


def _flat(args: tuple) -> list:
    if len(args) == 1 and isinstance(args[0], list):
        args = tuple(args[0])
    return [a for a in args if a is not None and a != ""]


def _aslist(v: Any) -> list:
    return v if isinstance(v, list) else ([] if v is None else [v])


def _agg(fn: Callable) -> Callable:
    def f(*args: Any) -> Any:
        vals = [num(a) for a in _flat(args)]
        return fn(vals) if vals else None
    return f


def _ref(table: str, column: str, *keys: Any) -> Any:
    return reference.get(str(table)).lookup(str(column), [plain(k) for k in keys])


def _fuzzy_ref(table: str, column: str, match_column: str, value: Any, min_score: Any = 90) -> Any:
    """Value of `column` from the row whose `match_column` is most similar to value (at least min_score)."""
    from ..recordmatch import text_score
    if value in (None, ""):
        return None
    t = reference.get(str(table))
    for c in (column, match_column):
        if c not in t.columns:
            raise MappingError(f"Reference table '{t.name}' has no column '{c}'")
    best, best_s = None, float(num(min_score) or 0)
    for row in t.rows:
        sc = text_score(value, row.get(match_column))
        if sc >= best_s:
            best, best_s = row, sc
    return None if best is None else best.get(column)


def _ref_at(table: str, column: str, day: Any, *keys: Any) -> Any:
    return reference.get(str(table)).lookup(str(column), [plain(k) for k in keys], as_of=plain(day))


def _moment(v: Any, expr: str = "") -> datetime | None:
    """An ISO date or date-time (2026-12-10, 2026-12-10T17:05:00+08:00, …Z); a time without an offset is UTC."""
    v = plain(v)
    if v in (None, ""):
        return None
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        raise MappingError(f"'{v}' is not a date or date-time" + (f" in calc '{expr}'" if expr else "")) from None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _between(unit_seconds: int) -> Callable:
    def f(start: Any, end: Any) -> Decimal | None:
        a, b = _moment(start), _moment(end)
        if a is None or b is None:
            return None
        return Decimal(str((b - a).total_seconds())) / Decimal(unit_seconds)
    return f


FUNCS: dict[str, Callable] = {
    "hours_between": _between(3600),       # e.g. transit hours between pick-up and delivery
    "days_between": _between(86400),
    "round": _rounder(ROUND_HALF_UP),
    "round_even": _rounder(ROUND_HALF_EVEN),
    "ceil": _rounder(ROUND_CEILING),
    "floor": _rounder(ROUND_FLOOR),
    "round_to": _round_to,
    "abs": lambda x: None if num(x) is None else abs(num(x)),
    "sum": lambda *a: sum((num(v) for v in _flat(a)), Decimal(0)),
    "count": lambda *a: Decimal(len(_flat(a))),
    "avg": _agg(lambda v: sum(v, Decimal(0)) / len(v)),
    "min": _agg(min),
    "max": _agg(max),
    "coalesce": lambda *a: next((x for x in a if x is not None and x != ""), None),
    "num": lambda x: num(x),
    "text": lambda x: None if x is None else str(plain(x)),
    "sum_if": lambda vals, keys, match: sum((num(v) or Decimal(0) for v, k in zip(_aslist(vals), _aslist(keys))
                                             if _equal(k, match)), Decimal(0)),
    "count_if": lambda keys, match: Decimal(sum(1 for k in _aslist(keys) if _equal(k, match))),
    "ref": _ref,
    "ref_at": _ref_at,
    "fuzzy_ref": _fuzzy_ref,
}


def _numeric(v: Any) -> bool:
    if isinstance(v, bool) or v is None:
        return False
    return isinstance(v, (int, float, Decimal)) or (isinstance(v, str) and v.strip() != "" and _isnum(v))


def _cmp_val(a: Any, b: Any) -> tuple[Any, Any]:
    """Numbers (or numeric text) compare as numbers, everything else as text."""
    if _numeric(a) and _numeric(b):
        return num(a), num(b)
    return (None if a is None else str(plain(a)), None if b is None else str(plain(b)))


def _eval(node: ast.AST, env: dict, expr: str) -> Any:
    if isinstance(node, ast.Expression):
        return _eval(node.body, env, expr)
    if isinstance(node, ast.Constant):
        return Decimal(str(node.value)) if isinstance(node.value, (int, float)) and not isinstance(node.value, bool) \
            else node.value
    if isinstance(node, ast.Name):
        return env[node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [_eval(e, env, expr) for e in node.elts]
    if isinstance(node, ast.BinOp):
        a, b = _eval(node.left, env, expr), _eval(node.right, env, expr)
        if isinstance(a, list) or isinstance(b, list):
            raise MappingError(f"Calculation '{expr}': a repeating field needs sum(), count(), avg(), min() or max()")
        if isinstance(node.op, ast.Add) and isinstance(a, str) and isinstance(b, str) and \
                not (_isnum(a) and _isnum(b)):
            return a + b
        x, y = num(a, expr), num(b, expr)
        if x is None or y is None:
            return None
        op = type(node.op)
        try:
            if op is ast.Add:
                return x + y
            if op is ast.Sub:
                return x - y
            if op is ast.Mult:
                return x * y
            if op is ast.Div:
                return x / y
            if op is ast.FloorDiv:
                return x // y
            if op is ast.Mod:
                return x % y
            if abs(y) > 100:
                raise MappingError(f"Calculation '{expr}': power too large")
            return x ** y
        except (ZeroDivisionError, InvalidOperation) as e:
            raise MappingError(f"Calculation '{expr}': division by zero") from e
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, env, expr)
        if isinstance(node.op, ast.Not):
            return not v
        x = num(v, expr)
        return None if x is None else (-x if isinstance(node.op, ast.USub) else x)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            v: Any = True
            for e in node.values:
                v = _eval(e, env, expr)
                if not v:
                    return v
            return v
        v = False
        for e in node.values:
            v = _eval(e, env, expr)
            if v:
                return v
        return v
    if isinstance(node, ast.IfExp):
        return _eval(node.body if _eval(node.test, env, expr) else node.orelse, env, expr)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env, expr)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, env, expr)
            if isinstance(op, (ast.In, ast.NotIn)):
                items = right if isinstance(right, list) else [right]
                hit = any(_equal(left, r) for r in items)
                ok = hit if isinstance(op, ast.In) else not hit
            else:
                a, b = _cmp_val(left, right)
                if isinstance(op, ast.Eq):
                    ok = a == b
                elif isinstance(op, ast.NotEq):
                    ok = a != b
                elif a is None or b is None:
                    ok = False
                else:
                    ok = {ast.Lt: a < b, ast.LtE: a <= b, ast.Gt: a > b, ast.GtE: a >= b}[type(op)]
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        args = [_eval(a, env, expr) for a in node.args]
        try:
            return FUNCS[node.func.id](*args)
        except MappingError:
            raise
        except TypeError as e:
            raise MappingError(f"Calculation '{expr}': {node.func.id}(): {e}") from e
    raise MappingError(f"Calculation '{expr}': cannot evaluate {type(node).__name__}")


def _isnum(s: str) -> bool:
    try:
        Decimal(s.strip())
        return True
    except InvalidOperation:
        return False


def _equal(a: Any, b: Any) -> bool:
    x, y = _cmp_val(a, b)
    return x == y


def evaluate(data: Any, expr: str, wild: int, resolve: Callable, tokenize: Callable) -> list[tuple[tuple, Any]]:
    """(repeat index, value) pairs for a `calc:` rule whose target has `wild` [*] levels."""
    tree, paths = _compile(expr)
    found = []
    for p in paths:
        toks = tokenize(p)
        found.append((sum(1 for t in toks if t == "*"), list(resolve(data, toks))))
    depth = min(wild, max((d for d, _ in found), default=0))
    keys: list[tuple] = []
    for d, matches in found:
        if d >= depth:
            for idx, _ in matches:
                k = idx[:depth]
                if k not in keys:
                    keys.append(k)
    if depth == 0:
        keys = [()]
    out = []
    for key in keys:
        env: dict[str, Any] = {}
        for i, (d, matches) in enumerate(found):
            if d > depth:
                env[f"_v{i}"] = [v for idx, v in matches if idx[:depth] == key]
            else:
                v = next((v for idx, v in matches if idx == key[:d]), None)
                env[f"_v{i}"] = v
        value = _eval(tree, env, expr)
        if value is None:
            continue
        out.append((key, plain(value)))
    return out
