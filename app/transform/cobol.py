"""Mainframe record files described by a COBOL copybook (roadmap item 19): read and write.

    source:
      format: cobol
      options:
        encoding: cp037            # EBCDIC (cp037 US/Canada, cp500 international, cp1140 with euro…);
                                   # use ascii or latin-1 for files already converted to ASCII
        line_sequential: false     # true: one record per line (ASCII files with line breaks)
        copybook: |
          01 CUSTOMER-REC.
             05 CUST-ID          PIC 9(8).
             05 CUST-NAME        PIC X(30).
             05 BALANCE          PIC S9(9)V99 COMP-3.
             05 OPENED           PIC 9(8).
             05 PHONES OCCURS 2 TIMES.
                10 PHONE         PIC X(12).
             05 FILLER           PIC X(5).

Gives {"records": [{"CUST-ID": 1234, "CUST-NAME": "TAN WEI LING", "BALANCE": 1250.5, ...}]}.

Supported: PIC X / A / 9 with S, V and repeat counts, edited pictures (as text), USAGE DISPLAY (zoned
decimal with overpunched sign), COMP-3 / PACKED-DECIMAL, COMP / COMP-4 / BINARY / COMP-5 (2, 4 or 8
bytes), OCCURS n TIMES, OCCURS … DEPENDING ON, REDEFINES (the first definition is used), FILLER (skipped),
SIGN LEADING/TRAILING SEPARATE. Level 66 and 88 entries are ignored. The copybook is part of the
integration config, so it is versioned and approved with it.
"""
from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


class CobolError(ValueError):
    pass


@dataclass
class Item:
    level: int
    name: str
    pic: str | None = None
    usage: str = "display"
    occurs: int = 1
    depending: str | None = None
    redefines: str | None = None
    sign_separate: str | None = None      # leading | trailing
    children: list["Item"] = field(default_factory=list)
    # derived for elementary items
    kind: str = ""                        # text | num
    digits: int = 0
    scale: int = 0
    signed: bool = False
    length: int = 0

    @property
    def group(self) -> bool:
        return self.pic is None


# ------------------------------------------------------------------------------------------------ parsing
def _clean(text: str) -> str:
    lines = []
    for ln in text.replace("\t", "    ").splitlines():
        if len(ln) >= 7 and (ln[:6].strip() == "" or ln[:6].isdigit()) and ln[6:7] in ("*", "/"):
            continue                                   # comment line in fixed format
        if len(ln) > 6 and ln[:6].isdigit():
            ln = ln[6:72]                              # sequence area + indicator
        if ln.strip().startswith("*"):
            continue
        lines.append(ln)
    return " ".join(lines)


def _expand(pic: str) -> str:
    return re.sub(r"(.)\((\d+)\)", lambda m: m.group(1) * int(m.group(2)), pic.upper())


def _measure(it: Item) -> None:
    p = _expand(it.pic or "")
    it.signed = p.startswith("S")
    body = p.lstrip("S")
    if set(body) <= set("9V") and "9" in body:
        it.kind = "num"
        int_part, _, frac = body.partition("V")
        it.digits, it.scale = len(int_part) + len(frac), len(frac)
    elif set(body) <= set("XA"):
        it.kind = "text"
    else:                                              # edited picture (Z, ., -, $, B, /, …): handled as text
        it.kind = "text"
        body = body.replace("V", "")
    if it.kind == "num":
        if it.usage == "comp-3":
            it.length = it.digits // 2 + 1
        elif it.usage == "binary":
            it.length = 2 if it.digits <= 4 else 4 if it.digits <= 9 else 8
        else:
            it.length = it.digits + (1 if it.sign_separate else 0)
    else:
        if it.usage != "display":
            raise CobolError(f"{it.name}: USAGE {it.usage.upper()} needs a numeric picture")
        it.length = len(body)


_ENTRY = re.compile(r"^\s*(\d{1,2})\s+([A-Z0-9][A-Z0-9\-]*)?(.*)$", re.I | re.S)


