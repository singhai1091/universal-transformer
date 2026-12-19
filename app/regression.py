"""Regression testing (roadmap item 28): before a change goes live, rerun real messages through it.

How a run works
- Take the integration's recent messages that still hold their input (default: the last 500 of 30 days;
  identical inputs are run once).
- Run each input through the LIVE configuration and through the PROPOSED one, without delivering anything:
  input checks, transformation and output checks, exactly as the pipeline does. For a router, the routes each
  message would take are compared.
- Compare the two results field by field. Comparing two fresh runs (not the stored output) means masked inputs,
  reference-table updates and partner replies can't cause false differences.
- Values that change on every run (the time of sending, generated ids) are found by running the live
  configuration twice and are left out, as are paths listed in `regression.ignore`.
- Saved test messages ("test cases") are compared with the output recorded when they were saved.

Each message ends up in one category: same · layout only (same values, different text) · different ·
newly failing · newly passing · still failing · failing differently. The verdict is
    breaking  a message that passed now fails, or a test case changed or fails;
    check     values differ;
    safe      everything is the same.

A change to a partner template is tested on every partner that extends it.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from . import settings as app_settings
from .db import Message, RegressionCase, RegressionRun, SessionLocal
from .schemas import Integration
from .security import get_setting

log = logging.getLogger("ut.regression")

ASYNC = True                 # tests switch this off to run inline
MAX_SAMPLE = 5000
MAX_RESULTS = 200            # differing messages kept per run
MAX_DIFFS = 20               # differences kept per message
PASSED = ("delivered", "transformed", "routed", "reviewed", "merging", "merged")
CATEGORIES = ("same", "layout", "different", "newly_failing", "newly_passing", "still_failing",
              "failing_differently")
LABELS = {"same": "same", "layout": "same values, different layout", "different": "different values",
          "newly_failing": "now fail", "newly_passing": "now pass", "still_failing": "still fail the same way",
          "failing_differently": "fail differently"}


class RegressionError(ValueError):
    pass


# ------------------------------------------------------------------ settings
def config() -> dict:
    def num(key: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(get_setting(key, str(default)) or default)))
        except ValueError:
            return default
    gate = get_setting("regression_gate", "warn") or "warn"
    return {"on_submit": get_setting("regression_on_submit", "true") != "false",
            "sample": num("regression_sample", 500, 10, MAX_SAMPLE),
            "days": num("regression_days", 30, 1, 365),
            "gate": gate if gate in ("off", "warn", "block") else "warn"}


# ------------------------------------------------------------------ running one input
def _route_plan(integ: Integration, raw: Any) -> list[str]:
    from .routing import keep_if, units
    from .transform import formats
    tree = formats.parse(raw, integ.source.format, integ.source.options)
    plan = []
    for idx, unit in units(tree, integ.routing.split):
        hit = False
        for rt in integ.routing.routes:
            if rt.when and not keep_if(unit, rt.when):
                continue
            plan.append(f"{'' if idx is None else f'item {idx}: '}{rt.to}")
            hit = True
            if integ.routing.mode == "first":
                break
        if not hit:
            plan.append(f"{'' if idx is None else f'item {idx}: '}(no route)")
    return plan


def outcome(integ: Integration, payload: str) -> dict:
    """What the integration makes of one stored input, without delivering it."""
    from . import validation
    from .transform import formats
    from .transform import TransformError, transform
    raw: Any = payload
    if integ.source.format in formats.BINARY:
        try:
            raw = base64.b64decode(payload)
        except ValueError:
            return {"ok": False, "stage": "parse", "error": "stored input is not valid base64"}
    reject = integ.validation.mode == "reject"
    try:
        if validation.active(integ):
            tree = validation.parse_input(integ, raw)
            s_err, r_err = validation.check_input(integ, raw, tree)
            for stage, errs in (("validation", s_err), ("rules", r_err)):
                if errs and reject:
                    return {"ok": False, "stage": stage, "error": "; ".join(errs[:5])}
        pure_router = bool(integ.routing and integ.routing.routes) and not integ.mapping \
            and integ.outbound.type == "none" and not integ.xslt.pre
        if pure_router:
            return {"ok": True, "routes": _route_plan(integ, raw)}
        from .registry import registry as _registry
        r = transform(raw, integ.request_spec(), _registry.dir)
        if validation.active(integ):
            s_err, r_err = validation.check_output(integ, r.output, r.tree)
            for stage, errs in (("output_validation", s_err), ("output_rules", r_err)):
                if errs and reject:
                    return {"ok": False, "stage": stage, "error": "; ".join(errs[:5])}
        data = r.output.encode() if isinstance(r.output, str) else bytes(r.output or b"")
        out = {"ok": True, "values": flatten(r.tree), "text_hash": hashlib.sha256(data).hexdigest()}
        if integ.routing and integ.routing.routes:
            out["routes"] = _route_plan(integ, raw)
        return out
    except TransformError as e:
        return {"ok": False, "stage": e.stage, "error": str(e)[:500]}
    except Exception as e:  # noqa: BLE001 - any failure is a result to compare, not a crash
        return {"ok": False, "stage": "transform", "error": f"{type(e).__name__}: {str(e)[:400]}"}


def flatten(tree: Any, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(tree, dict):
        for k, v in tree.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(tree, list):
        for i, v in enumerate(tree):
            out.update(flatten(v, f"{prefix}[{i}]"))
        if not tree:
            out[prefix] = "[]"
    else:
        out[prefix or "(value)"] = "" if tree is None else str(tree)
    return out


def _general(path: str) -> str:
    return re.sub(r"\[\d+\]", "[*]", path)


def _masked(path: str, value: str | None, mask_fields: list[str]) -> str | None:
    """mask_fields: ***; protected fields (listed with a "~" prefix): shown masked like on screen (item 32)."""
    if value is None:
        return None
    leaf = re.split(r"[.\[]", _general(path).replace("[*]", ""))[-1].lstrip("@#").lower()
    names = {m.lower() for m in mask_fields}
    if leaf in names:
        return "***"
    if "~" + leaf in names:
        from . import protect
        return protect.display(value)
    return value[:200]


def diff_values(a: dict, b: dict, ignore: set[str], mask_fields: list[str]) -> list[dict]:
    out = []
    for path in sorted(set(a) | set(b)):
        if _general(path) in ignore or path in ignore:
            continue
        if a.get(path) != b.get(path):
            out.append({"path": path, "before": _masked(path, a.get(path), mask_fields),
                        "after": _masked(path, b.get(path), mask_fields)})
    return out


def compare(old: dict, new: dict, ignore: set[str], mask_fields: list[str]) -> tuple[str, list[dict]]:
    if old["ok"] and not new["ok"]:
        return "newly_failing", []
    if not old["ok"] and new["ok"]:
        return "newly_passing", []
    if not old["ok"]:
        same = old.get("stage") == new.get("stage") and old.get("error") == new.get("error")
        return ("still_failing" if same else "failing_differently"), []
    diffs = diff_values(old.get("values") or {}, new.get("values") or {}, ignore, mask_fields)
    if old.get("routes") != new.get("routes"):
        diffs.append({"path": "(routes)", "before": "; ".join(old.get("routes") or []) or "none",
                      "after": "; ".join(new.get("routes") or []) or "none"})
    if diffs:
        return "different", diffs
    if old.get("text_hash") != new.get("text_hash") and not ignore:
        return "layout", []
    return "same", []


# ------------------------------------------------------------------ choosing the messages and configurations
def samples(integration_id: str, sample: int, days: int) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with SessionLocal() as db:
        rows = db.execute(select(Message.id, Message.request_payload, Message.status, Message.created_at)
                          .where(Message.integration_id == integration_id, Message.created_at >= since,
                                 Message.request_payload.is_not(None), Message.payload_purged_at.is_(None),
                                 Message.channel != "test")
                          .order_by(Message.created_at.desc()).limit(sample * 3)).all()
    seen, out = set(), []
    for mid, payload, status, at in rows:
        h = hashlib.sha256(payload.encode()).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        from . import protect
        out.append({"id": mid, "payload": protect.reveal(payload, "clear"), "status": status,
                    "at": at.isoformat() if at else None})
        if len(out) >= sample:
            break
    return out


def _parse_raw(text: str) -> dict:
    import yaml
    raw = yaml.safe_load(text)
    if not isinstance(raw, dict):
        raise RegressionError("The proposed configuration is not a mapping")
    return raw


def _resolve_with(raw: dict, overrides: dict[str, dict]) -> Integration:
    """A partner's configuration with a proposed template in place of the live one."""
    from . import templates
    from .registry import Registry, registry
    chain = [registry._raw(p) for p in registry._chain(raw)]
    chain = [overrides.get(str(c.get("id")), c) for c in chain]
    merged: dict = {}
    for base in reversed(chain):
        merged = templates.merge(merged, base) if merged else dict(base)
    merged.pop("template", None)
    resolved = templates.finish(templates.merge(merged, raw))
    resolved.pop("extends", None)
    return Registry.parse_dict(resolved)


