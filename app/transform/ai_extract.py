"""AI field extraction from documents (roadmap item 17). Off unless the integration configures it.

    source:
      format: pdf
      options:
        ai:
          endpoint_env: PARLEY_AI_URL      # env var: base URL of an OpenAI-compatible API (your own model
                                           # server, e.g. vLLM / Ollama, or a cloud service you approved)
          api_key_env: PARLEY_AI_KEY       # env var holding the key, if the endpoint needs one
          model: llama-3.1-8b-instruct
          min_confidence: 0.8              # below this, the field is flagged for review
          fields:
            - {name: payment_terms, description: "payment terms, e.g. 30 days net"}
            - {name: total, description: "invoice total including tax", type: amount}

What is sent: the document text and the field names and descriptions, to the endpoint you name, and
nowhere else. Fields the extraction rules already found are not asked for again. Every AI value is
marked source: ai with the model's confidence, and the integration's document_review decides whether
a person confirms it before the message continues (default for AI: always).
"""
from __future__ import annotations

import json
import re

import httpx

from .pdf import PdfError, typed
from .. import secret_store

MAX_TEXT = 24_000
_client = httpx.Client(timeout=60)

PROMPT = """You extract fields from a business document. Answer with JSON only, in this shape:
{"fields": {"<name>": {"value": <string, number or null>, "confidence": <0..1>}}}
Use null when the document doesn't contain the field. Do not guess. Fields:
"""


def fill(tree: dict, cfg: dict) -> None:
    wanted = [f for f in cfg.get("fields") or [] if f.get("name") and f["name"] not in tree["fields"]]
    if not wanted:
        return
    base = secret_store.get(cfg.get("endpoint_env") or "PARLEY_AI_URL") or ""
    if not base:
        raise PdfError(f"AI extraction is configured but the environment variable "
                       f"{cfg.get('endpoint_env') or 'PARLEY_AI_URL'} (the model endpoint) is not set")
    key = secret_store.get(cfg.get("api_key_env")) or ""
    spec = "\n".join(f"- {f['name']}: {f.get('description', f['name'])}" for f in wanted)
    body = {"model": cfg.get("model", "default"), "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": PROMPT + spec},
                         {"role": "user", "content": tree["text"][:MAX_TEXT]}]}
    try:
        r = _client.post(base.rstrip("/") + "/chat/completions", json=body,
                         headers={"Authorization": f"Bearer {key}"} if key else {})
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        got = json.loads(m.group(0) if m else content).get("fields") or {}
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
        raise PdfError(f"AI extraction failed: {type(e).__name__}: {str(e)[:200]}") from e
    floor = float(cfg.get("min_confidence", 0.8))
    for f in wanted:
        item = got.get(f["name"])
        if isinstance(item, dict):
            val, conf = item.get("value"), item.get("confidence", 0)
        else:
            val, conf = item, 0.5
        try:
            conf = max(0.0, min(1.0, float(conf)))
        except (TypeError, ValueError):
            conf = 0.0
        val = typed(str(val), f.get("type")) if val not in (None, "") else None
        if val is None:
            if f.get("required"):
                tree["extraction"]["missing"].append(f["name"])
            continue
        tree["fields"][f["name"]] = val
        tree["extraction"]["fields"][f["name"]] = {"value": val, "source": "ai", "confidence": conf,
                                                   "low_confidence": conf < floor, "model": cfg.get("model")}
