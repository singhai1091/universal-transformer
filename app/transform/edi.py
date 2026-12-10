"""Segment-based formats: ANSI X12, UN/EDIFACT, TRADACOMS and HL7 v2 (roadmap item 19). Syntax only.

Parley reads and writes the syntax (separators, escaping, envelopes and control counts). What each
segment and element means comes from the customer's own message definitions (format directory);
Parley ships no EDI or HL7 standards content.

Tree shape (the same idea as XML: a segment that occurs once is an object, repeated ones are a list)

    X12        {"ISA": {"ISA01": "00", ...}, "GS": {...},
                "transactions": [{"ST": {"ST01": "850", "ST02": "0001"}, "BEG": {"BEG03": "PO-1"},
                                  "PO1_loop": [{"PO1": {"PO102": "10", "PO107": "SKU-1"}, "PID": {...}}]}]}
    EDIFACT    {"UNB": {...}, "messages": [{"UNH": {...}, "BGM": {...}, "LIN_loop": [...]}]}
    TRADACOMS  {"STX": {...}, "messages": [{"MHD": {...}, "OLD_loop": [...]}]}
    HL7 v2     {"MSH": {"MSH_9": {"1": "ADT", "2": "A01"}, ...}, "PID": {"PID_5": {"1": "TAN", "2": "MEI"}}}

Elements are named by segment and position: BEG03 (X12, EDIFACT, TRADACOMS) or PID_5 (HL7, like
PID-5). A composite element / HL7 field with components is an object {"1": ..., "2": ...}; HL7
repetitions are a list. Empty trailing elements are left out.

Loops (groups of segments that belong together, e.g. a line item) come from `options.loops`:
    loops: {PO1: [PID, PO4, SAC], N1: [N2, N3, N4, PER]}
A loop starts at its first segment and takes the listed segments that follow; a loop can contain
another loop by listing its first segment (e.g. HL: [LIN, SN1, N1] with N1: [N3, N4]).

When writing, Parley adds the trailers and control counts (SE, GE, IEA / UNT, UNZ / MTR, END), so a
mapping only produces the header and the business segments.
"""
from __future__ import annotations

import re
from typing import Any


ISA_WIDTHS = [2, 10, 2, 10, 2, 15, 2, 15, 6, 4, 1, 5, 9, 1, 1, 1]
_TAG = re.compile(r"^[A-Z][A-Z0-9]{1,3}$")


class EdiError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ dialects
DIALECTS: dict[str, dict] = {
    "x12": {"header": ["ISA", "GS"], "trailer": ["GE", "IEA"], "msg": ("ST", "SE"), "container": "transactions",
            "name": lambda tag, i: f"{tag}{i:02d}"},
    "edifact": {"header": ["UNA", "UNB", "UNG"], "trailer": ["UNE", "UNZ"], "msg": ("UNH", "UNT"),
                "container": "messages", "name": lambda tag, i: f"{tag}{i:02d}"},
    "tradacoms": {"header": ["STX"], "trailer": ["END"], "msg": ("MHD", "MTR"), "container": "messages",
                  "name": lambda tag, i: f"{tag}{i:02d}"},
    "hl7": {"header": [], "trailer": [], "msg": ("MSH", None), "container": "messages",
            "name": lambda tag, i: f"{tag}_{i}"},
}


def _position(tag: str, key: str) -> int:
    rest = key[len(tag):] if key.startswith(tag) else ""
    rest = rest.lstrip("_")
    if not rest.isdigit():
        raise EdiError(f"Element '{key}' in segment {tag}: name elements {tag}01, {tag}02… (HL7: {tag}_1, {tag}_2…)")
    return int(rest)


# ------------------------------------------------------------------------------------------------ escaping
def _split(text: str, sep: str, release: str | None) -> list[str]:
    """Split on sep, but not where the release character escapes it (release chars are kept)."""
    if not release or release not in text:
        return text.split(sep)
    out, cur, i = [], [], 0
    while i < len(text):
        ch = text[i]
        if ch == release and i + 1 < len(text):
            cur.append(ch + text[i + 1])
            i += 2
            continue
        if text.startswith(sep, i):
            out.append("".join(cur))
            cur = []
            i += len(sep)
            continue
        cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def _unrelease(text: str, release: str | None) -> str:
    return re.sub(re.escape(release) + "(.)", r"\1", text, flags=re.S) if release and release in text else text