def pairs(integration_id: str, proposed_text: str) -> list[tuple[Integration, Integration]]:
    """(live, proposed) for the integration, or for every partner when it is a template."""
    from .registry import Registry, registry
    live = registry.get(integration_id)
    if live is None:
        return []
    raw = _parse_raw(proposed_text)
    if not live.template:
        return [(live, Registry.parse_text(proposed_text))]
    out = []
    for integ, path, err in registry.all():
        if err or integ is None or integ.template:
            continue
        praw = registry._raw(path)
        if integration_id in {str(registry._raw(p).get("id")) for p in registry._chain(praw)}:
            out.append((integ, _resolve_with(dict(praw), {integration_id: raw})))
    return out


# ------------------------------------------------------------------ a run
def _static_volatile(integ: Integration) -> set[str]:
    """Targets the configuration fills with the current time or a generated id."""
    out: set[str] = set()
    spec = integ.request_spec() or {}
    for r in ((spec.get("mapping") or {}).get("fields") or []):
        if not isinstance(r, dict) or not r.get("to"):
            continue
        tf = r.get("transform")
        tfs = tf if isinstance(tf, list) else [tf]
        if any(isinstance(t, str) and (t == "now" or t.startswith(("now:", "uuid"))) for t in tfs) \
                or re.search(r"\b(now|today|uuid)\s*\(", str(r.get("calc") or "")):
            out.add(_general(str(r["to"])))
    return out