def parse_copybook(text: str) -> Item:
    src = _clean(text)
    stmts = [s.strip() for s in re.split(r"\.(?=\s|$)", src) if s.strip()]
    root = Item(0, "ROOT")
    stack = [root]
    for st in stmts:
        m = _ENTRY.match(st)
        if not m:
            raise CobolError(f"Cannot read copybook entry: {st[:60]}")
        level, name, rest = int(m.group(1)), (m.group(2) or "FILLER").upper(), " " + m.group(3).upper() + " "
        if level in (66, 88):
            continue
        if level == 77:
            level = 1
        it = Item(level, name)
        pm = re.search(r"\sPIC(?:TURE)?\s+(?:IS\s+)?(\S+)", rest)
        if pm:
            it.pic = pm.group(1)
        if re.search(r"\s(COMP-3|COMPUTATIONAL-3|PACKED-DECIMAL)\s", rest):
            it.usage = "comp-3"
        elif re.search(r"\s(COMP|COMP-4|COMP-5|COMPUTATIONAL|COMPUTATIONAL-4|COMPUTATIONAL-5|BINARY)\s", rest):
            it.usage = "binary"
        elif re.search(r"\s(COMP-1|COMP-2)\s", rest):
            raise CobolError(f"{name}: floating point COMP-1/COMP-2 is not supported")
        om = re.search(r"\sOCCURS\s+(?:\d+\s+TO\s+)?(\d+)(?:\s+TIMES)?(?:\s+DEPENDING\s+ON\s+([A-Z0-9\-]+))?", rest)
        if om:
            it.occurs, it.depending = int(om.group(1)), om.group(2)
        rm = re.search(r"\sREDEFINES\s+([A-Z0-9\-]+)", rest)
        if rm:
            it.redefines = rm.group(1)
        sm = re.search(r"\sSIGN\s+(?:IS\s+)?(LEADING|TRAILING)\s+SEPARATE", rest)
        if sm:
            it.sign_separate = sm.group(1).lower()
        while stack[-1].level >= level:
            stack.pop()
        parent = stack[-1]
        if parent.pic is not None:
            raise CobolError(f"{name}: {parent.name} has a PIC and cannot contain fields")
        parent.children.append(it)
        stack.append(it)
    for it in _walk(root):
        if not it.group:
            _measure(it)
    if not root.children:
        raise CobolError("The copybook has no fields")
    return root.children[0] if len(root.children) == 1 else root


def _walk(it: Item):
    yield it
    for c in it.children:
        yield from _walk(c)


def size(it: Item) -> int:
    if not it.group:
        return it.length * it.occurs
    return sum(size(c) for c in it.children if not c.redefines) * it.occurs


# ------------------------------------------------------------------------------------------------ values
OVERPUNCH_POS = {"{": 0, **{c: i for i, c in enumerate("ABCDEFGHI", 1)}}
OVERPUNCH_NEG = {"}": 0, **{c: i for i, c in enumerate("JKLMNOPQR", 1)}}


def _ebcdic(enc: str) -> bool:
    try:
        return "A".encode(enc) == b"\xc1"
    except LookupError as e:
        raise CobolError(f"Unknown character encoding '{enc}'") from e


def _num(raw: bytes, it: Item, enc: str) -> Decimal | None:
    if it.usage == "comp-3":
        h = raw.hex()
        digits, sign = h[:-1], h[-1]
        if not digits.isdigit() or sign not in "abcdef":
            raise CobolError(f"{it.name}: not a valid packed decimal ({h})")
        v = Decimal(int(digits)) * (-1 if sign in "bd" else 1)
    elif it.usage == "binary":
        v = Decimal(int.from_bytes(raw, "big", signed=it.signed))
    else:
        t = raw.decode(enc)
        if t.strip() == "":
            return None
        neg = False
        if it.sign_separate == "leading":
            neg, t = t[0] == "-", t[1:]
        elif it.sign_separate == "trailing":
            neg, t = t[-1] == "-", t[:-1]
        elif it.signed:
            zone = raw[-1] >> 4
            if _ebcdic(enc):
                neg = zone == 0xD
                t = t[:-1] + str(raw[-1] & 0x0F)
            elif t[-1] in OVERPUNCH_POS or t[-1] in OVERPUNCH_NEG:
                neg = t[-1] in OVERPUNCH_NEG
                t = t[:-1] + str(OVERPUNCH_NEG.get(t[-1], OVERPUNCH_POS.get(t[-1])))
        t = t.strip()
        if not t.isdigit():
            raise CobolError(f"{it.name}: {t!r} is not a number")
        v = Decimal(int(t)) * (-1 if neg else 1)
    return v.scaleb(-it.scale) if it.scale else v


def _plain(v: Decimal | None, mode: str) -> Any:
    if v is None:
        return None
    if mode == "string":
        return str(v)
    return int(v) if v == v.to_integral_value() else float(v)


