"""Transformation pipeline:

    raw input
      -> [XSLT pre]       (source must be XML; optional)
      -> parse            (json | xml | csv | txt -> canonical tree)
      -> mapping          (field rules, renames, drops, constants)
      -> serialize        (canonical tree -> json | xml | csv | txt)
      -> [XSLT post]      (target must be XML; optional)
    output

If the source is XML and the target is XML with only an XSLT and no mapping,
the tree step is skipped and the XSLT runs straight on the document.
"""
from __future__ import annotations

import functools
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lxml import etree

from . import formats, mapping as mapping_mod, reference


class TransformError(ValueError):
    def __init__(self, stage: str, message: str):
        super().__init__(f"[{stage}] {message}")
        self.stage = stage


@dataclass
class TransformResult:
    output: str
    content_type: str
    tree: Any = None
    timings_ms: dict[str, float] = field(default_factory=dict)


_ACCESS = etree.XSLTAccessControl.DENY_ALL


@functools.lru_cache(maxsize=256)
def _compile_xslt(source: str, mtime: float) -> etree.XSLT:
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    doc = etree.fromstring(source.encode(), parser)
    return etree.XSLT(doc, access_control=_ACCESS)


def load_xslt(ref: str, base_dir: Path | None) -> etree.XSLT:
    """ref may be inline XSLT or a path relative to the integrations directory."""
    if ref.lstrip().startswith("<"):
        return _compile_xslt(ref, 0.0)
    path = Path(ref)
    if not path.is_absolute() and base_dir is not None:
        path = (base_dir / path).resolve()
        if base_dir.resolve() not in path.parents:
            raise TransformError("xslt", f"XSLT path escapes integrations dir: {ref}")
    if not path.exists():
        raise TransformError("xslt", f"XSLT file not found: {ref}")
    return _compile_xslt(path.read_text(encoding="utf-8"), path.stat().st_mtime)


def run_xslt(xml: str | bytes, ref: str, base_dir: Path | None, params: dict | None = None) -> str:
    xslt = load_xslt(ref, base_dir)
    data = xml.encode() if isinstance(xml, str) else xml
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    try:
        doc = etree.fromstring(data, parser)
        result = xslt(doc, **{k: etree.XSLT.strparam(str(v)) for k, v in (params or {}).items()})
    except (etree.XMLSyntaxError, etree.XSLTApplyError) as e:
        raise TransformError("xslt", str(e)) from e
    return str(result)


def transform(raw: str | bytes, spec: dict, base_dir: Path | None = None) -> TransformResult:
    """spec = {source: {format, options}, target: {format, options}, mapping: {...}, xslt: {pre, post, params}}"""
    src = spec.get("source") or {}
    tgt = spec.get("target") or {}
    src_fmt, tgt_fmt = src.get("format", "json"), tgt.get("format", "json")
    xslt = spec.get("xslt") or {}
    timings: dict[str, float] = {}
    t0 = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal t0
        now = time.perf_counter()
        timings[name] = round((now - t0) * 1000, 3)
        t0 = now

    if isinstance(raw, bytes) and src_fmt not in formats.BINARY and src_fmt != "xml":
        try:
            raw = formats.decode_with(raw, src.get("options"))
        except formats.FormatError as e:
            raise TransformError("parse", str(e)) from e

    # Pure XSLT path (XML -> XML, no mapping)
    if src_fmt == "xml" and tgt_fmt == "xml" and xslt.get("pre") and not spec.get("mapping"):
        out = run_xslt(raw, xslt["pre"], base_dir, xslt.get("params"))
        lap("xslt")
        return TransformResult(out, formats.CONTENT_TYPES["xml"], None, timings)

    if xslt.get("pre"):
        if src_fmt != "xml":
            raise TransformError("xslt", "xslt.pre requires an XML source")
        raw = run_xslt(raw, xslt["pre"], base_dir, xslt.get("params"))
        lap("xslt_pre")

    try:
        tree = formats.parse(raw, src_fmt, src.get("options"))
    except formats.FormatError as e:
        raise TransformError("parse", str(e)) from e
    if (src.get("options") or {}).get("normalize", "nfc") != "none":
        from ..text import nfc_tree           # é one way, whatever the sender typed (roadmap item 57)
        tree = nfc_tree(tree)
    lap("parse")

    try:
        with reference.scope(spec.get("reference_tables"), base_dir), mapping_mod.params_scope(spec.get("params")):
            tree = mapping_mod.apply_mapping(tree, spec.get("mapping"))
    except mapping_mod.MappingError as e:
        raise TransformError("mapping", str(e)) from e
    lap("mapping")

    from .. import charsets                 # values the target's character set can't carry (roadmap item 57.2)
    try:
        tree = charsets.apply(tree, spec)
    except charsets.CharsetError as e:
        raise TransformError("charset", str(e)) from e

    try:
        out = formats.serialize(tree, tgt_fmt, tgt.get("options"))
    except formats.FormatError as e:
        raise TransformError("serialize", str(e)) from e
    lap("serialize")

    if xslt.get("post"):
        if tgt_fmt != "xml":
            raise TransformError("xslt", "xslt.post requires an XML target")
        out = run_xslt(out, xslt["post"], base_dir, xslt.get("params"))
        lap("xslt_post")

    return TransformResult(out, formats.content_type(tgt_fmt, tgt.get("options")), tree, timings)