def _volatile(live: Integration, rows: list[dict]) -> set[str]:
    vol: set[str] = _static_volatile(live)
    for r in rows[:3]:
        a, b = outcome(live, r["payload"]), outcome(live, r["payload"])
        if a["ok"] and b["ok"]:
            vol |= {_general(d["path"]) for d in diff_values(a["values"], b["values"], set(), [])}
    return vol


def run_pair(live: Integration, new: Integration, sample: int, days: int, rows: list[dict] | None = None,
             tick=None) -> dict:
    rows = samples(live.id, sample, days) if rows is None else rows
    ignore = {_general(p) for p in (new.regression.ignore if new.regression else [])}
    vol = _volatile(live, rows)
    counts = dict.fromkeys(CATEGORIES, 0)
    results = []
    for r in rows:
        if tick:
            tick()
        old, nw = outcome(live, r["payload"]), outcome(new, r["payload"])
        cat, diffs = compare(old, nw, ignore | vol, new.mask_fields + ["~" + f for f in _pf(new)])
        counts[cat] += 1
        if cat != "same" and len(results) < MAX_RESULTS:
            item = {"message_id": r["id"], "integration": live.id, "category": cat, "received": r["at"],
                    "diffs": diffs[:MAX_DIFFS], "more_diffs": max(0, len(diffs) - MAX_DIFFS)}
            if not old["ok"]:
                item["before_error"] = f"{old.get('stage')}: {old.get('error')}"[:300]
            if not nw["ok"]:
                item["after_error"] = f"{nw.get('stage')}: {nw.get('error')}"[:300]
            results.append(item)
    cases = run_cases(new, ignore | vol)
    return {"integration": live.id, "sampled": len(rows), "counts": counts, "results": results,
            "cases": cases, "volatile": sorted(vol), "ignored": sorted(ignore)}


