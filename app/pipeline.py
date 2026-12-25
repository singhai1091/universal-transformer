"""End-to-end processing of one message: store -> transform -> deliver ->
transform response -> store. Used by the HTTP ingest API, MQ workers and resend."""
from __future__ import annotations

import logging
import json
import re
import time
import uuid
from dataclasses import dataclass

from . import observe, settings
from .connectors import DeliveryError, deliver
from . import validation
from .db import Message, MessageEvent, SessionLocal
from .schemas import Integration
from .transform import TransformError, transform
from .registry import registry  # where the configurations and their XSLT files are (item 48.1)

log = logging.getLogger("ut.pipeline")

_REDACT_HEADERS = {"authorization", "cookie", "x-api-key", "proxy-authorization"}


@dataclass
class Outcome:
    message_id: str
    ok: bool
    http_status: int
    body: str
    content_type: str


def _clip(text: str | None) -> str | None:
    if text is None:
        return None
    if len(text) > settings.MAX_STORED_PAYLOAD:
        return text[: settings.MAX_STORED_PAYLOAD] + "\n…[truncated]"
    return text


def mask(text: str | None, fields: list[str]) -> str | None:
    """Mask values of sensitive keys in JSON / XML / key=value text before storing."""
    if not text or not fields:
        return text
    for f in fields:
        k = re.escape(f)
        text = re.sub(rf'("{k}"\s*:\s*)"[^"]*"', r'\1"***"', text)
        text = re.sub(rf"(<{k}(\s[^>]*)?>)[^<]*(</{k}>)", r"\1***\3", text)
        text = re.sub(rf"(^|\n)({k}\s*[=:]\s*)[^\n]*", r"\1\2***", text)
    return text


def stored(integ, text: str | None, fmt: str | None = None) -> str | None:
    """The copy of a payload Parley keeps: masked fields replaced by ***, protected fields encrypted (item 32)."""
    from . import protect
    from .protect_rules import fields_for
    return _clip(protect.protect(mask(text, integ.mask_fields), fields_for(integ), fmt))


def protect_lineage_entry(e: dict, protect_fields: list[str] | None) -> dict:
    """A lineage entry with the values of protected fields encrypted; the steps (the how) stay readable."""
    protected = {f.lower() for f in protect_fields or []}
    if not protected:
        return e

    def guarded(path) -> bool:
        if not path:
            return False
        last = re.split(r"[.\[\]@]+", str(path).strip("]"))
        return any(p.lower() in protected for p in last if p)

    if not (guarded(e.get("to")) or any(guarded(st.get("path")) for st in e.get("steps") or [])):
        return e
    from . import protect

    def enc(v):
        if v in (None, "") or (isinstance(v, str) and protect.TOKEN.fullmatch(v)):
            return v
        return protect.encrypt_value(str(v))
    return {**e, "value": enc(e.get("value")), "protected": True,
            "steps": [{k: (enc(v) if k in ("value", "key") else v) for k, v in st.items()} for st in e.get("steps") or []]}


def lineage_json(steps: list, mask_fields: list[str], protect_fields: list[str] | None = None) -> str | None:
    """The mapping trace as stored: values of masked fields replaced by ***."""
    if not steps:
        return None
    masked = {f.lower() for f in mask_fields or []}

    def hidden(path) -> bool:
        if not path or not masked:
            return False
        last = re.split(r"[.\[\]@]+", str(path).strip("]"))
        return any(p.lower() in masked for p in last if p)

    out = []
    for e in steps:
        e = protect_lineage_entry(e, protect_fields)
        hide = hidden(e.get("to")) or any(hidden(st.get("path")) for st in e["steps"])
        if hide:                       # keep the steps (the how), hide every value
            def scrub(st: dict) -> dict:
                st = {k: ("***" if k in ("value", "key", "inputs") else v) for k, v in st.items()}
                if st.get("step") in ("lookup", "joined"):
                    st["how"] = "***"
                return st
            e = {**e, "value": "***", "masked": True, "steps": [scrub(st) for st in e["steps"]]}
        out.append(e)
    return json.dumps(out, default=str)


