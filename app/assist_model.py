"""Envoy with the bank's own language model (roadmap item 35.2).

The bank runs the model itself, inside its own network: Ollama, vLLM, llama.cpp server, LM Studio or
any server with an OpenAI-compatible API. Parley only connects to the URL the administrator gives.

Safeguards
- Addresses outside the bank's network are refused unless the administrator ticks "allow external".
  Allowed without that tick: loopback, private and link-local IP addresses, single-label host names,
  internal domains (.local, .internal, .lan, .corp, .intranet, .home.arpa) and names that resolve only
  to private addresses.
- The API key, if any, is read from an environment variable; only the variable's name is stored.
- By default only field names and types are sent. Sample values are sent only when the administrator
  allows it. Message payloads are never sent.
- Everything the model answers is checked before anyone sees it: source fields must exist,
  transforms must be ones Parley knows, calculations must compile, and only known rule keys are kept.
  Anything that fails the check is dropped. Every suggestion stays a draft for a person to accept.
- If the model can't be reached or answers nonsense, Envoy falls back to the built-in engine and says so.
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from .transform import calc
from .transform.errors import MappingError
from .transform.mapping import TRANSFORMS
from . import secret_store

SERVERS = {   # server type -> (label, default URL of its OpenAI-compatible API)
    "ollama": ("Ollama", "http://localhost:11434/v1"),
    "vllm": ("vLLM", "http://localhost:8000/v1"),
    "llamacpp": ("llama.cpp server", "http://localhost:8080/v1"),
    "lmstudio": ("LM Studio", "http://localhost:1234/v1"),
    "openai_compatible": ("Other OpenAI-compatible server", ""),
}
INTERNAL_SUFFIXES = (".local", ".internal", ".lan", ".corp", ".intranet", ".home.arpa", ".localdomain")
LIST_TIMEOUT, CHAT_TIMEOUT = 10.0, 120.0
_client = httpx.Client(timeout=CHAT_TIMEOUT)

RULE_KEYS = {"to", "from", "value", "calc", "transform", "lookup_table", "default", "required", "join"}
TRANSFORM_PREFIXES = ("date:", "pad:", "fixed:", "prefix:", "suffix:", "slice:", "max:", "strip:", "regex:",
                      "line:", "lines:", "comma_decimal", "now", "number")


class ModelError(RuntimeError):
    pass


# ------------------------------------------------------------------ network guard
def _private(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return a.is_private or a.is_loopback or a.is_link_local


def check_address(url: str, allow_external: bool = False) -> None:
    u = urlparse(url or "")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ModelError("Give the model server's address, e.g. http://llm.bank.internal:11434/v1")
    if allow_external:
        return
    host = u.hostname.lower()
    try:
        if _private(host):
            return
        raise ModelError(f"{host} is a public address. Envoy only connects to model servers inside your "
                         "network unless an administrator allows external addresses.")
    except ValueError:
        pass                                            # a name, not an IP address
    if "." not in host or host.endswith(INTERNAL_SUFFIXES) or host == "localhost":
        return
    try:
        addrs = {i[4][0] for i in socket.getaddrinfo(host, u.port or 443, proto=socket.IPPROTO_TCP)}
    except OSError as e:
        raise ModelError(f"Could not find the server {host}: {e}") from e
    if not addrs or not all(_private(a) for a in addrs):
        raise ModelError(f"{host} is outside your network ({', '.join(sorted(addrs))}). Envoy only connects "
                         "to model servers inside your network unless an administrator allows external addresses.")


def _headers(cfg: dict) -> dict:
    key = (secret_store.get(cfg.get("api_key_env")) or "") if cfg.get("api_key_env") else ""
    return {"Authorization": f"Bearer {key}"} if key else {}


def _base(cfg: dict) -> str:
    url = (cfg.get("endpoint_url") or "").strip().rstrip("/")
    if not url:
        raise ModelError("No model server address is set (Admin › Settings › Envoy)")
    check_address(url, cfg.get("allow_external", False))
    return url


# ------------------------------------------------------------------ connection
def list_models(cfg: dict) -> list[str]:
    base = _base(cfg)
    try:
        r = _client.get(base + "/models", headers=_headers(cfg), timeout=LIST_TIMEOUT)
        if r.status_code == 404 and cfg.get("server_type") == "ollama":      # older Ollama: native API
            r = _client.get(re.sub(r"/v1$", "", base) + "/api/tags", timeout=LIST_TIMEOUT)
            r.raise_for_status()
            return sorted(m["name"] for m in r.json().get("models", []))
        r.raise_for_status()
        return sorted(m["id"] for m in r.json().get("data", []) if m.get("id"))
    except httpx.HTTPStatusError as e:
        raise ModelError(f"The server answered {e.response.status_code}: {e.response.text[:200]}") from e
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise ModelError(f"Could not reach the model server at {base}: {type(e).__name__}: {str(e)[:200]}") from e


def chat_json(cfg: dict, system: str, user: str) -> dict:
    base = _base(cfg)
    body = {"model": cfg.get("model") or "default", "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    try:
        r = _client.post(base + "/chat/completions", json=body, headers=_headers(cfg))
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
    except httpx.HTTPStatusError as e:
        raise ModelError(f"The model server answered {e.response.status_code}: {e.response.text[:200]}") from e
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as e:
        raise ModelError(f"The model could not be reached: {type(e).__name__}: {str(e)[:200]}") from e
    m = re.search(r"\{.*\}", content or "", re.S)
    try:
        out = json.loads(m.group(0) if m else content)
    except (ValueError, TypeError) as e:
        raise ModelError("The model did not answer in the expected format") from e
    if not isinstance(out, dict):
        raise ModelError("The model did not answer in the expected format")
    return out


def test(cfg: dict) -> dict:
    """Check the address, list the models and ask one tiny question."""
    t0 = time.monotonic()
    try:
        models = list_models(cfg)
    except ModelError as e:
        return {"ok": False, "error": str(e), "models": []}
    if cfg.get("model") and models and cfg["model"] not in models:
        return {"ok": False, "models": models,
                "error": f"The server has no model called {cfg['model']!r}. Pick one of the list."}
    if not cfg.get("model"):
        return {"ok": False, "models": models, "error": "Choose a model"}
    try:
        got = chat_json(cfg, 'Answer with JSON only: {"ok": true}', "Are you ready?")
    except ModelError as e:
        return {"ok": False, "error": str(e), "models": models}
    return {"ok": bool(got.get("ok", True)), "models": models, "reply_ms": round((time.monotonic() - t0) * 1000),
            **({} if got.get("ok", True) else {"error": "The model answered, but not as expected"})}


# ------------------------------------------------------------------ checking what the model says
def valid_transform(t: Any) -> bool:
    return isinstance(t, str) and (t in TRANSFORMS or t.startswith(TRANSFORM_PREFIXES) or t == "decimal_comma")


def clean_rule(rule: Any, target: str, source_paths: set[str]) -> tuple[dict | None, list[str]]:
    """Keep only a rule Parley can run; say what was dropped."""
    if not isinstance(rule, dict):
        return None, ["not a rule"]
    dropped: list[str] = []
    out: dict[str, Any] = {"to": target}
    for k, v in rule.items():
        if k not in RULE_KEYS or k == "to":
            if k != "to":
                dropped.append(f"unknown key {k}")
            continue
        out[k] = v

    def known(p: Any) -> bool:
        return isinstance(p, str) and (not source_paths or p in source_paths)

    if "from" in out:
        f = out["from"]
        parts = f if isinstance(f, list) else [f]
        if not parts or not all(known(p) for p in parts):
            dropped.append(f"source field {f!r} does not exist")
            out.pop("from")
        elif isinstance(f, list) and "join" not in out:
            out["join"] = " "
    if "calc" in out:
        try:
            _, paths = calc._compile(str(out["calc"]))
            bad = [p for p in paths if not known(p)]
            if bad:
                raise MappingError(f"unknown fields {bad}")
            out["calc"] = str(out["calc"])
            out.pop("from", None)
        except MappingError as e:
            dropped.append(f"calculation rejected: {e}")
            out.pop("calc")
    if "transform" in out:
        ts = out["transform"] if isinstance(out["transform"], list) else [out["transform"]]
        good = [t for t in ts if valid_transform(t)]
        dropped += [f"unknown transform {t!r}" for t in ts if not valid_transform(t)]
        if good:
            out["transform"] = good[0] if len(good) == 1 else good
        else:
            out.pop("transform")
    if "lookup_table" in out and not isinstance(out["lookup_table"], (str, dict)):
        out.pop("lookup_table")
    if "required" in out:
        out["required"] = bool(out["required"])
        if not out["required"]:
            out.pop("required")
    if not any(k in out for k in ("from", "calc", "value")):
        return None, dropped or ["no source"]
    return out, dropped


def _conf(v: Any) -> int:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 50
    return max(1, min(95, round(x * 100 if x <= 1 else x)))     # never 100: a person still checks


def _field_line(f: dict, samples: bool) -> dict:
    d = {"path": f["path"]}
    for k in ("type", "max_length", "mandatory", "codes", "description"):
        if f.get(k):
            d[k] = f[k]
    if samples and f.get("sample") is not None:
        d["sample"] = f["sample"]
    return d


DSL = """Rule keys you may use (and no others):
  from: "<source path>"  or a list of paths with join: "<separator>"
  value: "<fixed value>"
  calc: "<expression>"  fields as {path}; functions round(x,n) round_even round_to(x,step) ceil floor abs
        sum count avg min max coalesce ref(table, column, key...) ; operators + - * / and comparisons
  transform: one or a list of: upper lower trim int float date:<strptime>-><strftime> pad:<width>:<char>
        fixed:<decimals> max:<length> prefix:<text> suffix:<text> slice:<a>:<b> regex:<pattern>
  lookup_table: "<reference table name>"  or {table, column, on_missing: reject|default|keep|skip}
  default: "<value when the source is empty>"     required: true