def verdict(counts: dict, cases: dict) -> str:
    if counts.get("newly_failing") or cases.get("changed") or cases.get("failing"):
        return "breaking"
    if counts.get("different") or counts.get("failing_differently"):
        return "check"
    return "safe"


def headline(summary: dict) -> str:
    c, n = summary["counts"], summary["sampled"]
    if not n and not summary["cases"]["total"]:
        return "No stored messages to test with yet."
    parts = [f"{c['same'] + c['layout']:,} same"]
    for k in ("different", "newly_failing", "newly_passing", "failing_differently"):
        if c.get(k):
            parts.append(f"{c[k]:,} {LABELS[k]}")
    text = f"Tested on {n:,} recent message(s): " + ", ".join(parts) + "."
    if c.get("still_failing"):
        text += f" {c['still_failing']:,} failed before and still fail the same way."
    ct = summary["cases"]
    if ct["total"]:
        text += f" Test cases: {ct['passed']} of {ct['total']} unchanged."
    return text


def run(integration_id: str, proposed_text: str, *, change_id: int | None = None, user: str | None = None,
        sample: int | None = None, days: int | None = None, run_id: int | None = None) -> RegressionRun:
    cfg = config()
    sample = max(1, min(MAX_SAMPLE, sample or cfg["sample"]))
    days = max(1, min(365, days or cfg["days"]))
    with SessionLocal() as db:
        rr = db.get(RegressionRun, run_id) if run_id else None
        if rr is None:
            rr = RegressionRun(integration_id=integration_id, change_id=change_id, created_by=user)
            db.add(rr)
        rr.status, rr.started_at = "running", datetime.now(timezone.utc)
        db.commit()
        rid = rr.id
    try:
        prs = pairs(integration_id, proposed_text)
        todo = [(live, new, samples(live.id, sample, days)) for live, new in prs]
        total = sum(len(rows) for _, _, rows in todo)
        state = {"done": 0}

        def tick() -> None:
            state["done"] += 1
            if state["done"] % 25 == 1 or state["done"] == total:
                _progress(rid, state["done"], total)
        _progress(rid, 0, total)
        parts = [run_pair(live, new, sample, days, rows, tick) for live, new, rows in todo]
        counts = dict.fromkeys(CATEGORIES, 0)
        cases = {"total": 0, "passed": 0, "changed": 0, "failing": 0, "results": []}
        results: list[dict] = []
        for p in parts:
            for k in CATEGORIES:
                counts[k] += p["counts"][k]
            for k in ("total", "passed", "changed", "failing"):
                cases[k] += p["cases"][k]
            cases["results"] += p["cases"]["results"]
            results += p["results"]
        summary = {"sampled": sum(p["sampled"] for p in parts), "counts": counts,
                   "cases": {k: v for k, v in cases.items() if k != "results"},
                   "integrations": [{"id": p["integration"], "sampled": p["sampled"], "counts": p["counts"]}
                                    for p in parts],
                   "volatile": sorted({v for p in parts for v in p["volatile"]}),
                   "ignored": sorted({v for p in parts for v in p["ignored"]}),
                   "sample_size": sample, "days": days, "template": len(parts) != 1 or (
                       bool(prs) and prs[0][0].id != integration_id)}
        if not prs:
            summary["note"] = "New integration: there are no earlier messages to compare with."
        summary["verdict"] = verdict(counts, summary["cases"])
        summary["headline"] = headline(summary)
        with SessionLocal() as db:
            rr = db.get(RegressionRun, rid)
            rr.finished_at = datetime.now(timezone.utc)
            summary["duration_ms"] = rr.duration_ms()
            summary["headline"] += f" Took {fmt_duration(summary['duration_ms'])}."
            rr.status, rr.summary, rr.progress = "done", summary, {"done": total, "total": total}
            rr.results = (cases["results"] + results)[:MAX_RESULTS]
            rr.finished_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(rr)
            db.expunge(rr)
            return rr
    except Exception as e:  # noqa: BLE001 - a failed run is reported, never blocks the change itself
        log.exception("regression run %s failed", rid)
        with SessionLocal() as db:
            rr = db.get(RegressionRun, rid)
            rr.status, rr.error = "failed", f"{type(e).__name__}: {str(e)[:500]}"
            rr.finished_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(rr)
            db.expunge(rr)
            return rr