def enrich_summary(label: str, s: dict) -> str:
    """'table branch-bics v3: 4 found, 1 missing' or 'API kyc.bank.local: 3 calls, 2 from cache, 1 missing, 140 ms'."""
    bits = []
    if s["kind"] == "table":
        bits.append(f"{s['found']} found")
    else:
        bits.append(f"{s['calls']} call{'s' if s['calls'] != 1 else ''}")
        if s["cached"]:
            bits.append(f"{s['cached']} from cache")
        if s["found"] and (s["missing"] or s["error"]):
            bits.append(f"{s['found']} found")
    if s["missing"]:
        bits.append(f"{s['missing']} missing")
    if s.get("error"):
        bits.append(f"{s['error']} failed")
    if s["kind"] != "table" and s["calls"]:
        bits.append(f"{round(s['ms'])} ms")
    ver = f" v{s['version']}" if s.get("version") is not None else ""
    return f"{label}{ver}: " + ", ".join(bits)


def _enrich_events(db, msg, enriched: dict) -> None:
    """One timeline line per enrichment source used by the mapping (roadmap item 16)."""
    for label, s in (enriched or {}).items():
        _event(db, msg, "enriched", enrich_summary(label, s))
    enriched.clear() if enriched else None


def _clean_headers(headers: dict) -> dict:
    return {k: ("***" if k.lower() in _REDACT_HEADERS else v) for k, v in headers.items()}


def _event(db, msg: Message, event: str, detail: str | None = None) -> None:
    msg.events.append(MessageEvent(event=event, detail=detail))


STAGES = ("validation", "parse", "mapping", "lookups", "serialize", "xslt", "delivery", "retry_wait", "response")


def _transform_stages(stages: dict, timings: dict, enriched: dict) -> None:
    """Engine laps → stages; live-lookup time is taken out of mapping and shown as lookups."""
    lookups = round(sum((s or {}).get("ms") or 0 for s in (enriched or {}).values()), 3)
    for k, v in (timings or {}).items():
        key = "xslt" if k.startswith("xslt") else k
        stages[key] = round(stages.get(key, 0) + v, 3)
    if lookups:
        stages["lookups"] = lookups
        stages["mapping"] = round(max(0.0, stages.get("mapping", 0) - lookups), 3)


def _stage_totals(stages: dict, total: float | None) -> dict | None:
    if not stages:
        return None
    out = {k: stages[k] for k in STAGES if k in stages}
    if total is not None:
        out["other"] = round(max(0.0, total - sum(out.values())), 3)    # storing, routing, events
    return out


