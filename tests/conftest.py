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
os.environ["CHANNEL_JWT_SECRET"] = "a-very-long-test-secret-for-hs256-signing"
os.environ["STATEMENT_API_KEY"] = "stmt-key"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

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