def fmt_duration(ms: int | None) -> str:
    if ms is None:
        return "–"
    if ms < 1000:
        return f"{ms} ms"
    if ms < 60_000:
        return f"{ms / 1000:.1f} s"
    return f"{ms // 60_000} min {round(ms % 60_000 / 1000)} s"


def _progress(rid: int, done: int, total: int) -> None:
    with SessionLocal() as db:
        rr = db.get(RegressionRun, rid)
        if rr:
            rr.progress = {"done": done, "total": total}
            db.commit()


def pending_changes() -> list[dict]:
    """Changes waiting for approval that can be regression tested (updates to existing integrations)."""
    from .db import ChangeRequest
    with SessionLocal() as db:
        rows = db.execute(select(ChangeRequest).where(ChangeRequest.status == "pending",
                                                      ChangeRequest.action == "update")
                          .order_by(ChangeRequest.id)).scalars().all()
        return [{"id": c.id, "integration_id": c.integration_id, "maker": c.maker,
                 "comment": c.maker_comment, "created_at": c.created_at.isoformat() if c.created_at else None}
                for c in rows]


def start_batch(change_ids: list[int], user: str | None, sample: int | None = None, days: int | None = None) -> dict:
    """Queue one run per change and work through them one after another (in the background)."""
    import uuid
    from .db import ChangeRequest
    batch = str(uuid.uuid4())
    jobs: list[tuple[int, str, str, int]] = []
    with SessionLocal() as db:
        for cid in dict.fromkeys(change_ids):
            cr = db.get(ChangeRequest, cid)
            if cr is None or cr.action != "update":
                continue
            rr = RegressionRun(integration_id=cr.integration_id, change_id=cid, created_by=user, status="queued",
                               batch_id=batch)
            db.add(rr)
            db.flush()
            jobs.append((rr.id, cr.integration_id, cr.content or "", cid))
        db.commit()

    def work() -> None:
        for rid, iid, content, cid in jobs:
            run(iid, content, change_id=cid, user=user, sample=sample, days=days, run_id=rid)
    if ASYNC:
        threading.Thread(target=work, daemon=True).start()
    else:
        work()
    return {"batch_id": batch, "runs": [j[0] for j in jobs], "changes": [j[3] for j in jobs]}


def start_for_change(change_id: int, integration_id: str, content: str, user: str | None) -> int:
    """Start a run for a submitted change (in the background unless ASYNC is off); returns the run id."""
    with SessionLocal() as db:
        rr = RegressionRun(integration_id=integration_id, change_id=change_id, created_by=user, status="queued")
        db.add(rr)
        db.commit()
        rid = rr.id
    if ASYNC:
        threading.Thread(target=run, args=(integration_id, content), daemon=True,
                         kwargs={"change_id": change_id, "user": user, "run_id": rid}).start()
    else:
        run(integration_id, content, change_id=change_id, user=user, run_id=rid)
    return rid


