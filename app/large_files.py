"""Very large files, chunk by chunk (roadmap item 20).

How a file goes through:
  1. registered (folder / SFTP pick-up once the file has stopped changing, or an upload); the integration's
     approved configuration is pinned to the file, so a change approved meanwhile applies to the next file
  2. checked: SHA-256 (and <file>.sha256 when there is one), duplicates of an earlier file, free space
  3. read record by record in chunks (large_split.py); each chunk goes through the normal mapping and validation;
     when a chunk fails, it is split in halves until the bad records are found, and only those are set aside
  4. after each chunk a checkpoint: where it ended in the file, counts, control totals, its encrypted output
  5. reconciled: records in = records accepted + records rejected; every control total the same before and
     after the mapping; the share of bad records within the limit
  6. delivered: a file target gets one file, assembled in order and renamed into place only when complete; an
     API / queue / database target gets the chunks in order, each retried with back-off
A file whose instance stops is taken over by another after its lease (UT_LARGE_FILE_LEASE_SECONDS) and resumes
after the last checkpoint. Paused files (storage full, target down) try again by themselves; failed files can be
resumed or cancelled by a person (POST /api/v1/large-files/{id}/resume | cancel).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import func, or_, select, update

from . import large_split, large_store
from .db import LargeFile, LargeFileChunk, Message, MessageEvent, SessionLocal

log = logging.getLogger("ut.largefile")
FINAL = ("completed", "failed", "cancelled", "partly_delivered")
CLEANED = "cleaned"                 # claimed_by of a final file whose storage was removed after keep_days
FILE_TARGETS = ("folder", "sftp", "none")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d):
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def lease_seconds() -> int:
    return max(30, _env_int("UT_LARGE_FILE_LEASE_SECONDS", 300))


class Pause(Exception):
    """Try again later by itself (storage full, target down)."""

    def __init__(self, msg: str, seconds: int = 60):
        super().__init__(msg)
        self.seconds = seconds


class Stop(Exception):
    """Stop the file: a person decides (failed, rejected, limits, reconciliation)."""


class PartlyDelivered(Exception):
    pass


# ================================================================== registering
def defaults() -> dict:
    from .schemas import LargeFilePolicy
    return {"integration_defaults": LargeFilePolicy().model_dump(),
            "server": {"UT_LARGE_FILE_STORE": large_store.store().describe(),
                       "UT_LARGE_FILE_MIN_FREE_MB": large_store.min_free_bytes() // (1024 * 1024),
                       "UT_LARGE_FILE_WORKERS": _env_int("UT_LARGE_FILE_WORKERS", 1),
                       "UT_LARGE_FILE_LEASE_SECONDS": lease_seconds()}}


def check_config(integ) -> list[str]:
    """What a large-file integration needs, said before a file arrives."""
    p, errs = integ.large_file, []
    src, tgt = integ.source.format, integ.target.format
    if src not in large_split.STREAMABLE:
        errs.append(f"source format {src} can't be read record by record yet (csv, txt, json lines, xml, cobol)")
    if src == "xml" and not p.record_element:
        errs.append("an XML source needs large_file.record_element (the repeating element, e.g. Ntry)")
    if tgt == "xml" and not p.output_record_element:
        errs.append("an XML target needs large_file.output_record_element (the repeating element in the output)")
    if src == "txt" and (integ.source.options or {}).get("mode") == "swift_mt":
        errs.append("SWIFT MT files are message by message, not record by record")
    if integ.outbound.type in ("email", "http_poll"):
        errs.append(f"outbound {integ.outbound.type} can't take a large file")
    return errs


def register(integ, source_kind: str, source_ref: str, name: str, size: int | None, user: str | None,
             sha256: str | None = None, config_text: str | None = None) -> LargeFile:
    from .registry import registry
    problems = check_config(integ)
    if problems:
        raise ValueError("; ".join(problems))
    text = config_text or registry.raw_text(integ.id) or integ.model_dump_json()
    with SessionLocal() as db:
        msg = Message(tenant=integ.tenant, integration_id=integ.id, channel="large_file", status="received",
                      source_format=integ.source.format, target_format=integ.target.format, created_by=user,
                      request_headers={"file": name, "size": size, "source": source_kind})
        db.add(msg)
        db.flush()
        lf = LargeFile(integration_id=integ.id, message_id=msg.id, config_text=text, source_kind=source_kind,
                       source_ref=source_ref, name=name, size=size, sha256=sha256, status="waiting",
                       chunks_done=0, chunks_delivered=0, bytes_done=0, records_in=0, records_ok=0, records_bad=0,
                       created_by=user, created_at=_now())
        db.add(lf)
        db.add(MessageEvent(message_id=msg.id, event="received",
                            detail=f"large file {name} ({size or '?'} bytes) via {source_kind}"))
        db.commit()
        db.refresh(lf)
        db.expunge(lf)
    _audit(user or "system", "large_file.registered", lf, {"name": name, "size": size, "source": source_kind})
    wake.set()
    return lf


def upload(integ, stream_chunks, name: str, user: str | None, expected_sha256: str | None = None) -> LargeFile:
    """Store an uploaded file (encrypted) while hashing it, then register it."""
    key = f"uploads/{secrets.token_hex(16)}"
    h, size = hashlib.sha256(), 0
    w = large_store.store().open_write(key)
    for b in stream_chunks:
        h.update(b)
        size += len(b)
        w.write(b)
    w.close()
    sha = h.hexdigest()
    if expected_sha256 and expected_sha256.lower() != sha:
        large_store.store().delete_prefix(key)
        raise ValueError(f"the upload's SHA-256 is {sha}, not {expected_sha256}: the file was changed or cut short")
    return register(integ, "upload", key, name, size, user, sha256=sha)


def _audit(user: str, action: str, lf: LargeFile, detail: dict) -> None:
    from . import audit
    audit.record(user, action, lf.id, {"integration": lf.integration_id, **detail}, None)


def _event(msg_id: str | None, event: str, detail: str) -> None:
    if not msg_id:
        return
    with SessionLocal() as db:
        db.add(MessageEvent(message_id=msg_id, event=event, detail=detail[:1000]))
        db.commit()


# ================================================================== reading the source
def _open_source(lf: LargeFile, integ):
    if lf.source_kind == "folder":
        try:
            return open(lf.source_ref, "rb")
        except FileNotFoundError:
            raise Stop(f"the file {lf.source_ref} is no longer there") from None
    return large_store.store().open_read(lf.source_ref)


def _fetch_sftp(lf: LargeFile, integ) -> None:
    """Copy the remote file into the store (encrypted), checking <file>.sha256 when the partner sends one."""
    from .connectors.sftp import SftpError, _Session
    key = f"files/{lf.id}/source"
    st = large_store.store()
    if st.exists(key):
        return
    try:
        with _Session(integ.inbound) as s:
            h, w = hashlib.sha256(), st.open_write(key)
            with s.sftp.open(lf.source_ref, "rb") as f:
                f.prefetch()
                for b in large_store.iter_read(f, 1 << 20):
                    h.update(b)
                    w.write(b)
            w.close()
            sidecar = None
            try:
                with s.sftp.open(lf.source_ref + ".sha256", "r") as f:
                    sidecar = f.read().decode().split()[0].lower()
            except OSError:
                pass
    except SftpError as e:
        raise Pause(f"SFTP: {e}") from e
    _check_sidecar(lf, h.hexdigest(), sidecar, integ)
    with SessionLocal() as db:
        db.execute(update(LargeFile).where(LargeFile.id == lf.id).values(sha256=h.hexdigest()))
        db.commit()
    lf.sha256 = h.hexdigest()


def _check_sidecar(lf, sha: str, sidecar: str | None, integ) -> None:
    if sidecar is None and integ.large_file.require_checksum:
        raise Stop(f"{lf.name}.sha256 is required (large_file.require_checksum) and missing")
    if sidecar and sidecar != sha:
        raise Stop(f"checksum mismatch: {lf.name}.sha256 says {sidecar}, the file is {sha} (changed or cut short)")


def _prepare(lf: LargeFile, integ) -> None:
    """Fingerprint, checksum, duplicates, free space; then running."""
    if lf.source_kind == "sftp":
        _set(lf, status="fetching")
        _fetch_sftp(lf, integ)
        lf.source_kind, lf.source_ref = "store", f"files/{lf.id}/source"
        _set(lf, source_kind="store", source_ref=lf.source_ref)
    if not lf.sha256:
        h = hashlib.sha256()
        with _open_source(lf, integ) as f:
            for b in large_store.iter_read(f):
                h.update(b)
        sidecar = None
        if lf.source_kind == "folder" and Path(lf.source_ref + ".sha256").exists():
            sidecar = Path(lf.source_ref + ".sha256").read_text().split()[0].lower()
        _check_sidecar(lf, h.hexdigest(), sidecar, integ)
        lf.sha256 = h.hexdigest()
        _set(lf, sha256=lf.sha256)
    policy = integ.large_file
    if policy.duplicate_files != "allow":
        with SessionLocal() as db:
            dup = db.scalar(select(LargeFile.id).where(LargeFile.integration_id == lf.integration_id,
                                                       LargeFile.sha256 == lf.sha256, LargeFile.id != lf.id,
                                                       LargeFile.status.notin_(("failed", "cancelled")))
                            .order_by(LargeFile.created_at))
        if dup:
            _set(lf, duplicate_of=dup)
            if policy.duplicate_files == "refuse":
                raise Stop(f"the same file (SHA-256 {lf.sha256[:12]}…) was already received as {dup}; refused "
                           "(large_file.duplicate_files: refuse)")
            _event(lf.message_id, "duplicate_flagged", f"same content as large file {dup}")
    _check_space(lf.size or 0)


def _check_space(need: int) -> None:
    free = large_store.store().free_bytes()
    if free is not None and free < large_store.min_free_bytes() + need:
        raise Pause(f"storage almost full: {free // (1 << 20)} MB free, needs {need // (1 << 20)} MB plus "
                    f"UT_LARGE_FILE_MIN_FREE_MB ({large_store.min_free_bytes() // (1 << 20)} MB)", 120)


def _set(lf: LargeFile, **kv) -> None:
    for k, v in kv.items():
        setattr(lf, k, v)
    with SessionLocal() as db:
        db.execute(update(LargeFile).where(LargeFile.id == lf.id).values(**kv))
        db.commit()


# ================================================================== one chunk
def _num(v) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v).replace(",", "")) if not isinstance(v, Decimal) else v
    except InvalidOperation:
        return None


def _sum(tree, path: str) -> Decimal:
    """Sum of every value the path reaches ([*] = every element)."""
    from .transform.mapping import resolve, tokenize
    vals = []
    for _idx, v in resolve(tree, tokenize(path)):
        vals.extend(v if isinstance(v, list) else [v])
    return sum((d for d in (_num(x) for x in vals) if d is not None), Decimal(0))


class _Result:
    def __init__(self):
        self.outputs: list[str] = []
        self.bad: list[dict] = []
        self.ok = 0
        self.totals: dict[str, dict[str, Decimal]] = {}


_QUOTED = re.compile(r"'([^']{1,200})'|\"([^\"]{1,200})\"")


def _without_values(reason: str, record: bytes) -> str:
    """The error report never carries record content: quoted text that appears in the record (a value such as an
    account number) becomes '…'; field names and the rule stay. The record itself is in the source, by line."""
    text = record.decode("utf-8", "replace")
    return _QUOTED.sub(lambda m: "'…'" if (m.group(1) or m.group(2)) in text else m.group(0), reason)


def _run_records(integ, spec, fmt: str, chunk, idx: list[int], res: _Result) -> None:
    """Transform the records idx as one piece; if that fails, halve until the bad records are found."""
    from . import validation
    from .registry import registry
    from .transform import TransformError, formats, transform
    raw = large_split.wrap(fmt, chunk.header, [chunk.records[i] for i in idx], chunk.xml)
    try:
        if validation.active(integ):
            tree_in = validation.parse_input(integ, raw)
            s_err, r_err = validation.check_input(integ, raw, tree_in)
            if (s_err or r_err) and integ.validation.mode == "reject":
                raise TransformError("validation", "; ".join((s_err + r_err)[:5]))
        r = transform(raw, spec, registry.dir)
        if validation.active(integ):
            s_err, r_err = validation.check_output(integ, r.output, r.tree)
            if (s_err or r_err) and integ.validation.mode == "reject":
                raise TransformError("output_validation", "; ".join((s_err + r_err)[:5]))
    except TransformError as e:
        if len(idx) == 1:
            i = idx[0]
            res.bad.append({"line": chunk.lines[i], "stage": e.stage,
                            "reason": _without_values(str(e), chunk.records[i])[:500]})
            return
        half = len(idx) // 2
        _run_records(integ, spec, fmt, chunk, idx[:half], res)
        _run_records(integ, spec, fmt, chunk, idx[half:], res)
        return
    res.outputs.append(r.output)
    res.ok += len(idx)
    if integ.large_file.control_totals:
        tree_in = formats.parse(raw, fmt, integ.source.options)
        for ct in integ.large_file.control_totals:
            t = res.totals.setdefault(ct.name, {"input": Decimal(0), "output": Decimal(0)})
            t["input"] += _sum(tree_in, ct.input)
            t["output"] += _sum(r.tree, ct.output)


# ================================================================== combining outputs
def _strip_first_line(text: str) -> str:
    i = text.find("\n")
    return "" if i < 0 else text[i + 1:]


def _json_items(text: str, policy) -> list:
    doc = json.loads(text)
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict) and isinstance(doc.get(policy.json_items), list):
        return doc[policy.json_items]
    if isinstance(doc, dict):
        lists = [v for v in doc.values() if isinstance(v, list)]
        if len(lists) == 1:
            return lists[0]
    return [doc]


def _xml_split(text: str, tag: str) -> tuple[str, str, list[str]]:
    """(head, tail, records) of an XML output, around its repeating element."""
    from lxml import etree
    root = etree.fromstring(text.encode() if isinstance(text, str) else text,
                            etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
    recs = [el for el in root.iter() if etree.QName(el).localname == tag]
    if not recs:
        return text, "", []
    parent = recs[0].getparent()
    out = [etree.tostring(el, with_tail=False).decode() for el in recs]
    for el in recs:
        el.getparent().remove(el)
    parent.append(etree.Comment("parley-records"))
    decl = text.startswith("<?xml")
    s = etree.tostring(root, xml_declaration=decl, encoding="UTF-8" if decl else None)
    s = s.decode() if isinstance(s, bytes) else s
    head, tail = s.split("<!--parley-records-->", 1)
    return head, tail, out


def combine(integ, pieces, write: Callable[[str], None]) -> None:
    """Join chunk outputs (in order) into one output, written piece by piece."""
    fmt, opts, policy = integ.target.format, integ.target.options or {}, integ.large_file
    first = True
    tail = ""
    if fmt == "json" and policy.json_output == "document":
        write('{"' + policy.json_items + '": [')
    for text in pieces:
        if fmt == "csv":
            write(text if first or not opts.get("header", True) else _strip_first_line(text))
        elif fmt == "json":
            items = _json_items(text, policy)
            if policy.json_output == "lines":
                write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items))
            else:
                write(("" if first else ",") + ",".join(json.dumps(x, ensure_ascii=False) for x in items))
                if not items and not first:
                    write("")
        elif fmt == "xml":
            head, t, recs = _xml_split(text, policy.output_record_element)
            if first:
                write(head)
                tail = t
            write("".join(recs))
        else:
            write(text if text.endswith("\n") or fmt == "cobol" else text + "\n")
        first = False
    if fmt == "json" and policy.json_output == "document":
        write("]}")
    if fmt == "xml":
        write(tail)


# ================================================================== the worker
class Worker:
    def __init__(self):
        self.base = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def claim(self, name: str) -> LargeFile | None:
        now = _now()
        with SessionLocal() as db:
            cands = db.scalars(select(LargeFile).where(or_(
                LargeFile.status == "waiting",
                (LargeFile.status == "paused") & (LargeFile.retry_at <= now),
                LargeFile.status.in_(("fetching", "running", "reconciling", "delivering"))
                & (LargeFile.claimed_until < now))).order_by(LargeFile.created_at).limit(10)).all()
        for c in cands:
            if c.source_kind == "folder" and not Path(c.source_ref).exists():
                continue                      # on another server's disk: that server takes it
            if c.source_kind in ("upload", "store") and not large_store.store().exists(c.source_ref):
                continue
            with SessionLocal() as db:
                got = db.execute(update(LargeFile).where(LargeFile.id == c.id, LargeFile.status == c.status,
                                                         or_(LargeFile.claimed_until.is_(None),
                                                             LargeFile.claimed_until == c.claimed_until))
                                 .values(claimed_by=name, claimed_until=now + timedelta(seconds=lease_seconds()),
                                         status="running" if c.status in ("waiting", "paused") else c.status,
                                         started_at=c.started_at or now)).rowcount
                db.commit()
            if got == 1:
                with SessionLocal() as db:
                    lf = db.get(LargeFile, c.id)
                    db.expunge(lf)
                    return lf
        return None

    def _run(self, name: str) -> None:
        while not self._stop.is_set():
            try:
                from . import licence
                lf = self.claim(name) if licence.active() else None   # paused without a valid licence (item 11)
            except Exception:  # noqa: BLE001
                log.exception("large files: claiming failed")
                lf = None
            if lf is None:
                wake.wait(5)
                wake.clear()
                continue
            process(lf, name)

    def start(self, n: int | None = None) -> None:
        n = _env_int("UT_LARGE_FILE_WORKERS", 1) if n is None else n
        if self._threads or n <= 0:
            return
        self._stop.clear()
        for i in range(n):
            t = threading.Thread(target=self._run, args=(f"{self.base}/{i}",), name=f"parley-large-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        wake.set()
        self._threads = []


wake = threading.Event()
workers = Worker()


def _renew(lf: LargeFile, worker: str) -> None:
    """Extend the lease; stop if a person cancelled the file or another instance took it over."""
    with SessionLocal() as db:
        cur = db.get(LargeFile, lf.id)
        if cur.status == "cancelled":
            raise Stop("cancelled")
        if cur.claimed_by != worker:
            raise _LostLease()
        cur.claimed_until = _now() + timedelta(seconds=lease_seconds())
        db.commit()


class _LostLease(Exception):
    pass


def _pinned(lf: LargeFile):
    from .registry import registry
    return registry.parse_text(lf.config_text)


def process(lf: LargeFile, worker: str = "inline") -> None:
    """Take a file as far as it can go now: prepare, chunks from the checkpoint, reconcile, deliver."""
    integ = _pinned(lf)
    try:
        reading_done = lf.totals is not None            # set when the last chunk has been read
        if not reading_done and not lf.chunks_done:
            _prepare(lf, integ)
            _set(lf, status="running")
            _event(lf.message_id, "large_file_started", f"SHA-256 {lf.sha256}; chunks of "
                                                        f"{integ.large_file.chunk_records} records")
        if not reading_done:
            _set(lf, status="running")
            _chunks(lf, integ, worker)
            _set(lf, totals={})                         # every chunk read: from now on, reconcile and deliver
        _reconcile(lf, integ)                           # always before delivering, also after a resume
        _deliver(lf, integ, worker)
        _finish(lf, integ)
    except _LostLease:
        log.warning("large file %s: another instance took it over", lf.id)
    except Pause as e:
        _set(lf, status="paused", error=str(e), retry_at=_now() + timedelta(seconds=e.seconds), claimed_by=None,
             claimed_until=None)
        _event(lf.message_id, "large_file_paused", str(e))
    except PartlyDelivered as e:
        _fail(lf, "partly_delivered", str(e))
    except Stop as e:
        if str(e) == "cancelled":
            _event(lf.message_id, "large_file_cancelled", "cancelled")
            return
        _fail(lf, "failed", str(e))
    except Exception as e:  # noqa: BLE001 - recorded, resumable by a person
        log.exception("large file %s failed", lf.id)
        _fail(lf, "failed", f"{type(e).__name__}: {e}")


def _fail(lf: LargeFile, status: str, why: str) -> None:
    _set(lf, status=status, error=why[:2000], finished_at=_now(), claimed_by=None, claimed_until=None)
    with SessionLocal() as db:
        m = db.get(Message, lf.message_id) if lf.message_id else None
        if m is not None:
            m.status, m.error_stage, m.error, m.completed_at = "failed", "large_file", why[:1000], _now()
            db.add(MessageEvent(message_id=m.id, event="failed", detail=f"large file {status}: {why}"[:1000]))
            db.commit()
    _audit("system", f"large_file.{status}", lf, {"error": why[:300]})


def _checkpoint(lf: LargeFile) -> LargeFileChunk | None:
    with SessionLocal() as db:
        c = db.scalar(select(LargeFileChunk).where(LargeFileChunk.file_id == lf.id)
                      .order_by(LargeFileChunk.seq.desc()).limit(1))
        if c is not None:
            db.expunge(c)
        return c


def _chunks(lf: LargeFile, integ, worker: str) -> None:
    policy, fmt, opts = integ.large_file, integ.source.format, integ.source.options or {}
    spec = integ.request_spec()
    last = _checkpoint(lf)
    start, first_line, seq, skip = 0, 1, 1, 0
    fixed = fmt == "cobol" and not opts.get("line_sequential")
    if last is not None:
        start, seq = last.end_offset, last.seq + 1
        first_line = last.first_line + last.records if fixed else 0
        skip = lf.records_in
        _event(lf.message_id, "large_file_resumed", f"from chunk {seq} (after record {lf.records_in})")
    with _open_source(lf, integ) as f:
        if last is not None and not fixed and fmt != "xml":
            first_line = _line_after(f, last)
        it = large_split.chunks(f, fmt, opts, policy, start=start, first_line=first_line or 1, seq=seq,
                                skip_records=skip if fmt == "xml" else 0)
        for chunk in it:
            _check_space(0)
            res = _Result()
            if chunk.records:
                _run_records(integ, spec, fmt, chunk, list(range(len(chunk.records))), res)
            bad = [{"line": b.line, "stage": "read", "reason": b.reason} for b in chunk.bad] + res.bad
            bad.sort(key=lambda b: b["line"])
            n_in = len(chunk.records) + len(chunk.bad)
            out_text = json.dumps(res.outputs, ensure_ascii=False)     # one or more complete target documents
            key = f"files/{lf.id}/chunk-{chunk.seq:07d}"
            with large_store.store().open_write(key) as w:
                w.write(out_text.encode("utf-8"))
            totals = {k: {"input": str(v["input"]), "output": str(v["output"])} for k, v in res.totals.items()}
            records_in = lf.records_in + n_in
            records_bad = lf.records_bad + len(bad)
            with SessionLocal() as db:
                db.add(LargeFileChunk(file_id=lf.id, seq=chunk.seq, start_offset=chunk.start, end_offset=chunk.end,
                                      first_line=chunk.first_line, records=n_in, ok=res.ok, bad=len(bad),
                                      totals={"control": totals, "errors": bad}, output_ref=key,
                                      output_sha256=hashlib.sha256(out_text.encode()).hexdigest(),
                                      delivered=False, created_at=_now()))
                db.execute(update(LargeFile).where(LargeFile.id == lf.id).values(
                    chunks_done=LargeFile.chunks_done + 1, records_in=records_in,
                    records_ok=LargeFile.records_ok + res.ok, records_bad=records_bad,
                    bytes_done=chunk.end if fmt != "xml" else LargeFile.bytes_done))
                db.commit()
            lf.records_in, lf.records_bad, lf.records_ok = records_in, records_bad, lf.records_ok + res.ok
            lf.chunks_done += 1
            _limits(lf, policy, bad, final=False)
            _renew(lf, worker)
            if policy.deliver == "as_processed" and integ.outbound.type not in FILE_TARGETS:
                _deliver_chunks(lf, integ, worker)


def _line_after(f, last) -> int:
    """Line-based formats: the line number after the checkpoint (lines inside quoted values count)."""
    f.seek(last.start_offset)
    data = f.read(last.end_offset - last.start_offset)
    return last.first_line + data.count(b"\n")


def _limits(lf: LargeFile, policy, new_bad: list, final: bool) -> None:
    if new_bad and policy.on_bad_record == "reject_file":
        b = new_bad[0]
        raise Stop(f"rejected: line {b['line']} is a bad record ({b['reason'][:200]}); "
                   "large_file.on_bad_record is reject_file, so nothing is delivered")
    if policy.max_bad_records is not None and lf.records_bad > policy.max_bad_records:
        raise Stop(f"{lf.records_bad} bad records, more than large_file.max_bad_records ({policy.max_bad_records}); "
                   "see the error report")
    if lf.records_in and (final or lf.records_in >= 10000):
        share = 100 * lf.records_bad / lf.records_in
        if share > policy.max_bad_percent:
            raise Stop(f"{lf.records_bad} of {lf.records_in} records are bad ({share:.3f}%), more than "
                       f"large_file.max_bad_percent ({policy.max_bad_percent}%); see the error report")


def _all_chunks(lf_id: str) -> list[LargeFileChunk]:
    with SessionLocal() as db:
        rows = db.scalars(select(LargeFileChunk).where(LargeFileChunk.file_id == lf_id)
                          .order_by(LargeFileChunk.seq)).all()
        for r in rows:
            db.expunge(r)
        return rows


def _reconcile(lf: LargeFile, integ) -> None:
    _set(lf, status="reconciling")
    chunks = _all_chunks(lf.id)
    n_in = sum(c.records for c in chunks)
    ok = sum(c.ok for c in chunks)
    bad = sum(c.bad for c in chunks)
    if n_in != ok + bad:
        raise Stop(f"reconciliation: {n_in} records read but {ok} accepted + {bad} rejected")
    totals: dict[str, dict[str, Decimal]] = {}
    for c in chunks:
        for k, v in ((c.totals or {}).get("control") or {}).items():
            t = totals.setdefault(k, {"input": Decimal(0), "output": Decimal(0)})
            t["input"] += Decimal(v["input"])
            t["output"] += Decimal(v["output"])
    lf.records_in, lf.records_ok, lf.records_bad = n_in, ok, bad
    _limits(lf, integ.large_file, [], final=True)
    mismatch = [f"{k}: {v['input']} in, {v['output']} out" for k, v in totals.items() if v["input"] != v["output"]]
    _set(lf, totals={k: {"input": str(v["input"]), "output": str(v["output"]), "match": v["input"] == v["output"]}
                     for k, v in totals.items()}, records_in=n_in, records_ok=ok, records_bad=bad)
    if mismatch:
        raise Stop("reconciliation: control totals differ (" + "; ".join(mismatch) + "); nothing delivered")
    _event(lf.message_id, "large_file_reconciled",
           f"{n_in} records: {ok} accepted, {bad} rejected" + (f"; totals {', '.join(totals)} match" if totals else ""))
    _set(lf, status="delivering")


def _content_type(integ) -> str:
    from .transform import formats
    return formats.content_type(integ.target.format, integ.target.options)


def _outputs(c) -> list[str]:
    with large_store.store().open_read(c.output_ref) as r:
        return json.loads(r.read().decode("utf-8") or "[]")


def _pieces(chunks) -> Any:
    for c in chunks:
        yield from _outputs(c)


def _deliver(lf: LargeFile, integ, worker: str) -> None:
    _set(lf, status="delivering")
    ep = integ.outbound
    if ep.type not in FILE_TARGETS:
        _deliver_chunks(lf, integ, worker)
        return
    chunks = _all_chunks(lf.id)
    ctype = _content_type(integ)
    from .connectors import body_bytes
    if ep.type == "none":
        key = f"files/{lf.id}/output"
        with large_store.store().open_write(key) as w:
            combine(integ, _pieces(chunks), lambda s: w.write(body_bytes(s, ctype)))
        _set(lf, output_ref=key)
        return
    from .connectors.folder import _name
    name = _name(ep.filename, ctype, {"X-Correlation-Id": Path(lf.name).stem[:60] or lf.id})
    h = hashlib.sha256()

    def emit(writer):
        def w(s):
            b = body_bytes(s, ctype)
            h.update(b)
            writer(b)
        combine(integ, _pieces(chunks), w)

    for attempt in range(integ.large_file.delivery_retries + 1):
        try:
            if ep.type == "folder":
                _write_folder(ep, name, emit)
            else:
                _write_sftp(ep, name, emit)
            break
        except _AlreadyThere:
            raise Stop(f"{name} already exists at the target; not overwritten") from None
        except Exception as e:  # noqa: BLE001
            if attempt >= integ.large_file.delivery_retries:
                raise Pause(f"delivering {name} failed {attempt + 1} times: {e}", 300) from e
            time.sleep(min(2 ** attempt, 60))
            h = hashlib.sha256()
    _set(lf, output_ref=f"{ep.type}:{name}", chunks_delivered=len(chunks))
    _event(lf.message_id, "delivered", f"{ep.type}: {name} (SHA-256 {h.hexdigest()})")


class _AlreadyThere(Exception):
    pass


def _write_folder(ep, name: str, emit) -> None:
    from .connectors.folder import resolve_dir
    d = resolve_dir(ep.path)
    final, tmp = d / name, d / f".{name}.part"
    if final.exists():
        raise _AlreadyThere()
    with open(tmp, "wb") as f:
        emit(f.write)
    os.replace(tmp, final)


def _write_sftp(ep, name: str, emit) -> None:
    import posixpath

    from .connectors.sftp import _Session, _exists
    with _Session(ep) as s:
        folder = ep.path or "."
        final, tmp = posixpath.join(folder, name), posixpath.join(folder, f".{name}.part")
        if _exists(s.sftp, final):
            raise _AlreadyThere()
        h = hashlib.sha256()
        with s.sftp.open(tmp, "wb") as f:
            f.set_pipelined(True)

            def w(b):
                h.update(b)
                f.write(b)
            emit(w)
        s.sftp.rename(tmp, final)
        if ep.checksum_file:
            with s.sftp.open(final + ".sha256", "w") as f:
                f.write(f"{h.hexdigest()}  {name}\n")


def _deliver_chunks(lf: LargeFile, integ, worker: str) -> None:
    """API, queue or database targets: each chunk's output in order, retried with back-off."""
    from .connectors import DeliveryError, deliver
    ctype = _content_type(integ)
    st = large_store.store()
    for c in _all_chunks(lf.id):
        if c.delivered or not c.ok:
            continue
        err = None
        for k, body in enumerate(_outputs(c), 1):
            headers = {"X-Correlation-Id": f"{lf.id}-{c.seq}-{k}", "X-Parley-File": lf.id,
                       "X-Parley-File-Name": lf.name, "X-Parley-Chunk": f"{c.seq}.{k}"}
            for attempt in range(integ.large_file.delivery_retries + 1):
                try:
                    deliver(integ.outbound, body, ctype, headers)
                    err = None
                    break
                except DeliveryError as e:
                    err = e
                    if not e.retryable:
                        break
                    time.sleep(min(2 ** attempt, 60))
            if err is not None:
                break
        if err is not None:
            raise PartlyDelivered(f"chunk {c.seq} (lines from {c.first_line}) could not be delivered: {err}; "
                                  f"chunks before it were delivered. Resume when the target is back")
        with SessionLocal() as db:
            db.execute(update(LargeFileChunk).where(LargeFileChunk.file_id == lf.id, LargeFileChunk.seq == c.seq)
                       .values(delivered=True))
            db.execute(update(LargeFile).where(LargeFile.id == lf.id)
                       .values(chunks_delivered=LargeFile.chunks_delivered + 1))
            db.commit()
        _renew(lf, worker)


