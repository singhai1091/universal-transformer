"""Read message definitions (XSD, JSON Schema) into a flat list of fields.

Each field: path (mapping syntax, [*] for repeating, @attr, #text), type, min/max
occurs, whether it is mandatory (it and all its ancestors are required), max
length, pattern, allowed codes and description. Used by the create-from-file
wizard (a definition instead of a sample) and by the format directory.
Parsing is local: no network access, external entities and imports are not fetched.
"""
from __future__ import annotations

import json
import re
from typing import Any

from lxml import etree

XS = "http://www.w3.org/2001/XMLSchema"
MAX_DEPTH = 30
NUMERIC = {"decimal", "integer", "int", "long", "short", "byte", "nonNegativeInteger", "positiveInteger",
           "unsignedInt", "unsignedLong", "double", "float"}
DATES = {"date", "dateTime", "time", "gYear", "gYearMonth"}


class SchemaError(ValueError):
    pass


def _local(name: str | None) -> str:
    return (name or "").split(":")[-1]


def _q(tag: str) -> str:
    return f"{{{XS}}}{tag}"


def _doc(el) -> str | None:
    d = el.find(f"{_q('annotation')}/{_q('documentation')}")
    return " ".join(d.text.split()) if d is not None and d.text else None


def _occurs(el) -> tuple[int, int | None]:
    mn = int(el.get("minOccurs", "1"))
    mx = el.get("maxOccurs", "1")
    return mn, (None if mx == "unbounded" else int(mx))


class _Xsd:
    def __init__(self, text: str | bytes):
        data = text.encode() if isinstance(text, str) else text
        parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True)
        try:
            self.root = etree.fromstring(data, parser)
        except etree.XMLSyntaxError as e:
            raise SchemaError(f"Not a valid XSD file: {e}") from e
        if etree.QName(self.root).localname != "schema":
            raise SchemaError("Not an XSD: the root element must be xs:schema")
        self.ctypes = {c.get("name"): c for c in self.root.findall(_q("complexType"))}
        self.stypes = {c.get("name"): c for c in self.root.findall(_q("simpleType"))}
        self.elements = {e.get("name"): e for e in self.root.findall(_q("element"))}
        self.groups = {g.get("name"): g for g in self.root.findall(_q("group"))}
        self.fields: list[dict] = []

    # simple type facets
    def simple(self, type_name: str | None, el=None) -> dict:
        info: dict[str, Any] = {"type": "text"}
        node = el
        name = _local(type_name)
        seen = 0
        while seen < 10:
            seen += 1
            if node is None:
                if name in NUMERIC:
                    info["type"] = "number"
                    return info
                if name in DATES:
                    info["type"] = "date" if name != "time" else "text"
                    return info
                if name == "boolean":
                    info["type"] = "boolean"
                    return info
                node = self.stypes.get(name)
                if node is None:
                    return info
            restr = node.find(_q("restriction"))
            if restr is None:
                return info
            for f in restr:
                if not isinstance(f.tag, str):
                    continue
                tag, v = etree.QName(f).localname, f.get("value")
                if tag == "maxLength":
                    info.setdefault("max_length", int(v))
                elif tag == "minLength":
                    info.setdefault("min_length", int(v))
                elif tag == "length":
                    info.setdefault("max_length", int(v))
                    info.setdefault("min_length", int(v))
                elif tag == "pattern":
                    info.setdefault("pattern", v)
                elif tag == "enumeration":
                    info.setdefault("_enum", []).append(v)
                elif tag in ("totalDigits", "fractionDigits"):
                    info.setdefault(tag, int(v))
            if "_enum" in info and "codes" not in info:
                info["codes"] = info.pop("_enum")
            name, node = _local(restr.get("base")), None
        return info

    def walk_particles(self, container, path: str, mandatory: bool, depth: int, in_choice: bool = False) -> None:
        for child in container:
            if not isinstance(child.tag, str):
                continue
            tag = etree.QName(child).localname
            if tag == "element":
                self.element(child, path, mandatory and not in_choice, depth)
            elif tag in ("sequence", "all"):
                mn, _ = _occurs(child)
                self.walk_particles(child, path, mandatory and mn > 0, depth, in_choice)
            elif tag == "choice":
                self.walk_particles(child, path, mandatory, depth, True)
            elif tag == "group" and child.get("ref"):
                g = self.groups.get(_local(child.get("ref")))
                if g is not None:
                    self.walk_particles(g, path, mandatory, depth, in_choice)

    def attributes(self, node, path: str, mandatory: bool) -> None:
        for a in node.findall(_q("attribute")):
            name = a.get("name") or _local(a.get("ref"))
            info = self.simple(a.get("type"), a.find(_q("simpleType")))
            self.add(f"{path}.@{name}", info, 1 if a.get("use") == "required" else 0, 1,
                     mandatory and a.get("use") == "required", _doc(a))

    def complex(self, ct, path: str, mandatory: bool, depth: int) -> None:
        sc = ct.find(_q("simpleContent"))
        if sc is not None:
            ext = sc.find(_q("extension"))
            if ext is None:
                ext = sc.find(_q("restriction"))
            self.add(f"{path}.#text", self.simple(ext.get("base") if ext is not None else None), 1, 1, mandatory, None)
            if ext is not None:
                self.attributes(ext, path, mandatory)
            return
        cc = ct.find(_q("complexContent"))
        if cc is not None:
            ext = cc.find(_q("extension"))
            if ext is not None:
                base = self.ctypes.get(_local(ext.get("base")))
                if base is not None:
                    self.complex(base, path, mandatory, depth + 1)
                self.walk_particles(ext, path, mandatory, depth)
                self.attributes(ext, path, mandatory)
            return
        self.walk_particles(ct, path, mandatory, depth)
        self.attributes(ct, path, mandatory)

    def element(self, el, parent: str, mandatory: bool, depth: int) -> None:
        if depth > MAX_DEPTH:
            return
        if el.get("ref"):
            target = self.elements.get(_local(el.get("ref")))
            if target is None:
                return
            mn, mx = _occurs(el)
            name, decl = target.get("name"), target
        else:
            mn, mx = _occurs(el)
            name, decl = el.get("name"), el
        seg = name + ("[*]" if (mx is None or mx > 1) else "")
        path = f"{parent}.{seg}" if parent else seg
        req = mandatory and mn > 0
        ctype = decl.find(_q("complexType"))
        if ctype is None and decl.get("type") and _local(decl.get("type")) in self.ctypes:
            ctype = self.ctypes[_local(decl.get("type"))]
        if ctype is not None:
            before = len(self.fields)
            self.complex(ctype, path, req, depth + 1)
            if len(self.fields) == before:                 # empty complex element
                self.add(path, {"type": "empty"}, mn, mx, req, _doc(decl))
            return
        info = self.simple(decl.get("type"), decl.find(_q("simpleType")))
        self.add(path, info, mn, mx, req, _doc(decl))

    def add(self, path, info, mn, mx, req, doc) -> None:
        f = {"path": path, "type": info.get("type", "text"), "min_occurs": mn, "max_occurs": mx, "mandatory": req}
        for k in ("max_length", "min_length", "pattern", "codes", "totalDigits", "fractionDigits"):
            if k in info:
                f[k] = info[k]
        if doc:
            f["description"] = doc
        self.fields.append(f)

    def run(self, root_element: str | None) -> tuple[str, list[dict]]:
        if not self.elements:
            raise SchemaError("The XSD declares no top-level element")
        name = root_element or next(iter(self.elements))
        if name not in self.elements:
            raise SchemaError(f"No top-level element '{name}' (available: {', '.join(self.elements)})")
        self.element(self.elements[name], "", True, 0)
        return name, self.fields


