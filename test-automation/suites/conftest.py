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


# ------------------------------------------------------------------ a running Parley (api and ui suites)
# Started here by default; PARLEY_ENV=local | render | client-test uses environments.yaml instead.
import pytest  # noqa: E402


@pytest.fixture(scope="session")
def parley():
    from framework import live
    name = os.getenv("PARLEY_ENV", "self")
    if name != "self":
        p = live.from_environment(name)
        yield p
        p.close()
        return
    from framework.partners import GitPartner, HttpsPartner, SftpPartner, TeamsPartner
    extras, env = {}, {}
    https = HttpsPartner()
    extras["https"], env = https, {**env, **https.env()}
    git = GitPartner()
    extras["git"], env = git, {**env, **git.env()}
    teams = TeamsPartner()
    extras["teams"], env = teams, {**env, **teams.env()}
    try:
        sftp = SftpPartner()
        extras["sftp"], env = sftp, {**env, **sftp.env()}
    except ImportError:                       # asyncssh is a test requirement (requirements-dev.txt)
        sftp = None
    p, srv = live.start_self(env, extras)
    yield p
    p.close()
    srv.stop()
    https.stop()
    git.stop()
    teams.stop()
    if sftp:
        sftp.stop()


@pytest.fixture
def self_hosted(parley):
    """For checks that need a partner system on this machine or the server's own settings."""
    if not parley.self_hosted:
        pytest.skip("needs the Parley started by the suite (partner systems and settings made for the run)")
    return parley