def _finish(lf: LargeFile, integ) -> None:
    now = _now()
    with SessionLocal() as db:
        cur = db.get(LargeFile, lf.id)
        cur.status, cur.finished_at, cur.error, cur.claimed_by, cur.claimed_until = "completed", now, None, None, None
        m = db.get(Message, lf.message_id) if lf.message_id else None
        if m is not None:
            m.status = "delivered" if integ.outbound.type != "none" else "transformed"
            m.completed_at = now
            m.attempts = 1
            started = _aware(cur.started_at) or now
            m.duration_ms = round((now - started).total_seconds() * 1000, 1)
            db.add(MessageEvent(message_id=m.id, event="large_file_completed",
                                detail=f"{cur.records_in} records, {cur.records_ok} delivered, {cur.records_bad} "
                                       f"rejected, {cur.chunks_done} chunks"))
        db.commit()
        lf.status = "completed"
    _audit("system", "large_file.completed", lf, {"records": lf.records_in, "rejected": lf.records_bad})
    _archive_source(lf, integ, "processed")
    st = large_store.store()
    for c in _all_chunks(lf.id):                 # outputs are no longer needed; the report and output stay
        st.delete_prefix(c.output_ref)
    if lf.source_kind in ("store", "upload"):
        st.delete_prefix(lf.source_ref)