def xsd_fields(text: str | bytes, root_element: str | None = None) -> dict:
    x = _Xsd(text)
    root, fields = x.run(root_element)
    return {"format": "xml", "root": root, "roots": list(x.elements), "fields": fields,
            "namespace": x.root.get("targetNamespace")}


# ------------------------------------------------------------------ JSON Schema
def jsonschema_fields(text: str | bytes) -> dict:
    try:
        schema = json.loads(text)
    except ValueError as e:
        raise SchemaError(f"Not valid JSON: {e}") from e
    defs = {**(schema.get("definitions") or {}), **(schema.get("$defs") or {})}
    fields: list[dict] = []

    def resolve(node):
        seen = 0
        while isinstance(node, dict) and "$ref" in node and seen < 20:
            ref = node["$ref"]
            if not ref.startswith("#/"):
                raise SchemaError(f"Only local $ref is supported (got {ref}): Parley never fetches external files")
            node = defs.get(ref.split("/")[-1], {})
            seen += 1
        return node

    def walk(node, path, mandatory, depth):
        node = resolve(node)
        if depth > MAX_DEPTH or not isinstance(node, dict):
            return
        for key in ("allOf",):
            for sub in node.get(key) or []:
                walk(sub, path, mandatory, depth + 1)
        t = node.get("type")
        if isinstance(t, list):
            t = next((x for x in t if x != "null"), "string")
        if t == "object" or "properties" in node:
            req = set(node.get("required") or [])
            for name, sub in (node.get("properties") or {}).items():
                walk(sub, f"{path}.{name}" if path else name, mandatory and name in req, depth + 1)
            return
        if t == "array":
            walk(node.get("items") or {}, f"{path}[*]", mandatory and (node.get("minItems") or 0) > 0, depth + 1)
            return
        f = {"path": path, "type": {"integer": "number", "number": "number", "boolean": "boolean"}.get(t, "text"),
             "mandatory": mandatory}
        if node.get("format") in ("date", "date-time"):
            f["type"] = "date"
        for src, dst in (("maxLength", "max_length"), ("minLength", "min_length"), ("pattern", "pattern"),
                         ("enum", "codes"), ("description", "description")):
            if src in node:
                f[dst] = node[src]
        fields.append(f)

    walk(schema, "", True, 0)
    if not fields:
        raise SchemaError("The JSON Schema defines no fields")
    return {"format": "json", "root": None, "roots": [], "fields": fields}


def detect(name: str, text: str) -> str | None:
    low = name.lower()
    head = text.lstrip()[:2000]
    if low.endswith(".xsd") or re.search(r"<(\w+:)?schema[\s>]", head) and XS in head:
        return "xsd"
    if low.endswith((".schema.json", ".jsonschema")) or ('"$schema"' in head and head.startswith("{")):
        return "jsonschema"
    return None


def read_definition(name: str, text: str, root_element: str | None = None) -> dict:
    kind = detect(name, text)
    if kind == "xsd":
        return xsd_fields(text, root_element)
    if kind == "jsonschema":
        return jsonschema_fields(text)
    raise SchemaError("Not an XSD or JSON Schema file")
