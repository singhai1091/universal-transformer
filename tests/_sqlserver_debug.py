"""Temporary CI debug: where does the XSD content change on SQL Server?"""
import os, sys, yaml
sys.path.insert(0, os.getcwd())
os.environ.setdefault("UT_JOBS", "off")
from tests.test_items_validation import XSD, JSON_SCHEMA, cfg
extra = yaml.dump({"validation": {"output_schema": {"type": "xsd", "content": XSD, "name": "pay.xsd"}}})
text = cfg(extra)
from app.db import init_db, SessionLocal, ConfigFile
init_db()
from app.registry import registry
registry.store.put("dbg.yaml", text.replace("val-demo", "dbg"), integration_id="dbg", source="direct", user="ci")
with SessionLocal() as db:
    back = db.get(ConfigFile, "dbg.yaml").content
print("same text back:", back == text.replace("val-demo", "dbg"))
if back != text.replace("val-demo", "dbg"):
    import difflib
    for l in difflib.unified_diff(text.replace("val-demo","dbg").splitlines(), back.splitlines(), lineterm=""):
        print(repr(l))
i = registry.get("dbg")
print("xsd same:", i.validation.output_schema.content == XSD)
print(repr(i.validation.output_schema.content[:300]))