def _archive_source(lf: LargeFile, integ, folder: str) -> None:
    ep = integ.inbound
    try:
        if lf.source_kind == "folder":
            p = Path(lf.source_ref)
            if p.exists():
                d = p.parent / (ep.archive if folder == "processed" else "failed")
                d.mkdir(exist_ok=True)
                os.replace(p, d / p.name)
                side = Path(lf.source_ref + ".sha256")
                if side.exists():
                    os.replace(side, d / side.name)
                if integ.large_file.done_marker and Path(lf.source_ref + integ.large_file.done_marker).exists():
                    Path(lf.source_ref + integ.large_file.done_marker).unlink()
        elif ep.type == "sftp" and lf.source_kind == "store":
            import posixpath

            from .connectors.sftp import _ensure_dir, _Session
            with _Session(ep) as s:
                src = posixpath.join(ep.path or ".", lf.name)
                d = posixpath.join(ep.path or ".", ep.archive if folder == "processed" else "failed")
                _ensure_dir(s.sftp, d)
                s.sftp.rename(src, posixpath.join(d, lf.name))
    except Exception:  # noqa: BLE001 - archiving is tidy-up; the file is done either way
        log.warning("large file %s: could not move the source to %s", lf.id, folder, exc_info=True)


# ================================================================== people
def cancel(file_id: str, user: str) -> dict:
    with SessionLocal() as db:
        lf = db.get(LargeFile, file_id)
        if lf is None:
            raise KeyError(file_id)
        if lf.status in ("completed", "cancelled"):
            raise ValueError(f"the file is already {lf.status}")
        lf.status, lf.finished_at, lf.claimed_by, lf.claimed_until = "cancelled", _now(), None, None
        db.commit()
        db.refresh(lf)
        db.expunge(lf)
    _audit(user, "large_file.cancelled", lf, {})
    with SessionLocal() as db:
        m = db.get(Message, lf.message_id) if lf.message_id else None
        if m is not None and m.status not in ("delivered", "transformed"):
            m.status, m.error_stage, m.error, m.completed_at = "failed", "large_file", f"cancelled by {user}", _now()
            db.commit()
    return detail(file_id)