def _release(text: str, specials: str, release: str | None) -> str:
    if not release:
        return text
    return "".join(release + c if c in specials + release else c for c in text)


HL7_ESC = {"F": "|", "S": "^", "T": "&", "R": "~", "E": "\\"}


def _hl7_unescape(text: str, enc: dict) -> str:
    if enc["esc"] not in text:
        return text
    m = {"F": enc["field"], "S": enc["comp"], "T": enc["sub"], "R": enc["rep"], "E": enc["esc"]}
    e = re.escape(enc["esc"])
    return re.sub(f"{e}([FSTRE]){e}", lambda x: m[x.group(1)], text)


def _hl7_escape(text: str, enc: dict) -> str:
    rev = {enc["esc"]: "E", enc["field"]: "F", enc["comp"]: "S", enc["sub"]: "T", enc["rep"]: "R"}
    return "".join(f"{enc['esc']}{rev[c]}{enc['esc']}" if c in rev else c for c in text)


# ------------------------------------------------------------------------------------------------ values
def _value(text: str, comp: str | None, release: str | None, unesc) -> Any:
    if comp and comp in text:
        parts = _split(text, comp, release)
        if len(parts) > 1:
            return {str(i): unesc(p) for i, p in enumerate(parts, start=1) if p != ""} or None
    return unesc(text)


def _hl7_value(text: str, enc: dict) -> Any:
    reps = text.split(enc["rep"]) if enc["rep"] in text else [text]
    out = []
    for r in reps:
        if enc["comp"] in r or enc["sub"] in r:
            comps = {}
            for i, c in enumerate(r.split(enc["comp"]), start=1):
                if c == "":
                    continue
                if enc["sub"] in c:
                    comps[str(i)] = {str(j): _hl7_unescape(s, enc) for j, s in enumerate(c.split(enc["sub"]), 1) if s}
                else:
                    comps[str(i)] = _hl7_unescape(c, enc)
            out.append(comps)
        else:
            out.append(_hl7_unescape(r, enc))
    return out if len(out) > 1 else out[0]


def _text(value: Any, seps: list[str], esc) -> str:
    """Value -> text: lists are repetitions (seps[0]), objects are components (next separator)."""
    if value is None:
        return ""
    if isinstance(value, list):
        if not seps or seps[0] is None:
            raise EdiError("This format has no repetition separator for a list value")
        return seps[0].join(_text(v, [None] + seps[1:], esc) for v in value)
    if isinstance(value, dict):
        inner = [s for s in seps[1:] if s is not None] if len(seps) > 1 else []
        if not inner:
            raise EdiError("Components nested deeper than the format allows")
        pos = {}
        for k, v in value.items():
            if not str(k).isdigit():
                raise EdiError(f"Component keys are numbers 1, 2, 3… (got '{k}')")
            pos[int(k)] = v
        n = max(pos, default=0)
        return inner[0].join(_text(pos.get(i), [None] + inner[1:], esc) for i in range(1, n + 1)).rstrip(inner[0])
    if isinstance(value, bool):
        value = "Y" if value else "N"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return esc(str(value))


# ------------------------------------------------------------------------------------------------ tree
def _add(node: dict, tag: str, fields: dict) -> None:
    if tag in node:
        if not isinstance(node[tag], list):
            node[tag] = [node[tag]]
        node[tag].append(fields)
    else:
        node[tag] = fields


def _fields(tag: str, values: list, name, start: int = 1) -> dict:
    return {name(tag, i): v for i, v in enumerate(values, start=start) if v not in ("", None, {})}


