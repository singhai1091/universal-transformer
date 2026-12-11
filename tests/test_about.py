"""Admin › About: version, build and release notes from app/release_notes.yaml."""
from app import about

TOK = {"X-Admin-Token": "admin-secret"}


def test_about(client):
    r = client.get("/api/v1/about", headers=TOK)
    assert r.status_code == 200
    a = r.json()
    assert a["name"] == "Parley" and a["version"] == about.version() == a["releases"][0]["version"]
    assert a["released"] and a["releases"][0]["sections"][0]["items"]
    assert {"commit", "python", "database", "server_started"} <= set(a["build"])
    assert client.get("/openapi.json").json()["info"]["version"] == about.version()


def test_needs_sign_in():
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app).get("/api/v1/about").status_code == 401


def test_release_notes_are_well_formed():
    n = about.notes()
    versions = [r["version"] for r in n["releases"]]
    assert n["current"] in versions and len(set(versions)) == len(versions)
    for r in n["releases"]:
        assert r["date"] and r["sections"]
        for sc in r["sections"]:
            assert sc["title"] and all(i["title"] and i["text"] for i in sc["items"])