def resume(file_id: str, user: str, redeliver_from: int | None = None) -> dict:
    """Carry on from the last checkpoint (failed, paused or partly delivered), optionally delivering again from
    chunk N (API targets) after a target lost what it received."""
    with SessionLocal() as db:
        lf = db.get(LargeFile, file_id)
        if lf is None:
            raise KeyError(file_id)
        if lf.status not in ("failed", "partly_delivered", "paused"):
            raise ValueError(f"only failed, paused or partly delivered files can be resumed (this one is {lf.status})")
        if lf.claimed_by == CLEANED:
            raise ValueError("this file's stored data was removed after large_file.keep_days; send the file again")
        lf.status = "waiting"                     # carries on reading if it wasn't finished, then reconciles
        lf.error, lf.retry_at, lf.finished_at = None, None, None
        lf.claimed_by, lf.claimed_until = None, _now() - timedelta(seconds=1)
        if redeliver_from:
            db.execute(update(LargeFileChunk).where(LargeFileChunk.file_id == file_id,
                                                    LargeFileChunk.seq >= redeliver_from).values(delivered=False))
        db.commit()
        m = db.get(Message, lf.message_id) if lf.message_id else None
        if m is not None:
            m.status, m.error, m.error_stage, m.completed_at = "received", None, None, None
            db.commit()
    _audit(user, "large_file.resumed", lf, {"redeliver_from": redeliver_from})
    _event(lf.message_id, "large_file_resume_requested", f"by {user}")
    wake.set()
    return detail(file_id)