def build(segments: list[tuple[str, dict]], dialect: str, loops: dict | None) -> dict:
    d = DIALECTS[dialect]
    loops = {k: set(v or []) for k, v in (loops or {}).items()}
    start, end = d["msg"]
    root: dict = {}
    messages: list[dict] = []
    msg: dict | None = None
    stack: list[tuple[str, dict, set]] = []
    for tag, fields in segments:
        if tag == start:
            msg, stack = {}, []
            messages.append(msg)
            _add(msg, tag, fields)
            continue
        if msg is None or tag in d["header"] or tag in d["trailer"]:
            if tag in d["trailer"]:
                msg = None
            _add(root, tag, fields)
            continue
        if end and tag == end:
            _add(msg, tag, fields)
            msg, stack = None, []
            continue
        while stack and tag not in stack[-1][2]:
            stack.pop()
        parent = stack[-1][1] if stack else msg
        if tag in loops:
            item = {tag: fields}
            parent.setdefault(f"{tag}_loop", []).append(item)
            stack.append((tag, item, loops[tag]))
        else:
            _add(parent, tag, fields)
    if dialect == "hl7" and not root:
        if len(messages) == 1:
            return messages[0]
    root[d["container"]] = messages
    return root


def _walk(node: dict, out: list, skip: set) -> None:
    for k, v in node.items():
        if k in skip:
            continue
        if k.endswith("_loop"):
            for item in v if isinstance(v, list) else [v]:
                _walk(item, out, skip)
        elif _TAG.match(k):
            for seg in v if isinstance(v, list) else [v]:
                out.append((k, seg or {}))
        else:
            raise EdiError(f"'{k}' is not a segment tag or a loop (TAG_loop)")


def flatten(tree: Any, dialect: str) -> list[tuple[str, dict]]:
    """Tree -> ordered segments, with trailers and control counts filled in."""
    d = DIALECTS[dialect]
    if isinstance(tree, list):
        tree = {d["container"]: tree}
    if not isinstance(tree, dict):
        raise EdiError("Expected an object of segments")
    cont = d["container"]
    start, end = d["msg"]
    msgs = tree.get(cont)
    if msgs is None:
        msgs = [{k: v for k, v in tree.items() if k not in d["header"] + d["trailer"]}]
        head = {k: v for k, v in tree.items() if k in d["header"]}
    else:
        msgs = msgs if isinstance(msgs, list) else [msgs]
        head = {k: v for k, v in tree.items() if k != cont and k not in d["trailer"]}
    out: list[tuple[str, dict]] = []
    _walk(head, out, set())
    for n, m in enumerate(msgs, start=1):
        segs: list[tuple[str, dict]] = []
        _walk(m, segs, {end} if end else set())
        if end and segs:
            if segs[0][0] != start:
                raise EdiError(f"Each message must start with {start}")
            first = segs[0][1]
            name = d["name"]
            if dialect == "x12":
                trailer = {name(end, 1): str(len(segs) + 1), name(end, 2): first.get(name(start, 2), f"{n:04d}")}
            elif dialect == "edifact":
                trailer = {name(end, 1): str(len(segs) + 1), name(end, 2): first.get(name(start, 1), str(n))}
            else:  # tradacoms
                trailer = {name(end, 1): str(len(segs) + 1)}
            segs.append((end, trailer))
        out.extend(segs)
    hdr = {t: f for t, f in out if t in d["header"]}
    nm = d["name"]
    if dialect == "x12" and "ISA" in hdr:
        if "GS" in hdr:
            out.append(("GE", {"GE01": str(len(msgs)), "GE02": hdr["GS"].get("GS06", "1")}))
        out.append(("IEA", {"IEA01": "1", "IEA02": str(hdr["ISA"].get("ISA13", "1")).zfill(9)}))
    elif dialect == "edifact" and "UNB" in hdr:
        if "UNG" in hdr:
            out.append(("UNE", {"UNE01": str(len(msgs)), "UNE02": hdr["UNG"].get("UNG05", "1")}))
        out.append(("UNZ", {"UNZ01": str(len(msgs)), "UNZ02": hdr["UNB"].get("UNB05", "1")}))
    elif dialect == "tradacoms" and "STX" in hdr:
        out.append(("END", {nm("END", 1): str(len(msgs))}))
    return [s for s in out if s[0] != "UNA"]