def _decode(data: bytes, pos: int, it: Item, enc: str, mode: str, siblings: dict) -> tuple[Any, int]:
    count = it.occurs
    if it.depending:
        dep = siblings.get(it.depending)
        if dep is None:
            raise CobolError(f"{it.name}: DEPENDING ON {it.depending} must come earlier in the record")
        count = min(int(dep), it.occurs)
    vals = []
    for _ in range(count):
        if it.group:
            obj: dict = {}
            start = pos
            for c in it.children:
                if c.redefines:
                    continue
                v, pos = _decode(data, pos, c, enc, mode, obj)
                if c.name != "FILLER":
                    obj[c.name] = v
            vals.append(obj)
        else:
            raw = data[pos:pos + it.length]
            if len(raw) < it.length:
                raise CobolError(f"Record is shorter than the copybook (field {it.name})")
            vals.append(_plain(_num(raw, it, enc), mode) if it.kind == "num" else raw.decode(enc).rstrip())
            pos += it.length
    if it.depending:
        pos += (it.occurs - count) * (size(it) // it.occurs)     # file keeps the full OCCURS area
    return (vals if it.occurs > 1 else vals[0]), pos


def parse_cobol(raw: str | bytes, options: dict) -> Any:
    if isinstance(raw, str):
        if options.get("text_input"):
            raw = raw.encode(options.get("encoding") or "cp037")
        else:
            try:
                raw = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError) as e:
                raise CobolError("A mainframe file given as text must be base64 (or set text_input: true)") from e
    if not options.get("copybook"):
        raise CobolError("cobol format needs options.copybook (the record layout)")
    layout = parse_copybook(options["copybook"])
    enc = options.get("encoding") or "cp037"
    mode = options.get("numbers", "number")
    reclen = int(options.get("record_length") or size(layout))
    if options.get("line_sequential"):
        recs = [ln.rstrip(b"\r") for ln in raw.split(b"\n") if ln.strip(b"\r ")]
        recs = [r.ljust(reclen, " ".encode(enc)) for r in recs]
    else:
        if len(raw) % reclen:
            raise CobolError(f"File size {len(raw)} is not a multiple of the record length {reclen}")
        recs = [raw[i:i + reclen] for i in range(0, len(raw), reclen)]
    out = []
    for n, rec in enumerate(recs, start=1):
        try:
            v, _ = _decode(rec, 0, layout, enc, mode, {})
        except (CobolError, UnicodeDecodeError) as e:
            raise CobolError(f"record {n}: {e}") from e
        out.append(v)
    return {"records": out}


# ------------------------------------------------------------------------------------------------ writing
def _encode_num(v: Any, it: Item, enc: str) -> bytes:
    d = Decimal(str(v if v not in (None, "") else 0)).scaleb(it.scale)
    if d != d.to_integral_value():
        d = d.quantize(Decimal(1))
    n = int(d)
    if n < 0 and not it.signed:
        raise CobolError(f"{it.name}: {v} is negative but the picture has no sign")
    if len(str(abs(n))) > it.digits:
        raise CobolError(f"{it.name}: {v} has more than {it.digits} digits")
    if it.usage == "comp-3":
        sign = ("d" if n < 0 else "c") if it.signed else "f"
        h = str(abs(n)).zfill(it.length * 2 - 1) + sign
        return bytes.fromhex(h)
    if it.usage == "binary":
        return n.to_bytes(it.length, "big", signed=it.signed)
    digits = str(abs(n)).zfill(it.digits)
    if it.sign_separate == "leading":
        return (("-" if n < 0 else "+") + digits).encode(enc)
    if it.sign_separate == "trailing":
        return (digits + ("-" if n < 0 else "+")).encode(enc)
    b = bytearray(digits.encode(enc))
    if it.signed:
        if _ebcdic(enc):
            b[-1] = ((0xD if n < 0 else 0xC) << 4) | (b[-1] & 0x0F)
        else:
            b[-1] = ord(("}JKLMNOPQR" if n < 0 else "{ABCDEFGHI")[int(digits[-1])])
    return bytes(b)


def _encode(v: Any, it: Item, enc: str) -> bytes:
    vals = v if isinstance(v, list) else [v]
    out = b""
    for i in range(it.occurs):
        x = vals[i] if i < len(vals) else None
        if it.group:
            x = x if isinstance(x, dict) else {}
            for c in it.children:
                if not c.redefines:
                    out += _encode(x.get(c.name) if c.name != "FILLER" else None, c, enc)
        elif it.kind == "num":
            out += _encode_num(x, it, enc)
        else:
            t = "" if x is None else str(x)
            if len(t) > it.length:
                raise CobolError(f"{it.name}: {t!r} is longer than {it.length}")
            out += t.ljust(it.length).encode(enc)
    return out


def serialize_cobol(data: Any, options: dict) -> str:
    """Returns the file as base64 text (the transport layer sends bytes); line_sequential gives text."""
    if not options.get("copybook"):
        raise CobolError("cobol format needs options.copybook (the record layout)")
    layout = parse_copybook(options["copybook"])
    enc = options.get("encoding") or "cp037"
    recs = data.get("records") if isinstance(data, dict) else data
    recs = recs if isinstance(recs, list) else [recs]
    try:
        blobs = [_encode(r, layout, enc) for r in recs]
    except (UnicodeEncodeError, ValueError) as e:
        raise CobolError(str(e)) from e
    if options.get("line_sequential"):
        return "\n".join(b.decode(enc) for b in blobs) + "\n"
    return base64.b64encode(b"".join(blobs)).decode()