def _public(lf: LargeFile) -> dict:
    pct = None
    if lf.size and lf.bytes_done:                 # XML files are counted in records: no percentage
        pct = round(min(100.0, 100 * lf.bytes_done / lf.size), 1)
    eta = None
    started = _aware(lf.started_at)
    if pct and 0 < pct < 100 and started and lf.status == "running":
        spent = (_now() - started).total_seconds()
        eta = round(spent * (100 - pct) / pct)
    iso = lambda d: _aware(d).isoformat() if d else None  # noqa: E731
    return {"id": lf.id, "integration": lf.integration_id, "message_id": lf.message_id, "name": lf.name,
            "size": lf.size, "sha256": lf.sha256, "source": lf.source_kind, "status": lf.status,
            "progress_percent": 100.0 if lf.status == "completed" else pct, "eta_seconds": eta,
            "chunks_done": lf.chunks_done, "chunks_delivered": lf.chunks_delivered,
            "records_in": lf.records_in, "records_ok": lf.records_ok, "records_bad": lf.records_bad,
            "totals": lf.totals, "duplicate_of": lf.duplicate_of, "error": lf.error, "output": lf.output_ref,
            "created_at": iso(lf.created_at), "started_at": iso(lf.started_at), "finished_at": iso(lf.finished_at),
            "retry_at": iso(lf.retry_at), "processing_by": lf.claimed_by}