# ------------------------------------------------------------------------------------------------ X12
def parse_x12(raw: str, options: dict) -> Any:
    s = raw.lstrip("﻿ \r\n\t")
    if not s.startswith("ISA") or len(s) < 106:
        raise EdiError("An X12 interchange starts with a 106-character ISA segment")
    el, comp, term = s[3], s[104], s[105]
    rep = s[82] if s[82] not in ("U", el, comp, term) and s[82].strip() else None
    segs = []
    for chunk in s.split(term):
        chunk = chunk.strip("\r\n\t ")
        if not chunk:
            continue
        parts = chunk.split(el)
        tag = parts[0]
        if not _TAG.match(tag):
            raise EdiError(f"'{tag[:10]}' is not a segment tag")
        vals = []
        for i, p in enumerate(parts[1:], start=1):
            if tag == "ISA":
                vals.append(p.strip() if i not in (11, 16) else p)
            elif rep and rep in p:
                vals.append([_value(x, comp, None, str) for x in p.split(rep)])
            else:
                vals.append(_value(p, comp, None, str))
        segs.append((tag, _fields(tag, vals, DIALECTS["x12"]["name"])))
    return build(segs, "x12", options.get("loops"))


def serialize_x12(data: Any, options: dict) -> str:
    el = options.get("element_separator", "*")
    term = options.get("segment_terminator", "~")
    comp = options.get("component_separator", ">")
    rep = options.get("repetition_separator", "^")
    nl = "\n" if options.get("line_breaks", True) else ""
    specials = el + term + comp

    def esc(t: str) -> str:
        bad = [c for c in t if c in specials]
        if bad:
            raise EdiError(f"Value {t!r} contains the separator {bad[0]!r}; X12 has no escape character")
        return t

    lines = []
    for tag, f in flatten(data, "x12"):
        if tag == "ISA":
            vals = []
            for i, w in enumerate(ISA_WIDTHS, start=1):
                v = f.get(f"ISA{i:02d}")
                if i == 11:
                    v = rep if v in (None, "") else v
                elif i == 16:
                    v = comp
                v = "" if v is None else str(v)
                vals.append(v.zfill(w) if i == 13 else v.ljust(w)[:w])
            lines.append("ISA" + el + el.join(vals) + term)
            continue
        n = max((_position(tag, k) for k in f), default=0)
        pos = {_position(tag, k): v for k, v in f.items()}
        vals = [_text(pos.get(i), [rep, comp], esc) for i in range(1, n + 1)]
        while vals and vals[-1] == "":
            vals.pop()
        lines.append(el.join([tag] + vals) + term)
    return nl.join(lines) + nl


# ------------------------------------------------------------------------------------------------ EDIFACT / TRADACOMS
def _parse_release(raw: str, options: dict, dialect: str) -> Any:
    s = raw.lstrip("﻿ \r\n\t")
    comp, el, dec, rel, term = ":", "+", ".", "?", "'"
    if dialect == "edifact" and s.startswith("UNA"):
        comp, el, dec, rel, term = s[3], s[4], s[5], s[6], s[8]
        s = s[9:]
    rel = None if rel == " " else rel
    name = DIALECTS[dialect]["name"]
    segs = []
    for chunk in _split(s, term, rel):
        chunk = chunk.strip("\r\n\t ")
        if not chunk:
            continue
        if dialect == "tradacoms":
            tag, _, rest = chunk.partition("=")
            parts = _split(rest, el, rel) if rest else []
        else:
            first = _split(chunk, el, rel)
            tag, parts = first[0], first[1:]
        if not _TAG.match(tag):
            raise EdiError(f"'{tag[:10]}' is not a segment tag")
        vals = [_value(p, comp, rel, lambda t: _unrelease(t, rel)) for p in parts]
        segs.append((tag, _fields(tag, vals, name)))
    return build(segs, dialect, options.get("loops"))