Only use source paths from the list given. If you are not sure, give a low confidence and say why."""


# ------------------------------------------------------------------ the three features
def improve_mapping(cfg: dict, draft: dict, source: list[dict], target: list[dict]) -> dict:
    """Ask the model about the targets the built-in engine was unsure of."""
    unsure = [r for r in draft["rules"] if r["confidence"] < 70]
    if not unsure:
        return {"asked": 0}
    by_t = {f["path"]: f for f in target}
    samples = cfg.get("share_samples", False)
    system = ("You map fields between two business message formats for a bank. Answer with JSON only: "
              '{"rules": [{"to": "<target path>", "rule": {<rule keys>} or null, "confidence": 0..1, '
              '"reason": "<short reason>"}]}\n' + DSL)
    user = json.dumps({"source_fields": [_field_line(f, samples) for f in source],
                       "targets_to_map": [_field_line(by_t[r["to"]], samples) for r in unsure if r["to"] in by_t]})
    got = chat_json(cfg, system, user).get("rules") or []
    paths = {f["path"] for f in source}
    idx = {r["to"]: r for r in draft["rules"]}
    used = 0
    for g in got if isinstance(got, list) else []:
        if not isinstance(g, dict) or g.get("to") not in idx or idx[g["to"]]["confidence"] >= 70:
            continue
        rule, dropped = clean_rule(g.get("rule"), g["to"], paths)
        if not rule:
            continue
        cur = idx[g["to"]]
        conf = _conf(g.get("confidence"))
        if conf <= cur["confidence"]:
            continue
        if by_t[g["to"]].get("mandatory"):
            rule["required"] = True
        cur.update(rule=rule, confidence=conf, status="suggested", engine="model",
                   **({"from": rule["from"]} if isinstance(rule.get("from"), str) else {}),
                   reason=str(g.get("reason") or "suggested by your model")[:300]
                   + (f" (parts dropped: {'; '.join(dropped)})" if dropped else ""))
        used += 1
    return {"asked": len(unsure), "used": used}


def rule(cfg: dict, text: str, target: str, fields: list[str]) -> dict | None:
    system = ("You turn a plain-language instruction into one mapping rule for a bank's integration platform. "
              'Answer with JSON only: {"rule": {<rule keys>}, "confidence": 0..1, '
              '"explanation": ["<step in plain words>", ...]}\n' + DSL)
    user = json.dumps({"instruction": text, "target_field": target, "source_fields": fields})
    got = chat_json(cfg, system, user)
    r, dropped = clean_rule(got.get("rule"), target, set(fields))
    if not r:
        return None
    expl = [str(x)[:200] for x in (got.get("explanation") or []) if x][:10]
    return {"rule": r, "confidence": _conf(got.get("confidence")), "explanation": expl or ["suggested by your model"],
            "problems": [f"Dropped from the model's answer: {'; '.join(dropped)}"] if dropped else [],
            "status": "suggested", "engine": "model"}


def gaps(cfg: dict, items: list[dict], report: dict) -> int:
    open_items = [i for i in items if not i.get("rule")]
    spare = report.get("extra") or []
    if not open_items or not spare:
        return 0
    samples = cfg.get("share_samples", False)
    system = ("A bank's format is missing mandatory fields of a standard format. For each missing field, pick the "
              "best of the unused fields, or null if none fits. Answer with JSON only: "
              '{"suggestions": [{"field": "<missing path>", "source": "<unused path>" or null, '
              '"confidence": 0..1, "reason": "<short reason>"}]}')
    user = json.dumps({"missing_mandatory": [_field_line(m, samples) for m in report.get("missing_mandatory") or []
                                             if m["path"] in {i["field"] for i in open_items}],
                       "unused_fields": [_field_line(f, samples) for f in spare]})
    got = chat_json(cfg, system, user).get("suggestions") or []
    paths = {f["path"] for f in spare}
    by_f = {i["field"]: i for i in open_items}
    n = 0
    for g in got if isinstance(got, list) else []:
        if not isinstance(g, dict) or g.get("field") not in by_f or g.get("source") not in paths:
            continue
        pct = _conf(g.get("confidence"))
        item = by_f[g["field"]]
        item.update(suggestion="source", source=g["source"], confidence=pct, engine="model",
                    reason=str(g.get("reason") or "suggested by your model")[:300],
                    rule={"to": g["field"], "from": g["source"], "required": True},
                    message=f"Missing {g['field']}; suggested source {g['source']}; confidence {pct}%")
        n += 1
    return n