def list_files(integration: str | None = None, status: str | None = None, limit: int = 100) -> list[dict]:
    with SessionLocal() as db:
        q = select(LargeFile).order_by(LargeFile.created_at.desc()).limit(max(1, min(limit, 500)))
        if integration:
            q = q.where(LargeFile.integration_id == integration)
        if status:
            q = q.where(LargeFile.status == status)
        return [_public(x) for x in db.scalars(q).all()]


def detail(file_id: str) -> dict:
    with SessionLocal() as db:
        lf = db.get(LargeFile, file_id)
        if lf is None:
            raise KeyError(file_id)
        out = _public(lf)
        chunks = db.scalars(select(LargeFileChunk).where(LargeFileChunk.file_id == file_id)
                            .order_by(LargeFileChunk.seq.desc()).limit(20)).all()
        out["last_chunks"] = [{"seq": c.seq, "first_line": c.first_line, "records": c.records, "ok": c.ok,
                               "bad": c.bad, "delivered": c.delivered} for c in chunks]
        out["policy"] = _pinned(lf).large_file.model_dump()
    return out


def error_report(file_id: str):
    """CSV of every bad record: line, stage, reason (no record content: look it up in the source by line)."""
    yield "line,stage,reason\r\n"
    with SessionLocal() as db:
        for c in db.scalars(select(LargeFileChunk).where(LargeFileChunk.file_id == file_id)
                            .order_by(LargeFileChunk.seq)).all():
            buf = io.StringIO()
            w = csv.writer(buf)
            for e in (c.totals or {}).get("errors") or []:
                w.writerow([e["line"], e["stage"], e["reason"]])
            yield buf.getvalue()