def latest_for_change(change_id: int) -> RegressionRun | None:
    with SessionLocal() as db:
        rr = db.execute(select(RegressionRun).where(RegressionRun.change_id == change_id)
                        .order_by(RegressionRun.id.desc()).limit(1)).scalar_one_or_none()
        if rr is not None:
            db.expunge(rr)
        return rr


# ------------------------------------------------------------------ saved test cases
def _pf(integ) -> list[str]:
    from .protect_rules import fields_for
    return fields_for(integ)


def _leaf(path: str) -> str:
    return re.split(r"[.\[]", _general(path).replace("[*]", ""))[-1].lstrip("@#").lower()


def _expected(o: dict, integ: Integration | None = None) -> dict:
    """What a test case must keep producing; protected values in it are stored encrypted (item 32)."""
    out = {k: o.get(k) for k in ("ok", "stage", "error", "values", "routes") if k in o}
    if integ and _pf(integ) and out.get("values"):
        from . import protect
        names = {f.lower() for f in _pf(integ)}
        out["values"] = {p: (protect.encrypt_value(v) if _leaf(p) in names and v else v) for p, v in out["values"].items()}
    return out


def _unsealed(expected: dict) -> dict:
    if not expected.get("values"):
        return expected
    from . import protect
    return {**expected, "values": {p: protect.reveal(v, "clear") for p, v in expected["values"].items()}}


def add_case(message_id: str, name: str | None, user: str) -> RegressionCase:
    from . import protect
    from .registry import registry
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if m is None:
            raise RegressionError("Message not found")
        if not m.request_payload or m.payload_purged_at:
            raise RegressionError("This message no longer holds its input (retention), so it can't be a test case")
        integ = registry.get(m.integration_id)
        if integ is None:
            raise RegressionError(f"Integration '{m.integration_id}' not found")
        c = RegressionCase(integration_id=m.integration_id, name=(name or f"Message {m.id[:8]}")[:200],
                           payload=m.request_payload,
                           expected=_expected(outcome(integ, protect.reveal(m.request_payload, "clear")), integ),
                           source_message_id=m.id, created_by=user)
        db.add(c)
        db.commit()
        db.refresh(c)
        db.expunge(c)
        return c


def run_cases(integ: Integration, ignore: set[str] | None = None) -> dict:
    with SessionLocal() as db:
        cases = db.execute(select(RegressionCase).where(RegressionCase.integration_id == integ.id)
                           .order_by(RegressionCase.id)).scalars().all()
        cases = [(c.id, c.name, c.payload, c.expected or {}) for c in cases]
    out = {"total": len(cases), "passed": 0, "changed": 0, "failing": 0, "results": []}
    ignore = (ignore or set()) | _static_volatile(integ)
    from . import protect
    for cid, name, payload, expected in cases:
        nw = outcome(integ, protect.reveal(payload, "clear"))
        expected = _unsealed(expected)
        cat, diffs = compare(expected, nw, ignore or set(), integ.mask_fields + ["~" + f for f in _pf(integ)])
        if cat in ("same", "layout", "still_failing"):
            out["passed"] += 1
            continue
        key = "failing" if cat == "newly_failing" else "changed"
        out[key] += 1
        out["results"].append({"case_id": cid, "case": name, "integration": integ.id, "category": f"case_{key}",
                               "diffs": diffs[:MAX_DIFFS], **({"after_error": f"{nw.get('stage')}: {nw.get('error')}"}
                                                             if not nw["ok"] else {})})
    return out


def summary_json(rr: RegressionRun | None) -> dict | None:
    if rr is None:
        return None
    d = rr.public(with_results=True)
    d["gate"] = config()["gate"]
    return d


def results_text(rr: RegressionRun) -> str:
    return json.dumps(rr.results or [], indent=1)
