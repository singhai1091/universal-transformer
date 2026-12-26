import os
import shutil
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp())
shutil.copytree(Path(__file__).parent.parent / "integrations", _tmp / "integrations")
os.environ["UT_DATABASE_URL"] = os.getenv("UT_TEST_DB") or f"sqlite:///{_tmp / 'test.db'}"
os.environ["UT_INTEGRATIONS_DIR"] = str(_tmp / "integrations")
os.environ["UT_ADMIN_TOKEN"] = "admin-secret"
os.environ["UT_INITIAL_ADMIN_PASSWORD"] = "Admin#2026"
os.environ["UT_DELIVERY_RETRIES"] = "1"
os.environ["UT_JOBS"] = "off"
os.environ["UT_QUEUE_WORKERS"] = "0"      # tests drive the queue themselves (tests/test_items_queue.py)
os.environ["UT_LARGE_FILE_WORKERS"] = "0"   # and large files (tests/test_items_large_files.py)
os.environ["UT_LARGE_FILE_STORE"] = f"file://{_tmp / 'large'}"
os.environ["UT_LARGE_FILE_MIN_FREE_MB"] = "1"
os.environ["CHANNEL_JWT_SECRET"] = "a-very-long-test-secret-for-hs256-signing"
os.environ["STATEMENT_API_KEY"] = "stmt-key"
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(Path(__file__).parent / "licence"))
import dev as _devlicence  # noqa: E402
os.environ["UT_LICENCE"] = _devlicence.issue(days=30)    # Parley won't start without a licence (item 11)
os.environ.pop("UT_LICENCE_FILE", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient

import app.regression as _regression

_regression.ASYNC = False      # regression runs started by a submitted change run inline in tests  # noqa: E402
import app.protect_rules as _pr  # noqa: E402
_pr.ASYNC = False

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin():
    return {"X-Admin-Token": "admin-secret"}


@pytest.fixture
def integrations_dir():
    return _tmp / "integrations"


CSRF = {"X-UT-CSRF": "1"}
_checker = {}


def checker_client(client):
    """A signed-in person with the approver role (the 'checker')."""
    if "c" not in _checker:
        client.post("/api/v1/users", json={"username": "checker", "password": "Check#2026", "role": "approver"},
                    headers={"X-Admin-Token": "admin-secret"})
        c = TestClient(app)
        r = c.post("/api/v1/auth/login", json={"username": "checker", "password": "Check#2026"})
        assert r.status_code == 200, r.text
        _checker["c"] = c
    return _checker["c"]


def apply_change(client, integration_id, content=None, delete=False):
    """Propose a change with the automation token (maker) and approve it as the checker."""
    tok = {"X-Admin-Token": "admin-secret"}
    if delete:
        r = client.delete(f"/api/v1/integrations/{integration_id}", headers=tok)
    else:
        r = client.put(f"/api/v1/integrations/{integration_id}", json={"content": content}, headers=tok)
    assert r.status_code == 202, r.text
    cid = r.json()["change_id"]
    a = checker_client(client).post(f"/api/v1/changes/{cid}/approve", json={"comment": "ok"}, headers=CSRF)
    assert a.status_code == 200, a.text
    return cid


def write_running(name: str, text: str | None) -> None:
    """Change a running configuration OUTSIDE maker-checker (to test drift detection): a direct change in the
    config store (database mode) or on disk (files mode). text=None removes it."""
    from app.registry import registry
    if registry.store:
        if text is None:
            registry.store.remove(name, source="direct", user="outside")
        else:
            import yaml
            registry.store.put(name, text, integration_id=(yaml.safe_load(text) or {}).get("id"),
                               source="direct", user="outside")
    else:
        p = registry.dir / name
        p.unlink() if text is None else p.write_text(text)
