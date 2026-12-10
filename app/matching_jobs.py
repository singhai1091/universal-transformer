"""Matching two record lists with a review queue, golden records and a cross-reference (roadmap item 22)."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from . import audit, recordmatch
from .db import MatchJob, SessionLocal
from .transform import formats

MAX_ROWS = 50_000


def _rows(name: str, data: bytes, sheet: str | None = None) -> list[dict]:
    try:
        if name.lower().endswith((".xlsx", ".xlsm")):
            tree = formats.parse(data, "xlsx", {"sheet": sheet} if sheet else {})
        elif name.lower().endswith(".json"):
            tree = formats.parse(data, "json", {})
            tree = {"rows": tree if isinstance(tree, list) else tree.get("rows", [])}
        else:
            text = data.decode("utf-8-sig")
            head = text.split("\n", 1)[0]
            tree = formats.parse(text, "csv", {"delimiter": ";" if head.count(";") > head.count(",") else ","})
    except (formats.FormatError, UnicodeDecodeError, AttributeError) as e:
        raise HTTPException(422, f"Could not read {name}: {e}") from e
    rows = [r for r in tree.get("rows") or [] if isinstance(r, dict)]
    if not rows:
        raise HTTPException(422, f"{name} has no rows")
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"{name} has more than {MAX_ROWS} rows")
    return rows


def _summary(j: MatchJob) -> dict:
    pairs = j.result.get("pairs", [])
    count = lambda st: sum(1 for p in pairs if p["status"] == st)  # noqa: E731
    return {"id": j.id, "name": j.name, "left_name": j.left_name, "right_name": j.right_name,
            "left_rows": len(j.left_rows), "right_rows": len(j.right_rows), "matched": count("matched"),
            "accepted": count("accepted"), "review": count("review"), "rejected": count("rejected"),
            "left_unmatched": len(j.result.get("left_unmatched", [])),
            "right_unmatched": len(j.result.get("right_unmatched", [])),
            "created_by": j.created_by, "created_at": j.created_at.isoformat(), "config": j.config}


def create(user: str, ip: str | None, name: str, left: tuple[str, bytes], right: tuple[str, bytes],
           fields: list[dict], auto: float, review: float, left_key: str | None, right_key: str | None,
           survivorship: dict | None) -> dict:
    lrows, rrows = _rows(*left), _rows(*right)
    for f in fields:
        if not f.get("left"):
            raise HTTPException(422, "each field needs 'left' (and 'right' if the name differs)")
        if f.get("method", "text") not in ("text", "exact", "email", "phone", "date"):
            raise HTTPException(422, f"unknown method {f.get('method')} (text, exact, email, phone, date)")
    for key, rows, side in ((left_key, lrows, "left"), (right_key, rrows, "right")):
        if key and key not in rows[0]:
            raise HTTPException(422, f"{side} list has no column '{key}'")
    try:
        res = recordmatch.match(lrows, rrows, fields, auto, review)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    cfg = {"fields": fields, "auto": auto, "review": review, "left_key": left_key, "right_key": right_key,
           "survivorship": survivorship or {}}
    with SessionLocal() as db:
        j = MatchJob(name=name or f"{left[0]} vs {right[0]}", config=cfg, left_name=left[0], right_name=right[0],
                     left_rows=lrows, right_rows=rrows, result=res, created_by=user)
        db.add(j)
        db.commit()
        out = _summary(j)
    audit.record(user, "matching.job_created", str(out["id"]), {"matched": out["matched"], "review": out["review"]}, ip)
    return out


def _get(db, job_id: int) -> MatchJob:
    j = db.get(MatchJob, job_id)
    if not j:
        raise HTTPException(404, "No such matching job")
    return j


def list_jobs() -> list[dict]:
    with SessionLocal() as db:
        return [_summary(j) for j in db.scalars(select(MatchJob).order_by(MatchJob.id.desc()).limit(100))]


def detail(job_id: int, status: str | None = None) -> dict:
    with SessionLocal() as db:
        j = _get(db, job_id)
        out = _summary(j)
        lk, rk = j.config.get("left_key"), j.config.get("right_key")
        pairs = []
        for n, p in enumerate(j.result.get("pairs", [])):
            if status and p["status"] != status:
                continue
            pairs.append({"n": n, **p, "left_row": j.left_rows[p["left"]], "right_row": j.right_rows[p["right"]],
                          "left_id": j.left_rows[p["left"]].get(lk) if lk else p["left"] + 1,
                          "right_id": j.right_rows[p["right"]].get(rk) if rk else p["right"] + 1})
        out["pairs"] = pairs[:2000]
        return out


def decide(job_id: int, n: int, accept: bool, user: str, ip: str | None) -> dict:
    with SessionLocal() as db:
        j = _get(db, job_id)
        res = dict(j.result)
        pairs = [dict(p) for p in res.get("pairs", [])]
        if not 0 <= n < len(pairs):
            raise HTTPException(404, "No such pair")
        p = pairs[n]
        if p["status"] not in ("review", "accepted", "rejected"):
            raise HTTPException(409, "This pair was matched automatically")
        p.update(status="accepted" if accept else "rejected", decided_by=user,
                 decided_at=datetime.now(timezone.utc).isoformat())
        res["pairs"] = pairs
        j.result = res
        db.commit()
        out = _summary(j)
    audit.record(user, "matching.pair_" + ("accepted" if accept else "rejected"), f"{job_id}#{n}", None, ip)
    return out


def _linked(j: MatchJob) -> list[dict]:
    return [p for p in j.result.get("pairs", []) if p["status"] in ("matched", "accepted")]


def export(job_id: int, what: str = "pairs") -> tuple[str, str]:
    with SessionLocal() as db:
        j = _get(db, job_id)
        lk, rk = j.config.get("left_key"), j.config.get("right_key")
        buf = io.StringIO()
        if what == "golden":
            cols = list(dict.fromkeys([*j.left_rows[0].keys(), *j.right_rows[0].keys()]))
            w = csv.DictWriter(buf, fieldnames=["golden_id", "left_id", "right_id", *cols], extrasaction="ignore")
            w.writeheader()
            n = 0
            linked_r = set()
            for p in _linked(j):
                n += 1
                l, r = j.left_rows[p["left"]], j.right_rows[p["right"]]
                linked_r.add(p["right"])
                w.writerow({"golden_id": f"G{n:06d}", "left_id": l.get(lk) if lk else p["left"] + 1,
                            "right_id": r.get(rk) if rk else p["right"] + 1,
                            **recordmatch.golden(l, r, j.config.get("survivorship") or {}, cols)})
            linked_l = {p["left"] for p in _linked(j)}
            for i, l in enumerate(j.left_rows):
                if i not in linked_l:
                    n += 1
                    w.writerow({"golden_id": f"G{n:06d}", "left_id": l.get(lk) if lk else i + 1, **l})
            for i, r in enumerate(j.right_rows):
                if i not in linked_r:
                    n += 1
                    w.writerow({"golden_id": f"G{n:06d}", "right_id": r.get(rk) if rk else i + 1, **r})
        else:
            w = csv.writer(buf)
            w.writerow(["left_id", "right_id", "score", "status", "decided_by"])
            for p in j.result.get("pairs", []):
                w.writerow([j.left_rows[p["left"]].get(lk) if lk else p["left"] + 1,
                            j.right_rows[p["right"]].get(rk) if rk else p["right"] + 1,
                            p["score"], p["status"], p.get("decided_by", "")])
        return buf.getvalue(), f"matching-{job_id}-{what}.csv"


def xref(job_id: int, table: str, left_system: str, right_system: str, user: str, ip: str | None) -> dict:
    """Propose a cross-reference reference table: system, system_id -> golden_id (maker-checker)."""
    from . import reference_tables
    with SessionLocal() as db:
        j = _get(db, job_id)
        if j.result.get("pairs") and any(p["status"] == "review" for p in j.result["pairs"]):
            raise HTTPException(409, "Decide the pairs waiting for review first")
        lk, rk = j.config.get("left_key"), j.config.get("right_key")
        if not lk or not rk:
            raise HTTPException(422, "Set the id column of both lists (left_key, right_key) to build a cross-reference")
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["system", "system_id", "golden_id"])
        n = 0
        done_l, done_r = set(), set()
        for p in _linked(j):
            n += 1
            w.writerow([left_system, j.left_rows[p["left"]].get(lk), f"G{n:06d}"])
            w.writerow([right_system, j.right_rows[p["right"]].get(rk), f"G{n:06d}"])
            done_l.add(p["left"])
            done_r.add(p["right"])
        for i, l in enumerate(j.left_rows):
            if i not in done_l:
                n += 1
                w.writerow([left_system, l.get(lk), f"G{n:06d}"])
        for i, r in enumerate(j.right_rows):
            if i not in done_r:
                n += 1
                w.writerow([right_system, r.get(rk), f"G{n:06d}"])
    return reference_tables.propose_upload(user, ip, table, f"matching-{job_id}.csv", buf.getvalue().encode(),
                                           ["system", "system_id"], f"Cross-reference from matching job {job_id}",
                                           f"Golden ids from matching job {job_id} ({j.name})")