def _process(integ: Integration, raw: str | bytes, *, headers: dict | None = None, channel: str = "http",
            parent_id: str | None = None, user: str | None = None, correlation_id: str | None = None,
            _depth: int = 0, _reviewed: bool = False, queued_id: str | None = None,
            _resumed: bool = False) -> Outcome:
    """queued_id: process the message the queue already recorded (roadmap item 48) instead of a new one.
    _resumed: it waited for the steps it depends on (item 18), which are now delivered: don't wait again."""
    from .merge import MERGED_HEADER
    headers = headers or {}
    if channel not in ("merge", "resend"):          # only Parley marks a merged output (roadmap item 18)
        headers = {k: v for k, v in headers.items() if k.lower() != MERGED_HEADER}
    merged_output = channel in ("merge", "resend") and any(k.lower() == MERGED_HEADER for k in headers)
    if merged_output:                # a merged output (or its resend): already built, delivered as it is
        from .schemas import FormatSpec
        integ = integ.model_copy(update={"source": FormatSpec(format=integ.target.format,
                                                              options=integ.target.options)})
    if _reviewed:     # fields a person confirmed: continue as JSON, without asking for review again
        from .schemas import FormatSpec
        integ = integ.model_copy(update={"source": FormatSpec(format="json"), "validation": integ.validation.model_copy(
            update={"input_schema": None})})
    if integ.template:
        return Outcome("", False, 409, f"'{integ.id}' is a partner template; send messages to an integration "
                                       "that extends it", "text/plain")
    from .transform.formats import BINARY
    if integ.source.format in BINARY:   # binary: stored (and resent) as base64
        import base64
        text = base64.b64encode(raw).decode() if isinstance(raw, bytes) else raw
    elif isinstance(raw, bytes):
        try:   # stored copy in the message's own encoding, so operators see the real characters
            from .transform.formats import FormatError, decode_with
            text = decode_with(raw, integ.source.options) if integ.source.format != "xml" \
                else raw.decode("utf-8", errors="replace")
        except FormatError:
            text = raw.decode("utf-8", errors="replace")
    else:
        text = raw
    correlation_id = (correlation_id or headers.get("x-correlation-id") or headers.get("correlation_id")
                      or str(uuid.uuid4()))
    started = time.perf_counter()
    stages: dict[str, float] = {}       # where the time went (roadmap item 45)
    observe.stages_holder(stages)       # also into the metrics (item 48)
    store = integ.store_payloads

    with SessionLocal() as db:
        msg = db.get(Message, queued_id) if queued_id else None
        if msg is not None:              # accepted earlier and waited in the queue: carry on with that message
            msg.status = "received"
            correlation_id = msg.correlation_id or correlation_id
            if not _resumed:
                _event(db, msg, "dequeued", "taken from the queue for processing")
        else:
            msg = Message(
                tenant=integ.tenant, integration_id=integ.id, correlation_id=correlation_id, parent_id=parent_id,
                channel=channel, status="received", source_format=integ.source.format,
                target_format=integ.target.format, created_by=user,
                request_payload=stored(integ, text, integ.source.format) if store else None,
                request_headers=_clean_headers(headers),
            )
            db.add(msg)
            _event(db, msg, "received", f"via {channel}" + (
                (f", routed from {parent_id}" if channel == "route" else f", resend of {parent_id}") if parent_id else ""))
        db.commit()
        observe.bind(message_id=msg.id)

        def fail(stage: str, err: str, http_status: int) -> Outcome:
            msg.status, msg.error_stage, msg.error = "failed", stage, err
            msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
            msg.stage_ms = _stage_totals(stages, msg.duration_ms)
            _event(db, msg, "failed", f"{stage}: {err}")
            db.commit()
            log.warning("message %s failed at %s: %s", msg.id, stage, err)
            return Outcome(msg.id, False, http_status, err, "text/plain")

        def finish(output: str, content_type: str, routes: bool) -> Outcome:
            """Deliver the output (with retries) and build the reply for the caller."""
            # 2. deliver to target (with retries)
            out_headers = {"X-Correlation-Id": correlation_id}
            delivery = None
            last_err: DeliveryError | None = None
            if integ.outbound.type != "none":
                for attempt in range(1, settings.DELIVERY_RETRIES + 2):
                    msg.attempts = attempt
                    td = time.perf_counter()
                    try:
                        with observe.span("parley.deliver", **{"parley.outbound": integ.outbound.type,
                                                               "parley.attempt": attempt}):
                            delivery = deliver(integ.outbound, output, content_type,
                                               observe.inject(dict(out_headers)))
                        stages["delivery"] = round((time.perf_counter() - td) * 1000, 3)
                        last_err = None
                        break
                    except DeliveryError as e:
                        stages["retry_wait"] = round(stages.get("retry_wait", 0) + (time.perf_counter() - td) * 1000, 3)
                        last_err = e
                        _event(db, msg, "delivery_error", f"attempt {attempt}: {e}")
                        db.commit()
                        if not e.retryable:
                            break
                        pause = min(0.5 * 2 ** (attempt - 1), 5)
                        time.sleep(pause)
                        stages["retry_wait"] = round(stages.get("retry_wait", 0) + pause * 1000, 3)
                if last_err is not None:
                    if last_err.result:
                        msg.target_status = last_err.result.status
                        msg.target_response = stored(integ, last_err.result.body)
                    if last_err.retryable and integ.retry.max_attempts > 0:
                        from .ops import schedule_retry
                        schedule_retry(db, msg, integ, output, content_type, str(last_err))
                        msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
                        msg.stage_ms = _stage_totals(stages, msg.duration_ms)
                        db.commit()
                        return Outcome(msg.id, False, 202, f"Delivery failed ({last_err}); scheduled for automatic "
                                                           f"retry at {msg.next_retry_at:%H:%M:%S} UTC", "text/plain")
                    return fail("delivery", str(last_err), 502)
                msg.target_status = delivery.status
                msg.target_response = stored(integ, delivery.body) if store else None
                _event(db, msg, "delivered", f"{integ.outbound.type} status={delivery.status}")

            # 3. build the response for the caller
            body, ctype = output, content_type
            if delivery is not None:
                body, ctype = delivery.body or "", delivery.content_type or "text/plain"
                rspec = integ.response_spec()
                if rspec and body:
                    try:
                        tr = time.perf_counter()
                        r = transform(body, rspec, registry.dir)
                        stages["response"] = round((time.perf_counter() - tr) * 1000, 3)
                        body, ctype = r.output, r.content_type
                        _event(db, msg, "response_transformed")
                    except TransformError as e:
                        return fail("response_" + e.stage, str(e), 502)

            msg.status = "delivered" if delivery is not None else "transformed"
            if integ.expect_reply is not None:   # a reply will come later, on another integration (item 18)
                from . import replies
                replies.expect(db, msg, integ, output)
            msg.response_payload = stored(integ, body) if store else None
            msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
            msg.stage_ms = _stage_totals(stages, msg.duration_ms)
            db.commit()
            if routes:                       # delivered here, and also handed on
                r = do_routing(body)
                if not r.ok:
                    return r
                msg.status = "delivered" if delivery is not None else "routed"
                db.commit()
            return Outcome(msg.id, True, (delivery.status if delivery and delivery.status else 200), body, ctype)


        if merged_output:
            from .transform import formats as _formats
            out_text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            msg.status = "transformed"
            msg.transformed_payload = stored(integ, out_text, integ.target.format) if store else None
            _event(db, msg, "transformed", "merged output: " + next(
                (str(v) for k, v in headers.items() if k.lower() == MERGED_HEADER), ""))
            db.commit()
            return finish(out_text, _formats.content_type(integ.target.format, integ.target.options), False)

        # 0. validation and duplicate check on the incoming message
        if validation.active(integ) or integ.duplicates.fields or integ.duplicates.fuzzy:
            tv = time.perf_counter()
            tree = validation.parse_input(integ, raw)
            try:
                s_err, r_err = validation.check_input(integ, raw, tree)
            except ValueError as e:     # schema itself unusable
                return fail("validation", str(e), 500)
            finally:
                stages["validation"] = round((time.perf_counter() - tv) * 1000, 3)
            for stage, errs in (("validation", s_err), ("rules", r_err)):
                if errs:
                    text = "; ".join(errs[:validation.MAX_ERRORS])
                    if integ.validation.mode == "reject":
                        return fail(stage, text, 422)
                    _event(db, msg, "validation_warning", f"{stage}: {text}")
            if integ.duplicates.fields and tree is not None:
                key = validation.dedup_key(integ, tree)
                if key:
                    from .dblock import lock         # serialise concurrent identical messages (item 10.2)
                    lock(db, key, bucketed=True)
                    dup = validation.find_duplicate(db, integ, key, exclude_id=msg.id)
                    msg.dedup_key = key
                    if dup is not None:
                        info = (f"Duplicate of message {dup.id} received {dup.created_at:%Y-%m-%d %H:%M:%S} UTC "
                                f"(same {', '.join(integ.duplicates.fields)} within "
                                f"{integ.duplicates.window_minutes} minutes)")
                        if channel == "resend":
                            _event(db, msg, "duplicate_warning", info + "; allowed because an operator resent it")
                        elif integ.duplicates.action == "reject":
                            msg.dedup_key = None
                            return fail("duplicate", info, 409)
                        else:
                            _event(db, msg, "duplicate_warning", info)
            if integ.duplicates.fuzzy and tree is not None:
                ftext = validation.fuzzy_text(integ, tree)
                if ftext:
                    msg.dedup_text = ftext
                    hit = validation.find_fuzzy_duplicate(db, integ, ftext, exclude_id=msg.id)
                    if hit is not None:
                        info = (f"Possible duplicate of message {hit[0]} received {hit[2]:%Y-%m-%d %H:%M:%S} UTC "
                                f"({hit[1]:.0f}% similar on {', '.join(integ.duplicates.fuzzy)})")
                        if channel == "resend":
                            _event(db, msg, "duplicate_warning", info + "; allowed because an operator resent it")
                        elif integ.duplicates.action == "reject":
                            msg.dedup_text = None
                            return fail("duplicate", info, 409)
                        else:
                            _event(db, msg, "duplicate_warning", info)
            db.commit()

        if integ.depends_on and not _resumed:   # wait for the records it refers to (item 18)
            from . import flows
            w = flows.check(db, msg, integ, raw)
            if w is not None:
                msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
                db.commit()
                return Outcome(msg.id, True, 202, json.dumps({
                    "message_id": msg.id, "status": "waiting", "waiting_for": w.needs,
                    "until": flows._aware(w.due_at).isoformat()}), "application/json")
            db.commit()

        if integ.reply_for is not None:      # a reply to another integration's message (item 18)
            from . import replies
            try:
                rtree = validation.parse_input(integ, raw)
            except Exception:  # noqa: BLE001 - unreadable: no key, handled as unmatched
                rtree = None
            try:
                _orig, reply_alerts = replies.match(db, msg, integ, rtree)
            except replies.Unmatched as e:
                return fail("reply", str(e), 422)
            db.commit()
            replies.send_alerts(reply_alerts)

        def do_routing(prefix_body: str | None = None) -> Outcome:
            from . import routing
            try:
                ro = routing.route(integ, raw, parent_id=msg.id, correlation_id=correlation_id, headers=headers,
                                   user=user, depth=_depth)
            except routing.RoutingError as e:
                return fail("routing", str(e), 422)
            for r in ro.results:
                where = f" (item {r.item})" if r.item is not None else ""
                _event(db, msg, "routed" if r.ok else "route_failed",
                       f"{r.route} → {r.integration or '-'}{where}: " +
                       (f"message {r.message_id}" if r.message_id else "") + (f" {r.detail}" if r.detail else ""))
            body = ro.summary()
            if not ro.ok:
                bad = [r for r in ro.results if not r.ok]
                msg.response_payload = _clip(body)
                return fail("routing", f"{len(bad)} of {len(ro.results)} routes failed: " +
                            "; ".join(f"{r.integration or r.route}: {r.detail}" for r in bad[:3]) +
                            ". Repair the routed messages (not this one) to avoid sending twice.", 502)
            msg.status = "routed"
            if prefix_body is None:
                msg.response_payload = _clip(body)
            msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
            msg.stage_ms = _stage_totals(stages, msg.duration_ms)
            db.commit()
            return Outcome(msg.id, True, 200, prefix_body if prefix_body is not None else body, "application/json"
                           if prefix_body is None else "text/plain")

        # PDF and scanned documents: hold for a person to check the fields when the integration asks for it
        from .transform.formats import DOCUMENTS
        if integ.source.format in DOCUMENTS and integ.document_review.when != "never":
            from . import review
            try:
                tree = review.extract(integ, raw)
            except Exception as e:  # noqa: BLE001
                return fail("parse", str(e), 422)
            reasons = review.reasons(integ, tree)
            if reasons:
                return review.hold(db, msg, tree, reasons, started)

        routes = bool(integ.routing and integ.routing.routes)
        if routes and not integ.mapping and integ.outbound.type == "none" and not integ.xslt.pre:
            return do_routing()          # a pure router

        # 1. transform request (each target value's lineage is recorded: roadmap item 24)
        from .transform.mapping import enrichment, tracing
        enriched: dict = {}
        try:
            from . import charsets
            with tracing() as steps, enrichment() as enriched, charsets.recording() as fixes:
                with observe.span("parley.transform", **{"parley.source_format": integ.source.format,
                                                         "parley.target_format": integ.target.format}):
                    result = transform(raw, integ.request_spec(), registry.dir)
                used = list(fixes.get() or [])
            if used:                             # fix rules applied for the target's character set (item 57.2)
                msg.events.append(MessageEvent(event="fixed", detail=f"{len(used)} value(s) spelt by fix rules "
                                               f"{', '.join('#' + str(i) for i in sorted(set(used)))} for the "
                                               "target's character set"))
            _transform_stages(stages, result.timings_ms, enriched)
            _enrich_events(db, msg, enriched)
            if store:
                from .protect_rules import fields_for
                msg.lineage = lineage_json(steps, integ.mask_fields, fields_for(integ))
        except TransformError as e:
            _enrich_events(db, msg, enriched)
            if store and steps:                  # the steps up to the one that failed (item 38)
                from .protect_rules import fields_for
                msg.lineage = lineage_json(steps, integ.mask_fields, fields_for(integ))
            return fail(e.stage, str(e), 422)
        except Exception as e:  # noqa: BLE001
            _enrich_events(db, msg, enriched)
            return fail("transform", f"{type(e).__name__}: {e}", 500)
        if integ.validation.output_schema or any(r.on == "output" for r in integ.validation.rules):
            try:
                s_err, r_err = validation.check_output(integ, result.output, result.tree)
            except ValueError as e:
                return fail("output_validation", str(e), 500)
            for stage, errs in (("output_validation", s_err), ("output_rules", r_err)):
                if errs:
                    text = "; ".join(errs[:validation.MAX_ERRORS])
                    if integ.validation.mode == "reject":
                        msg.transformed_payload = stored(integ, result.output, integ.target.format) if store else None
                        return fail(stage, text, 422)
                    _event(db, msg, "validation_warning", f"{stage}: {text}")
        msg.status = "transformed"
        msg.transformed_payload = stored(integ, result.output, integ.target.format) if store else None
        _event(db, msg, "transformed", f"timings_ms={result.timings_ms}")
        if integ.metrics:                # business measures (roadmap item 31); never fail a message
            from . import business
            src_tree = None
            if any(m.side == "input" for m in integ.metrics):
                try:
                    src_tree = validation.parse_input(integ, raw)
                except Exception:  # noqa: BLE001
                    src_tree = None
            business.record(db, msg, integ, result.tree, src_tree)
        from . import flows
        if flows.dependents(integ.id):   # other steps wait for the records this message carries (item 18)
            flows.record(db, msg, integ, validation.parse_input(integ, raw))
        from . import sync               # two-way sync without echoes (item 50)
        if sync.watchers(integ.id):
            sync.remember(db, msg, integ, validation.parse_input(integ, raw))
        if integ.echo_of and sync.is_echo(db, integ, result.tree):
            msg.status = "echo"
            _event(db, msg, "echo", f"the same record {integ.echo_of.integration} delivered within "
                                    f"{integ.echo_of.within_minutes} min: Parley's own change coming back, not sent again")
            msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
            msg.stage_ms = _stage_totals(stages, msg.duration_ms)
            db.commit()
            return Outcome(msg.id, True, 200, json.dumps({"message_id": msg.id, "status": "echo"}),
                           "application/json")
        db.commit()

        if integ.merge.enabled:          # wait in the merge window; one output is delivered when it closes (item 18)
            from . import merge
            try:
                w = merge.add(db, msg, integ, result.tree)
            except Exception as e:  # noqa: BLE001
                db.rollback()
                return fail("merge", f"{type(e).__name__}: {e}", 500)
            msg.status = "merging"
            closes = merge._aware(w.closes_at)
            _event(db, msg, "merging", f"waiting in merge window {w.id}" +
                   (f", closes by {closes:%Y-%m-%d %H:%M} UTC" if closes else ""))
            msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
            msg.stage_ms = _stage_totals(stages, msg.duration_ms)
            db.commit()
            return Outcome(msg.id, True, 202, json.dumps({
                "message_id": msg.id, "status": "merging", "merge_window": w.id,
                "closes_at": closes.isoformat() if closes else None}), "application/json")
        return finish(result.output, result.content_type, routes)



process = observe.observed(_process)     # span per message, metrics and log context (roadmap item 48)