def _serialize_release(data: Any, options: dict, dialect: str) -> str:
    comp = options.get("component_separator", ":")
    el = options.get("element_separator", "+")
    rel = options.get("release_character", "?")
    term = options.get("segment_terminator", "'")
    nl = "\n" if options.get("line_breaks", True) else ""

    def esc(t: str) -> str:
        return _release(t, comp + el + term + ("=" if dialect == "tradacoms" else ""), rel)

    lines = []
    if dialect == "edifact" and options.get("una", True):
        lines.append(f"UNA{comp}{el}{options.get('decimal_mark', '.')}{rel} {term}")
    for tag, f in flatten(data, dialect):
        n = max((_position(tag, k) for k in f), default=0)
        pos = {_position(tag, k): v for k, v in f.items()}
        vals = [_text(pos.get(i), [None, comp], esc) for i in range(1, n + 1)]
        while vals and vals[-1] == "":
            vals.pop()
        if dialect == "tradacoms":
            lines.append(f"{tag}={el.join(vals)}{term}")
        else:
            lines.append(el.join([tag] + vals) + term)
    return nl.join(lines) + nl


def parse_edifact(raw: str, options: dict) -> Any:
    return _parse_release(raw, options, "edifact")


def serialize_edifact(data: Any, options: dict) -> str:
    return _serialize_release(data, options, "edifact")


def parse_tradacoms(raw: str, options: dict) -> Any:
    return _parse_release(raw, options, "tradacoms")


def serialize_tradacoms(data: Any, options: dict) -> str:
    return _serialize_release(data, options, "tradacoms")


# ------------------------------------------------------------------------------------------------ HL7 v2
def parse_hl7(raw: str, options: dict) -> Any:
    s = raw.lstrip("﻿ \r\n\t\x0b").rstrip("\x1c\r\n ")
    if not s.startswith("MSH") or len(s) < 8:
        raise EdiError("An HL7 v2 message starts with MSH")
    field = s[3]
    chars = s[4:8]
    enc = {"field": field, "comp": chars[0], "rep": chars[1], "esc": chars[2], "sub": chars[3]}
    segs = []
    for line in re.split(r"\r\n|\r|\n", s):
        if not line.strip():
            continue
        parts = line.split(field)
        tag = parts[0]
        if not _TAG.match(tag):
            raise EdiError(f"'{tag[:10]}' is not a segment tag")
        if tag == "MSH":
            vals = [field, parts[1]] + [_hl7_value(p, enc) for p in parts[2:]]
        else:
            vals = [_hl7_value(p, enc) for p in parts[1:]]
        segs.append((tag, _fields(tag, vals, DIALECTS["hl7"]["name"])))
    return build(segs, "hl7", options.get("loops"))


def serialize_hl7(data: Any, options: dict) -> str:
    term = options.get("segment_terminator", "\r")
    out = []
    msgs = data.get("messages") if isinstance(data, dict) and "messages" in data else [data]
    for m in msgs if isinstance(msgs, list) else [msgs]:
        msh = (m or {}).get("MSH") or {}
        field = str(msh.get("MSH_1") or "|")
        chars = str(msh.get("MSH_2") or "^~\\&")
        enc = {"field": field, "comp": chars[0], "rep": chars[1], "esc": chars[2], "sub": chars[3]}
        segs: list = []
        _walk(m, segs, set())
        if not segs or segs[0][0] != "MSH":
            raise EdiError("An HL7 v2 message must start with MSH")
        for tag, f in segs:
            pos = {_position(tag, k): v for k, v in f.items()}
            n = max(pos, default=0)
            first = 3 if tag == "MSH" else 1
            vals = [_text(pos.get(i), [enc["rep"], enc["comp"], enc["sub"]], lambda t: _hl7_escape(t, enc))
                    for i in range(first, n + 1)]
            while vals and vals[-1] == "":
                vals.pop()
            out.append(field.join(([tag, chars] if tag == "MSH" else [tag]) + vals))
    return term.join(out) + term
