"""Splitting a very large file into chunks, record by record (roadmap item 20).

Each chunk is a small, valid file of the same format (CSV with its header line, fixed-width lines, a JSON
document of records, an XML document with the record elements and the context around them, or whole mainframe
records), so the normal mapping engine transforms it unchanged. Memory stays flat whatever the file size.

A chunk knows where it starts and ends in the file (byte offsets) and its first line number: that is the
checkpoint a stopped file resumes from. Records longer than max_record_bytes are reported as bad records with
their line number and skipped (only their start is held in memory).

    format          records                       chunk handed to the mapping      resume
    csv             logical lines (quotes kept)   header line + records            from the byte offset
    txt             lines (fixed-width, lines)    the lines                        from the byte offset
    json            JSON lines (one object each)  {"records": [ ... ]}             from the byte offset
    xml             each <record_element>         root + context + the records     by record count (re-read)
    cobol           fixed-length or lines         the records                      from the byte offset
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import BinaryIO, Iterator

READ = 1 << 20
STREAMABLE = {"csv", "txt", "json", "xml", "cobol"}


@dataclass
class Bad:
    line: int
    offset: int
    reason: str


@dataclass
class Chunk:
    seq: int
    start: int                      # byte offset of its first record
    end: int                        # byte offset after its last record
    first_line: int
    records: list[bytes]            # each record's bytes (XML: serialized elements)
    lines: list[int]                # line number (or record number) of each record
    bad: list[Bad] = field(default_factory=list)
    header: bytes = b""             # CSV header line
    xml: tuple[bytes, bytes] | None = None   # XML: the ancestors and context around the records

    def payload(self, fmt: str) -> bytes:
        return wrap(fmt, self.header, self.records, self.xml)

    def one(self, fmt: str, i: int) -> bytes:
        """A chunk of just record i (to find which records are bad when the whole chunk fails)."""
        return wrap(fmt, self.header, [self.records[i]], self.xml)


def wrap(fmt: str, header: bytes, records: list[bytes], xml_wrap=None) -> bytes:
    if fmt == "json":
        return b'{"records": [' + b",".join(records) + b"]}"
    if fmt == "xml":
        return xml_wrap[0] + b"".join(records) + xml_wrap[1]
    if fmt == "cobol":
        return b"".join(records)
    body = b"".join(r if r.endswith(b"\n") else r + b"\n" for r in records)
    return (header if header.endswith(b"\n") or not header else header + b"\n") + body


class _Lines:
    """Physical lines with their byte offsets; a line longer than `limit` is returned cut, flagged too long."""

    def __init__(self, f: BinaryIO, start: int, limit: int):
        self.f, self.pos, self.limit, self.buf = f, start, limit, b""
        f.seek(start)

    def next(self) -> tuple[bytes, int, bool] | None:
        """(line incl. newline, its start offset, too_long) or None at the end."""
        start, out, too_long = self.pos, b"", False
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                piece, self.buf = self.buf[:i + 1], self.buf[i + 1:]
                self.pos += len(piece)
                if not too_long:
                    out += piece
                    too_long = len(out) > self.limit
                return (out if not too_long else out[:256]), start, too_long
            if not too_long:
                out += self.buf
                too_long = len(out) > self.limit
            self.pos += len(self.buf)
            self.buf = self.f.read(READ)
            if not self.buf:
                return (None if start == self.pos and not out else (out[:256] if too_long else out, start, too_long))


def _header_csv(f: BinaryIO, limit: int, quote: bytes) -> tuple[bytes, int]:
    lr = _Lines(f, 0, limit)
    got = None
    while True:
        got = lr.next()
        if got is None:
            return b"", 0
        if got[0].strip():
            break
    line, _, too_long = got
    if too_long:
        raise ValueError("the CSV header line is longer than max_record_bytes")
    while line.count(quote) % 2:                     # a quoted header spanning lines
        more = lr.next()
        if more is None:
            break
        line += more[0]
    return line, lr.pos


def chunks(f: BinaryIO, fmt: str, options: dict, policy, start: int = 0, first_line: int = 1, seq: int = 1,
           skip_records: int = 0) -> Iterator[Chunk]:
    """Chunks from `start` (a checkpoint) to the end of the file."""
    n = policy.chunk_records
    limit = policy.max_record_bytes
    if fmt == "xml":
        yield from _xml_chunks(f, options, policy, seq, skip_records)
        return
    if fmt == "cobol" and not options.get("line_sequential"):
        yield from _fixed_records(f, options, policy, start, first_line, seq)
        return
    header = b""
    if fmt == "csv" and options.get("header", True):
        header, after = _header_csv(f, limit, options.get("quotechar", '"').encode())
        if start == 0:
            start, first_line = after, 2 + header.count(b"\n") - 1
    quote = options.get("quotechar", '"').encode() if fmt == "csv" else None
    lr = _Lines(f, start, limit)
    line_no = first_line
    cur = Chunk(seq, start, start, first_line, [], [], header=header)
    while True:
        got = lr.next()
        if got is None:
            break
        rec, rec_start, too_long = got
        rec_line = line_no
        line_no += 1
        if not too_long and quote and rec.count(quote) % 2:     # a quoted value spanning lines: same record
            while rec.count(quote) % 2:
                more = lr.next()
                if more is None:
                    break
                line_no += 1
                rec += more[0]
                if len(rec) > limit:
                    too_long = True
                    break
        if not cur.records and not cur.bad:
            cur.start, cur.first_line = rec_start, rec_line
        if too_long:
            cur.bad.append(Bad(rec_line, rec_start, f"record longer than max_record_bytes ({limit})"))
        elif rec.strip():
            cur.records.append(rec)
            cur.lines.append(rec_line)
        cur.end = lr.pos
        if len(cur.records) + len(cur.bad) >= n:
            yield cur
            seq += 1
            cur = Chunk(seq, lr.pos, lr.pos, line_no, [], [], header=header)
    if cur.records or cur.bad:
        yield cur


def _fixed_records(f, options, policy, start, first_line, seq) -> Iterator[Chunk]:
    from .transform import cobol
    reclen = int(options.get("record_length") or cobol.size(cobol.parse_copybook(options["copybook"])))
    f.seek(start)
    rec_no, n = first_line, policy.chunk_records
    while True:
        data = f.read(reclen * n)
        if not data:
            return
        recs = [data[i:i + reclen] for i in range(0, len(data), reclen)]
        bad = []
        if len(recs[-1]) < reclen:                    # the file ends in the middle of a record
            bad.append(Bad(rec_no + len(recs) - 1, start + reclen * (len(recs) - 1),
                           f"last record is {len(recs[-1])} bytes, shorter than the record length {reclen}"))
            recs = recs[:-1]
        c = Chunk(seq, start, start + len(data), rec_no, recs, list(range(rec_no, rec_no + len(recs))), bad)
        yield c
        start += len(data)
        rec_no += len(recs) + len(bad)
        seq += 1


def _xml_chunks(f, options, policy, seq, skip_records) -> Iterator[Chunk]:
    """iterparse the repeating element; every chunk is wrapped in the same ancestors with the context elements
    (siblings seen before the first record, e.g. statement id and account) so mappings keep their paths."""
    from lxml import etree
    tag = policy.record_element
    if not tag:
        raise ValueError("an XML source needs large_file.record_element (the repeating element, e.g. Ntry)")
    f.seek(0)
    ctx = etree.iterparse(f, events=("start", "end"), huge_tree=True, resolve_entities=False, no_network=True)
    local = lambda el: etree.QName(el).localname  # noqa: E731
    stack, wrap_ = [], None
    count, recs, lines = 0, [], []
    n = policy.chunk_records
    for ev, el in ctx:
        if ev == "start":
            stack.append(el)
            continue
        stack.pop()
        if local(el) == tag:
            count += 1
            if wrap_ is None:
                wrap_ = _xml_wrap(el)
            if count > skip_records:
                recs.append(etree.tostring(el, with_tail=False))
                lines.append(count)
            parent = el.getparent()
            el.clear()
            if parent is not None:                    # keep memory flat
                parent.remove(el)
            if len(recs) >= n:
                yield Chunk(seq, 0, 0, lines[0], recs, lines, xml=wrap_)
                seq, recs, lines = seq + 1, [], []
    if recs:
        yield Chunk(seq, 0, 0, lines[0], recs, lines, xml=wrap_)


def _xml_wrap(record) -> tuple[bytes, bytes]:
    """The ancestors of the first record, with the context elements already read (copied without records)."""
    from copy import deepcopy

    from lxml import etree
    anc = list(record.iterancestors())[::-1]
    if not anc:
        return b"", b""
    root = deepcopy(anc[0])
    # keep context only: drop record elements already in the copy (only the first one, at this point)
    for el in list(root.iter(record.tag)):
        el.getparent().remove(el)
    # the parent of the records in the copy
    node = root
    for a in anc[1:]:
        found = node.find(a.tag)
        if found is None:
            break
        node = found
    marker = etree.Comment("parley-records")
    node.append(marker)
    text = etree.tostring(root)
    head, tail = text.split(b"<!--parley-records-->", 1)
    return head, tail