def output_stream(file_id: str):
    with SessionLocal() as db:
        lf = db.get(LargeFile, file_id)
    if lf is None or not lf.output_ref or ":" in lf.output_ref:
        raise KeyError(file_id)
    with large_store.store().open_read(lf.output_ref) as r:
        yield from large_store.iter_read(r)


def cleanup() -> int:
    """Delete outputs of finished files older than their keep_days (hourly job)."""
    from .registry import registry
    n = 0
    with SessionLocal() as db:
        rows = db.scalars(select(LargeFile).where(
            LargeFile.status.in_(FINAL), LargeFile.finished_at.isnot(None),
            or_(LargeFile.claimed_by.is_(None), LargeFile.claimed_by != CLEANED))).all()
        for lf in rows:
            integ = registry.get(lf.integration_id)
            keep = integ.large_file.keep_days if integ else 7
            if _aware(lf.finished_at) < _now() - timedelta(days=keep):
                large_store.store().delete_prefix(f"files/{lf.id}")
                if lf.source_kind == "upload":
                    large_store.store().delete_prefix(lf.source_ref)
                lf.claimed_by = CLEANED                  # done once: not listed again every hour
                if (lf.output_ref or "").startswith("files/"):
                    lf.output_ref = None                 # nothing left to download
                n += 1
        db.commit()
    return n


