"""Shared setup for all test-automation suites: isolated database, no background jobs, imports from the repo."""
import os
import sys
import tempfile
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))           # framework
sys.path.insert(0, str(HOME.parent))    # the Parley app

_tmp = tempfile.mkdtemp(prefix="parley-ta-")
os.environ.setdefault("UT_JOBS", "off")
os.environ.setdefault("UT_DATABASE_URL", f"sqlite:///{_tmp}/test-automation.db")
os.environ.setdefault("UT_INTEGRATIONS_DIR", _tmp)