# ================================================================== folder / SFTP pick-up
def discover(integ, state, listing: list[tuple[str, int, float]], exists: Callable[[str], bool],
             source_kind: str) -> int:
    """listing: (path, size, mtime) of candidate files. A file is registered once its size is the same as at the
    previous look and it is older than min_age_seconds (and its done marker / checksum file is there if asked)."""
    p = integ.large_file
    try:
        seen = json.loads(state.watermark or "{}")
        if not isinstance(seen, dict):
            seen = {}
    except ValueError:
        seen = {}
    now, n, new_seen = time.time(), 0, {}
    with SessionLocal() as db:
        known = set(db.scalars(select(LargeFile.source_ref).where(
            LargeFile.integration_id == integ.id, LargeFile.status.notin_(("completed", "cancelled")))).all())
    for path, size, mtime in listing:
        if path in known or path.endswith(".sha256") or (p.done_marker and path.endswith(p.done_marker)):
            continue
        new_seen[path] = size
        stable = seen.get(path) == size and now - mtime >= integ.inbound.min_age_seconds
        if not stable:
            continue
        if p.done_marker and not exists(path + p.done_marker):
            continue
        if p.require_checksum and not exists(path + ".sha256"):
            continue
        register(integ, source_kind, path, Path(path).name, size, "system")
        n += 1
    state.watermark = json.dumps(new_seen)[:100000]
    return n
