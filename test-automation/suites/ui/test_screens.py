"""Browser checks (Playwright, headless Chromium) of the screens, against the Parley the suite starts or an
environment from environments.yaml: sign in, open every menu entry and every Quality view, and fail on any
script error or failed API call. Screenshots of each screen go to test-automation/reports/ui/ (not committed).
Includes the screens added in the 18 Dec 2026 round: Operations › Large files with a processed file.

Install once: pip install playwright && python -m playwright install chromium
"""
import hashlib
import json
import secrets
from pathlib import Path

import httpx
import pytest

pw = pytest.importorskip("playwright.sync_api", reason="pip install playwright && python -m playwright install chromium")

SHOTS = Path(__file__).resolve().parents[2] / "reports" / "ui"
TABS = ["dashboard", "messages", "integrations", "depmap", "formats", "reftables", "matching", "quality",
        "protection", "glossary", "users", "roles", "settings", "audit", "approvals", "about"]
QUALITY_VIEWS = ["regression", "cases", "repairs", "compliance", "drift", "health", "large", "merge", "replay", "recon"]


@pytest.fixture(scope="module")
def page(parley):
    """A signed-in browser page, as the maker (the environment's test user, or the suite's own administrator)."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"Chromium not installed ({e.__class__.__name__}): python -m playwright install chromium")
        pg = browser.new_page(viewport={"width": 1440, "height": 950})
        pg.errors, pg.bad_calls = [], []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.on("response", lambda r: pg.bad_calls.append(f"{r.status} {r.url}")
              if "/api/" in r.url and r.status >= 500 else None)
        pg.goto(parley.url + "/login")
        pg.fill("input[type=text], input[name=username], #login-user", parley.user)
        pg.fill("input[type=password]", parley.password)
        pg.keyboard.press("Enter")
        pg.wait_for_selector("nav button[data-tab='dashboard']", timeout=15000)
        yield pg
        browser.close()


def _clean(page, where):
    errs, bad = list(page.errors), list(page.bad_calls)
    page.errors.clear()
    page.bad_calls.clear()
    assert not errs, f"script error on {where}: {errs}"
    assert not bad, f"server error on {where}: {bad}"


@pytest.mark.parametrize("tab", TABS)
def test_every_screen_opens_without_errors(page, tab):
    if not page.locator(f"nav button[data-tab='{tab}']").count():
        pytest.skip(f"the test user can't open {tab} here")
    page.evaluate(f"showTab('{tab}')")
    page.wait_for_timeout(700)
    page.screenshot(path=str(SHOTS / f"{tab}.png"))
    _clean(page, tab)


@pytest.mark.parametrize("view", QUALITY_VIEWS)
def test_every_quality_view_opens(page, view):
    page.evaluate(f"goQuality('{view}')")
    page.wait_for_timeout(700)
    assert page.locator(f"#q-views [data-v='{view}'].active, #q-views [data-v='{view}'][aria-pressed='true']") \
        .count() or page.evaluate("qview") == view
    page.screenshot(path=str(SHOTS / f"quality-{view}.png"))
    _clean(page, f"Quality › {view}")


def test_large_files_screen_shows_a_processed_file(page, parley):
    iid = parley.deploy(f"""id: ta-ui-large-{secrets.token_hex(2)}
name: Test automation - large file for the screen
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: csv}}
target: {{format: csv}}
large_file: {{enabled: true, chunk_records: 500}}
mapping:
  fields: [{{from: "rows[*].id", to: "rows[*].id"}}, {{from: "rows[*].amount", to: "rows[*].amount"}}]
""")
    data = ("id,amount\n" + "".join(f"R{i},{i}.00\n" for i in range(1, 2001))).encode()
    with httpx.Client(base_url=parley.url, timeout=60) as c:
        fid = c.post(f"/api/v1/large-files/upload/{iid}?name=ui-check.csv", content=data,
                     headers={"X-Content-SHA256": hashlib.sha256(data).hexdigest()}).json()["file_id"]
    parley.wait(lambda: parley.get(f"/api/v1/large-files/{fid}").json()["status"] == "completed", "file done", 60)
    page.evaluate("goQuality('large')")
    page.wait_for_selector(f"#q-list [data-lf='{fid}']", timeout=10000)
    page.click(f"#q-list [data-lf='{fid}']")
    page.wait_for_selector("#q-detail h4", timeout=10000)
    text = page.inner_text("#q-detail")
    for words in ("ui-check.csv", "completed", "2,000 read", "Settings used for this file", "Records per chunk"):
        assert words in text, f"'{words}' not on the Large files screen"
    assert page.locator("#q-detail a[href$='/output']").count() == 1      # download offered
    page.screenshot(path=str(SHOTS / "quality-large-file.png"), full_page=True)
    _clean(page, "Operations › Large files")


def test_merge_window_screen_shows_a_window_and_closes_it(page, parley):
    iid = parley.deploy(f"""id: ta-ui-merge-{secrets.token_hex(2)}
name: Test automation - merge window for the screen
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: csv}}
merge: {{enabled: true, every_minutes: null, group_by: [carrier], fields: [{{to: carrier, from: carrier}}, {{to: shipments, count: true}}]}}
mapping:
  fields: [{{from: carrier, to: carrier}}]
""".replace("merge: {enabled: true, every_minutes: null,", "merge: {enabled: true, close: {every_minutes: null},"))
    wid = None
    for c in ("NORTH", "SOUTH", "NORTH"):
        wid = parley.ingest(iid, json.dumps({"carrier": c})).json()["merge_window"]
    page.evaluate("goQuality('merge')")
    page.wait_for_selector(f"#q-list [data-mg='{wid}']", timeout=10000)
    page.click(f"#q-list [data-mg='{wid}']")
    page.wait_for_selector("#mg-close", timeout=10000)
    text = page.inner_text("#q-detail")
    for words in ("open", "3 (3 records, 3 waiting)", "Settings used for this window", "one summary row per carrier", "shipments"):
        assert words in text, f"'{words}' not on the Merge windows screen"
    page.on("dialog", lambda d: d.accept())
    page.click("#mg-close")
    page.wait_for_selector("#q-detail a.btn[data-open]", timeout=15000)      # "Open the merged output"
    assert parley.get(f"/api/v1/merge/windows/{wid}").json()["status"] == "closed"
    page.screenshot(path=str(SHOTS / "quality-merge-window.png"), full_page=True)
    _clean(page, "Operations › Merge windows")


def test_a_replied_message_shows_its_reply_and_the_filter_finds_it(page, parley):
    tag = secrets.token_hex(2)
    out = parley.deploy(f"""id: ta-ui-out-{tag}
name: Test automation - payment out
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
expect_reply: {{key: MsgId}}
mapping:
  fields: [{{from: batch, to: MsgId}}]
""")
    inn = parley.deploy(f"""id: ta-ui-in-{tag}
name: Test automation - payment status in
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
reply_for: {{integration: {out}, key: original, status: sts, accepted: [ACCP], rejected: [RJCT]}}
mapping:
  fields: [{{from: sts, to: status}}]
""")
    mid = parley.ingest(out, json.dumps({"batch": f"UI-{tag}"})).headers["X-Message-Id"]
    parley.ingest(inn, json.dumps({"original": f"UI-{tag}", "sts": "RJCT"}))
    page.evaluate("showTab('messages')")
    page.select_option("#f-reply", "rejected")
    page.wait_for_selector(f"#rows tr[data-id='{mid}']", timeout=10000)
    assert "rejected by the partner" in page.inner_text(f"#rows tr[data-id='{mid}']")
    page.evaluate(f"openMessage('{mid}')")
    page.wait_for_function("document.querySelector('#d-body') && "
                           "document.querySelector('#d-body').innerText.includes('rejected by the partner')", timeout=10000)
    assert page.locator("#d-body a[data-open]").count() >= 1                    # the reply, one click away
    page.screenshot(path=str(SHOTS / "message-reply.png"), full_page=True)
    page.select_option("#f-reply", "")
    _clean(page, "Messages › reply")


def test_a_message_waiting_for_its_dependency_shows_what_it_waits_for(page, parley):
    tag = secrets.token_hex(2)
    acc = parley.deploy(f"""id: ta-ui-acc-{tag}
name: Test automation - accounts first
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: "accounts[*].id", to: "items[*].id"}}]
""")
    con = parley.deploy(f"""id: ta-ui-con-{tag}
name: Test automation - contacts after accounts
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
depends_on: [{{integration: {acc}, key: "contacts[*].account_id", matches: "accounts[*].id", within_minutes: 5}}]
mapping:
  fields: [{{from: "contacts[*].id", to: "items[*].id"}}]
""")
    mid = parley.ingest(con, json.dumps({"contacts": [{"id": "C-1", "account_id": f"A-{tag}"}]})).json()["message_id"]
    page.evaluate("showTab('messages')")
    page.select_option("#f-status", "waiting")
    page.wait_for_selector(f"#rows tr[data-id='{mid}']", timeout=10000)
    page.evaluate(f"openMessage('{mid}')")
    page.wait_for_function("document.querySelector('#d-body') && "
                           f"document.querySelector('#d-body').innerText.includes('A-{tag}')", timeout=10000)
    page.screenshot(path=str(SHOTS / "message-waiting.png"), full_page=True)
    page.select_option("#f-status", "")
    _clean(page, "Messages › waiting")


def test_the_flow_view_draws_an_integration_and_links_to_the_next_one(page, parley):
    tag = secrets.token_hex(2)
    target = parley.deploy(f"""id: ta-ui-fvt-{tag}
name: Test automation - flow target
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: id}}]
""")
    router = parley.deploy(f"""id: ta-ui-fvr-{tag}
name: Test automation - flow router
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: id}}]
routing:
  routes: [{{to: {target}}}]
""")
    mid = parley.ingest(router, json.dumps({"id": "UI-1"})).headers["X-Message-Id"]
    page.evaluate("showTab('integrations')")
    page.evaluate(f"openIntegration('{router}').then(()=>setIView('flow'))")
    page.wait_for_selector("#i-flow .flowstep[data-step='routing']", timeout=10000)
    assert page.locator("#i-flow .flowstep").count() == 3
    page.screenshot(path=str(SHOTS / "integration-flow.png"), full_page=True)
    page.evaluate(f"document.querySelector(\"#i-flow a[data-flow-int='{target}']\").click()")   # on to the next one
    page.wait_for_function(f"document.querySelector('#i-flow') && "
                           f"document.querySelector('#i-flow').innerText.includes('{target}')", timeout=10000)
    page.evaluate("setIView('config')")
    page.evaluate("showTab('messages')")
    page.evaluate(f"openMessage('{mid}')")
    page.wait_for_selector("#d-flow .flowstep[data-status='done']", timeout=10000)
    assert page.locator("#d-flow .flowstep[data-status='done']").count() == 3
    page.screenshot(path=str(SHOTS / "message-flow.png"), full_page=True)
    _clean(page, "Integrations › flow")


def test_an_operator_undoes_a_delivered_message_from_its_drawer(page, parley):
    tag = secrets.token_hex(2)
    cancel = parley.deploy(f"""id: ta-ui-cxl-{tag}
name: Test automation - cancellation
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: Order.Id, to: Cancel.Id}}]
""")
    erp = parley.deploy(f"""id: ta-ui-erp-{tag}
name: Test automation - ERP order (undo by hand)
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
compensate: {{integration: {cancel}, when: manual}}
mapping:
  fields: [{{from: id, to: Order.Id}}]
""")
    mid = parley.ingest(erp, json.dumps({"id": f"UI-{tag}"})).headers["X-Message-Id"]
    page.evaluate("showTab('messages')")
    page.evaluate(f"openMessage('{mid}')")
    page.wait_for_selector("#d-undo:not(.hidden)", timeout=10000)
    page.evaluate("window.prompt = () => 'customer cancelled the order'")     # the reason asked for
    page.click("#d-undo")
    page.wait_for_selector("#d-flow .flowstep[data-step='undo'][data-status='done']", timeout=10000)
    assert page.locator("#d-undo.hidden").count() == 1
    page.screenshot(path=str(SHOTS / "message-undone.png"), full_page=True)
    _clean(page, "Messages › undo")


def test_a_changed_partner_api_definition_shows_in_schema_drift(page, parley):
    """Partner API definitions (roadmap 39): the watched list, and the finding for a removed field with its fix."""
    v1 = {"openapi": "3.0.3", "paths": {"/orders": {"post": {"requestBody": {"content": {"application/json": {"schema": {
        "type": "object", "properties": {"orderNo": {"type": "string"}, "customer": {"type": "string"}}}}}}}}}}
    v2 = json.loads(json.dumps(v1).replace('"customer"', '"customerName"'))
    iid = parley.deploy(f"""id: ta-ui-apiw-{secrets.token_hex(2)}
name: Test automation - partner API on the screen
source: {{format: json}}
target: {{format: json}}
api_definition: {{operation: POST /orders}}
mapping:
  fields: [{{from: id, to: orderNo}}, {{from: buyer, to: customer}}]
""")
    for doc in (v1, v2):
        assert parley.post(f"/api/v1/api-watch/{iid}/definition", json={"content": json.dumps(doc)}).status_code == 200
    fid = next(f["id"] for f in parley.get(f"/api/v1/drift?integration={iid}").json()["items"] if f["kind"] == "api")
    page.evaluate("goQuality('drift')")
    page.wait_for_selector(f"#q-list [data-dr='{fid}']", timeout=10000)
    page.click(f"#q-list [data-dr='{fid}']")
    page.wait_for_selector("#dr-fix", timeout=10000)
    text = page.inner_text("#q-detail")
    for words in ("The partner's API definition changed", "POST /orders", "what Parley sends", "high",
                  "the mapping uses this field"):
        assert words in text, f"'{words}' not on the finding"
    assert page.input_value("#dr-new") == "customerName"
    page.screenshot(path=str(SHOTS / "quality-api-definition-finding.png"), full_page=True)
    page.click("#q-list [data-aw]")
    page.wait_for_selector("#aw-check", timeout=10000)
    assert iid in page.inner_text("#q-detail") and "uploaded by hand" in page.inner_text("#q-detail")
    assert page.locator(f"#q-detail [data-aw-acc='{iid}']").count() == 1
    page.screenshot(path=str(SHOTS / "quality-api-definitions.png"), full_page=True)
    _clean(page, "Quality checks › Schema drift › Partner API definitions")


def test_a_replay_is_started_from_the_screen_and_shows_its_progress(page, parley):
    """Replays (roadmap 34): a system's messages of today sent again to a new system, chosen on the screen."""
    tag = secrets.token_hex(2)
    system = f"UI order desk {tag}"
    src = parley.deploy(f"""id: ta-ui-rp-a-{tag}
name: Test automation - old system
inbound: {{type: http, auth: {{type: none}}, system: '{system}'}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: ref}}]
""")
    new = parley.deploy(f"""id: ta-ui-rp-c-{tag}
name: Test automation - new system
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: orderNumber}}]
""")
    for n in range(3):
        assert parley.ingest(src, json.dumps({"id": f"UI-{tag}-{n}"})).status_code == 200
    page.evaluate("goQuality('replay')")
    page.wait_for_selector("#rp-new:not(.hidden)", timeout=10000)
    page.click("#rp-new")
    page.wait_for_selector("#rp-sys", timeout=10000)
    page.select_option("#rp-sys", system)
    page.check(f"#rp-tg input[value='{new}']")
    page.wait_for_function("document.querySelector('#rp-prev') && document.querySelector('#rp-prev').innerText.includes('3 message')",
                           timeout=10000)
    page.screenshot(path=str(SHOTS / "quality-replay-new.png"), full_page=True)
    page.once("dialog", lambda d: d.accept())                     # the reconfirmation
    page.click("#rp-go")
    item = page.locator("#q-list [data-rp]", has_text=system).first
    item.wait_for(timeout=10000)
    jid = item.get_attribute("data-rp")
    parley.wait(lambda: parley.get(f"/api/v1/replays/{jid}").json()["status"] == "done", "replay done", 60)
    page.click(f"#q-list [data-rp='{jid}']")
    page.wait_for_function("document.querySelector('#q-detail').innerText.includes('done')", timeout=15000)
    text = page.inner_text("#q-detail")
    for words in (system, new, "3 of 3", "Sent"):
        assert words in text, f"'{words}' not on the replay"
    assert parley.get(f"/api/v1/messages?integration={new}").json()["total"] == 3
    page.screenshot(path=str(SHOTS / "quality-replay.png"), full_page=True)
    _clean(page, "Data maintenance › Replays")


def test_a_reconciliation_is_run_decided_on_the_screen(page, parley):
    """Reconciliation (roadmap 50): an uploaded extract against what Parley delivered; a person decides."""
    tag = secrets.token_hex(2)
    to_c = parley.deploy(f"""id: ta-ui-rc-{tag}
name: Test automation - orders to the new system
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: order.number}}, {{from: total, to: order.amount}}]
""")
    for oid, total in (("UI-1", 10), ("UI-2", 20), ("UI-4", 40)):
        assert parley.ingest(to_c, json.dumps({"id": oid, "total": total})).status_code == 200
    name = f"UI reconciliation {tag}"
    spec = f"""name: {name}
left: {{name: Old system, type: upload}}
right: {{name: New system, type: messages, integration: {to_c}, days: 1}}
key: {{left: OrderNo, right: order.number}}
fields: [{{left: Amount, right: order.amount, compare: number, rule: ask}}]
"""
    did = parley.post("/api/v1/reconciliations", json={"content": spec}).json()["id"]
    page.keyboard.press("Escape")                               # a message drawer left open by an earlier test
    page.evaluate("goQuality('recon')")
    page.wait_for_selector(f"#q-list [data-rc='{did}']", timeout=10000)
    page.click(f"#q-list [data-rc='{did}']")
    page.wait_for_selector(f"#q-list [data-rc='{did}'].sel", timeout=10000)
    page.wait_for_timeout(800)                                  # the list's own first pick has finished drawing
    try:
        page.wait_for_selector("[data-rc-file='left']", timeout=10000)
    except Exception:
        raise AssertionError("no file picker; the screen shows: " + page.inner_text("#q-detail")[:600])
    page.set_input_files("[data-rc-file='left']", files=[{"name": "old.csv", "mimeType": "text/csv",
                                                        "buffer": b"OrderNo,Amount\nUI-1,10\nUI-2,25\nUI-3,30\n"}])
    page.click("#rc-run")
    page.wait_for_selector("#rc-filter", timeout=15000)
    text = page.inner_text("#q-detail")
    for words in ("Only in Old system", "Only in New system", "Waiting for a decision", "UI-2", "UI-3", "UI-4"):
        assert words in text, f"'{words}' not on the run"
    page.screenshot(path=str(SHOTS / "quality-reconciliation.png"), full_page=True)
    row = page.locator("tr", has_text="UI-2").locator("[data-rc-n]")
    row.check()
    page.click("[data-rc-win='ignore']")
    page.wait_for_function("document.querySelector('#rc-run-box').innerText.includes('ignored')", timeout=10000)
    _clean(page, "Operations › Reconciliation")


def test_steps_are_run_from_the_flow_view_and_many_changed_at_once(page, parley):
    """Run steps (roadmap 51) from integration › Flow on a pasted sample; Change many… previews a rename."""
    tag = secrets.token_hex(2)
    iid = parley.deploy(f"""id: ta-ui-sr-{tag}
name: Test automation - run steps on the screen
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: order.id, to: ref}}, {{from: customer.name, to: buyer}}]
""")
    page.keyboard.press("Escape")
    page.evaluate("showTab('integrations')")
    page.evaluate(f"openIntegration('{iid}')")
    page.wait_for_function(f"selectedInt==='{iid}'", timeout=10000)
    page.evaluate("setIView('flow')")
    page.wait_for_selector("#sr-open", timeout=10000)
    page.click("#sr-open")
    page.select_option("#sr-src", "sample")
    page.fill("#sr-sample", json.dumps({"order": {"id": "UI-SR-1"}, "customer": {"name": "Lim"}}))
    page.click("#sr-go")
    page.wait_for_function("document.querySelector('#sr-note').innerText.includes('Ran without errors')", timeout=15000)
    out = page.text_content("#sr-out")                           # the step details are folded
    assert "UI-SR-1" in out and "not sent" in out
    page.click("#sr-out details:has-text('Map') summary")
    page.screenshot(path=str(SHOTS / "integration-run-steps.png"), full_page=True)
    page.click("#int-btn")
    page.click("#cs-open")
    page.wait_for_selector("#cs-find", timeout=10000)
    page.fill("#cs-find", "customer.name")
    page.fill("#cs-rep", "customer.fullName")
    page.click("#cs-prev")
    page.wait_for_selector(f"[data-cs='{iid}']", timeout=10000)
    assert page.is_checked(f"[data-cs='{iid}']")
    assert "customer.fullName" in page.inner_text("#cs-list")
    page.screenshot(path=str(SHOTS / "integrations-change-many.png"), full_page=True)
    page.click("#cs-x")
    _clean(page, "Integrations › Flow › Run steps; Change many…")


def test_ai_agents_are_switched_on_and_a_token_created(page, parley):
    """AI agents (roadmap 52): Settings switch, and an agent token from the user menu, shown once."""
    page.keyboard.press("Escape")
    assert parley.maker.put("/api/v1/agents/settings", json={"enabled": True}).status_code == 200
    try:
        page.reload()
        page.wait_for_selector("#user-btn", timeout=15000)
        page.wait_for_function("typeof loadAgentSettings==='function'", timeout=15000)
        page.evaluate("loadAgentSettings()")                           # settings loaded before the menu opens
        page.click("#user-btn")
        page.wait_for_selector("#m-agents:not(.hidden)", timeout=10000)   # the menu item is there
        page.keyboard.press("Escape")
        page.evaluate("agentTokens()")                                 # (the menu can still be opening on slow runners)
        page.wait_for_selector("#ag-name", timeout=10000)
        page.fill("#ag-name", f"UI test agent {secrets.token_hex(2)}")
        page.click("#ag-make")
        page.wait_for_selector("#ag-new pre", timeout=10000)
        token = page.inner_text("#ag-new pre")
        assert token.startswith("pmcp_") and "claude mcp add --transport http parley" in page.inner_text("#ag-new")
        page.screenshot(path=str(SHOTS / "agent-tokens.png"), full_page=True)
        r = httpx.post(parley.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                       headers={"Authorization": f"Bearer {token.strip()}"})
        assert r.status_code == 200 and r.json()["result"]["tools"]
        page.click("#ag-x")
    finally:
        parley.maker.put("/api/v1/agents/settings", json={"enabled": False})
    _clean(page, "User menu › Agent tokens")


def test_definition_conflicts_and_an_entity_on_the_glossary_screen(page, parley):
    """One meaning across systems (roadmap 55): a term written two ways, and one customer in two systems."""
    tag = secrets.token_hex(2)
    field = f"netui_{tag}"
    term = parley.post("/api/v1/glossary", json={"term": f"UI net amount {tag}", "definition": "Gross less discount",
                                                 "fields": [field]}).json()
    for n, calc in ((1, "{gross} - {discount}"), (2, "{gross} - {discount} - {tax}")):
        parley.deploy(f"""id: ta-ui-mn-{tag}-{n}
name: Test automation - net {n}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{calc: '{calc}', to: {field}}}]
""")
    page.keyboard.press("Escape")
    page.evaluate("showTab('glossary')")
    page.wait_for_selector("#gl-list [data-gl='__conf']", timeout=10000)
    page.click("#gl-list [data-gl='__conf']")
    page.wait_for_selector("#dc-term", timeout=10000)
    page.select_option("#dc-term", str(term["id"]))
    page.wait_for_function(f"document.querySelector('#gl-detail').innerText.includes('ta-ui-mn-{tag}-2')", timeout=10000)
    text = page.inner_text("#gl-detail")
    assert "Way 2" in text and "calculated as" in text and "would change" in text
    page.screenshot(path=str(SHOTS / "glossary-definition-conflicts.png"), full_page=True)
    parley.load_reference(f"xref-ui-{tag}", f"system,system_id,golden_id\nCRM,UI-{tag},G1\nERP,E-{tag},G1\n")
    page.click("#gl-list [data-gl='__ent']")
    page.fill("#en-q", f"UI-{tag}")
    page.click("#en-go")
    page.wait_for_function(f"document.querySelector('#en-out').innerText.includes('E-{tag}')", timeout=10000)
    page.screenshot(path=str(SHOTS / "glossary-find-entity.png"), full_page=True)
    _clean(page, "Business glossary › Definition conflicts; Find an entity")


def test_licence_screen_and_parley_stops_when_the_licence_runs_out(page, self_hosted, tmp_path):
    """Admin › Licence shows the licence and the servers; when the licence ends, Parley stops until an
    administrator uploads a renewal (item 11)."""
    from datetime import date, timedelta
    from framework import live
    lf, admin = self_hosted.extras["licence_file"], self_hosted.maker
    page.keyboard.press("Escape")
    page.click("#admin-btn")
    page.click("#admin-items button[data-tab='licence']")
    page.wait_for_selector("#lic-message", timeout=10000)
    assert page.inner_text("#lic-status") == "Active"
    assert "Development licence" in page.inner_text("#lic-dev")
    assert page.locator(".lic-hosts tr").count() >= 2                    # this server is listed
    page.screenshot(path=str(SHOTS / "licence.png"))
    good = lf.read_text(encoding="utf-8")
    try:
        lf.write_text(live.dev_licence(starts=date.today() - timedelta(days=40), expires=date.today() - timedelta(days=1),
                                       id="LIC-UI-ENDED"), encoding="utf-8")
        assert admin.post("/api/v1/licence/check").json()["status"] == "expired"
        assert admin.get("/api/v1/integrations").status_code == 503     # messages and screens stop
        page.reload()
        page.wait_for_selector("#lic-stop:not(.hidden)", timeout=10000)
        assert "ended on" in page.inner_text("#lic-stop-msg")
        page.screenshot(path=str(SHOTS / "licence-stopped.png"))
        renewal = tmp_path / "renewed-licence.json"
        renewal.write_text(live.dev_licence(days=90, id="LIC-UI-RENEWED"), encoding="utf-8")
        with page.expect_navigation(timeout=15000):
            page.set_input_files("#lic-stop-file", str(renewal))
        page.wait_for_selector("#lic-stop.hidden", state="attached", timeout=10000)
        assert admin.get("/api/v1/integrations").status_code == 200
        assert admin.get("/api/v1/licence").json()["id"] == "LIC-UI-RENEWED"
        expected = [c for c in page.bad_calls if c.startswith("503 ")]          # the screens refused while stopped
        assert expected and len(expected) == len(page.bad_calls), page.bad_calls
        page.bad_calls.clear()
    finally:
        lf.write_text(good, encoding="utf-8")
        admin.post("/api/v1/licence/check")
    _clean(page, "Licence")


def test_integrations_menu_and_the_more_button(page, parley):
    """Integrations: create and bulk actions in the menu's dropdown; the selected integration's less used
    actions under More, with Request deletion last."""
    iid = parley.deploy(f"""id: ta-ui-menu-{secrets.token_hex(2)}
name: Test automation - integrations menu
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: a, to: b}}]
""")
    page.keyboard.press("Escape")
    page.click("#int-label")                                     # the label still opens the screen directly
    page.wait_for_selector("#tab-integrations:not(.hidden)", timeout=10000)
    assert page.locator("#tab-integrations .ilist button").count() == 0     # nothing left above the list
    page.click("#int-btn")
    assert page.is_visible("#int-items")
    labels = page.locator("#int-items button:visible").all_inner_texts()
    for want in ("New integration", "Partners from a template", "Change many integrations", "Playground"):
        assert any(want in x for x in labels), (want, labels)
    page.screenshot(path=str(SHOTS / "integrations-menu.png"))
    page.click("#int-items button[data-tab='playground']")
    page.wait_for_selector("#tab-playground:not(.hidden)", timeout=10000)
    assert "active" in page.get_attribute("#int-label", "class")
    page.click("#int-btn")
    page.click("#new-int")                                       # opens the new-integration choices
    page.wait_for_selector(".choices", timeout=10000)
    assert page.is_visible("#tab-integrations")
    page.keyboard.press("Escape")
    page.evaluate("closeModal()")
    page.evaluate(f"openIntegration('{iid}')")
    page.wait_for_function(f"document.querySelector('#i-title').textContent==='{iid}'", timeout=10000)
    for gone in ("#i-sheet", "#i-pack", "#i-history", "#i-test", "#i-delete"):
        assert not page.is_visible(gone), gone                   # folded under More
    for kept in ("#i-tests", "#i-conn", "#i-save", "#i-more"):
        assert page.is_visible(kept), kept
    page.click("#i-more")
    items = page.locator("#i-more-items > :visible").all_inner_texts()
    assert items[:4] == ["Mapping sheet", "Audit pack", "History", "Test in Playground"], items
    assert items[-1] == "Request deletion"
    assert iid in page.get_attribute("#i-sheet", "href")
    page.screenshot(path=str(SHOTS / "integration-more.png"))
    page.click("#i-history")
    assert not page.is_visible("#i-more-items")                  # closes after a choice
    page.wait_for_selector("#i-versions:not(.hidden)", timeout=10000)
    page.click("#i-views button[data-v='spec']")
    assert not page.is_visible("#i-more")                        # config actions only on Configuration
    page.click("#i-views button[data-v='config']")
    _clean(page, "Integrations menu and More")


def test_data_maintenance_has_testing_quality_checks_and_operations(page, parley):
    """The Quality screen's ten views are split into three Data maintenance entries, each with its own views."""
    page.keyboard.press("Escape")
    page.click("#data-btn")
    page.wait_for_selector("#data-items:not(.hidden)", timeout=10000)
    menu = page.inner_text("#data-items")
    for words in ("Testing", "Quality checks", "Operations", "Replays", "Business glossary"):
        assert words in menu, f"'{words}' not in the menu"
    page.screenshot(path=str(SHOTS / "data-maintenance-menu.png"), clip={"x": 0, "y": 0, "width": 900, "height": 520})
    groups = {"testing": ["regression", "cases"], "checks": ["compliance", "drift", "health"],
              "operations": ["repairs", "large", "merge", "recon", "textrules"], "replays": ["replay"]}
    for g, views in groups.items():
        page.evaluate("navMenus(null)")
        page.click("#data-btn")
        page.click(f"#data-items [data-qgroup='{g}']")
        page.wait_for_function(f"document.querySelector('#data-items [data-qgroup=\"{g}\"]').classList.contains('active')",
                               timeout=10000)
        shown = page.evaluate("[...document.querySelectorAll('#q-views button')].filter(b=>getComputedStyle(b).display!=='none'"
                              " && !b.classList.contains('hidden')).map(b=>b.dataset.v)")
        assert set(shown) <= set(views) and shown, f"{g}: {shown}"
        assert page.is_visible("#q-views") == (len(views) > 1)
        assert page.evaluate("qview") in views
    page.evaluate("goQuality('drift')")                       # links into a view open the right entry
    page.wait_for_function("document.querySelector('#data-items [data-qgroup=\"checks\"]').classList.contains('active')",
                           timeout=10000)
    page.screenshot(path=str(SHOTS / "data-maintenance-operations.png"), full_page=False)
    _clean(page, "Data maintenance › Testing / Quality checks / Operations")


def test_git_integration_settings_export_and_sync_status(page, parley):
    """Git integration (roadmap 26): the Settings panel against the suite's own Git host, Test connection, Export to
    repository, Sync status and the pull requests Parley follows."""
    git = parley.extras.get("git")
    if not git:
        pytest.skip("needs the Git host started by the suite")
    page.keyboard.press("Escape")
    assert parley.maker.put("/api/v1/git/settings", json=git.settings()).status_code == 200
    try:
        page.evaluate("showTab('settings')")
        page.wait_for_function("typeof loadGitSettings==='function'", timeout=15000)
        page.evaluate("loadGitSettings()")
        page.wait_for_function("document.querySelector('#git-status').textContent.startsWith('on')", timeout=10000)
        page.locator("#git-panel").scroll_into_view_if_needed()
        page.click("#g-test")
        page.wait_for_selector("#g-out .banner", timeout=10000)
        assert "Connected to acme/parley-config" in page.inner_text("#g-out")
        page.once("dialog", lambda d: d.accept())
        page.click("#g-export")
        page.wait_for_function("document.querySelector('#g-out').innerText.includes('pull request #') || "
                               "document.querySelector('#g-out').innerText.includes('already matches')", timeout=20000)
        page.click("#g-sync")
        page.wait_for_selector("#g-out table", timeout=20000)
        assert "in step" in page.inner_text("#g-out") or "not in the repository" in page.inner_text("#g-out")
        page.locator("#git-panel").screenshot(path=str(SHOTS / "git-integration.png"))
        page.click("#g-prs")
        page.wait_for_function("document.querySelector('#g-out').innerText.includes('export') || "
                               "document.querySelector('#g-out').innerText.includes('No pull requests')", timeout=10000)
        page.locator("#git-panel").screenshot(path=str(SHOTS / "git-pull-requests.png"))
    finally:
        parley.maker.put("/api/v1/git/settings", json={"enabled": False})
        page.evaluate("loadGitSettings()")
    _clean(page, "Admin › Settings › Git integration")


def test_fix_characters_a_target_cant_carry_and_the_fix_rule(page, parley):
    """Item 57.2: a Chinese name to a SWIFT X target stops the message; Fix characters… shows the suggested pinyin;
    saving makes a fix rule, resends, and the rule is listed under Operations › Fix rules."""
    iid = parley.deploy(f"id: ui-charset-{secrets.token_hex(3)}\nname: Payments to SWIFT (characters)\n"
                        "outbound: {type: none}\nsource: {format: json}\ntarget: {format: csv, options: {charset: swift_x}}\n"
                        "mapping:\n  fields:\n    - {from: pay.name, to: 'rows[0].beneficiary'}\n")
    name = "张伟" + secrets.choice(["", "明", "华"])
    r = parley.ingest(iid, json.dumps({"pay": {"name": name}}, ensure_ascii=False).encode())
    assert r.status_code == 422, r.text
    mid = r.headers["x-message-id"]
    page.keyboard.press("Escape")
    page.evaluate("showTab('messages')")
    page.evaluate(f"openMessage('{mid}')")
    page.wait_for_selector("#d-charset", timeout=10000)
    page.click("#d-charset")
    page.wait_for_selector("#modal-root [data-fx='0']", timeout=10000)
    assert page.input_value("#modal-root [data-fx='0']").startswith("Zhang")
    page.locator("#modal-root .modal").screenshot(path=str(SHOTS / "fix-characters.png"))
    page.click("#fx-ok")
    page.wait_for_function("!document.querySelector('#modal-root .modal')", timeout=10000)
    r2 = parley.ingest(iid, json.dumps({"pay": {"name": name}}, ensure_ascii=False).encode())
    assert r2.status_code == 200 and "Zhang" in r2.text, r2.text
    page.evaluate("goQuality('textrules')")
    page.wait_for_selector("[data-tr]", timeout=10000)
    assert name in page.inner_text("#q-list")
    page.screenshot(path=str(SHOTS / "fix-rules.png"))
    _clean(page, "Fix characters and Operations › Fix rules")


@pytest.mark.parametrize("lang,word", [("fr", "Intégrations"), ("el", "Διασυνδέσεις"), ("th", "การเชื่อมต่อ"),
                                       ("ar", "التكاملات"), ("zh-Hans", "集成"), ("zh-Hant", "整合")])
def test_screens_in_each_language(page, parley, lang, word):
    """Item 57.7: a person chooses a language; menus, buttons and headings are shown in it, data is not translated,
    and Arabic turns the page right to left."""
    page.keyboard.press("Escape")
    assert parley.maker.put("/api/v1/auth/me/language", json={"language": lang}).status_code == 200
    try:
        page.reload()
        page.wait_for_function(f"document.documentElement.lang==='{lang}'", timeout=15000)
        page.wait_for_function(f"document.querySelector('nav').innerText.includes('{word}')", timeout=15000)
        assert page.evaluate("document.documentElement.dir") == ("rtl" if lang == "ar" else "ltr")
        page.evaluate("showTab('integrations')")
        page.wait_for_timeout(400)
        page.screenshot(path=str(SHOTS / f"language-{lang}.png"))
        page.click("#user-btn")
        page.click("#m-language")
        page.wait_for_selector("#modal-root [data-lang='en']", timeout=10000)
        assert page.inner_text("#modal-root [data-lang='ar']") == "العربية"      # language names never translated
        page.click("#modal-root [data-lang='en']")
        page.wait_for_function("document.documentElement.lang==='en'", timeout=15000)
    finally:
        parley.maker.put("/api/v1/auth/me/language", json={"language": "en"})
        page.reload()
        page.wait_for_function("document.documentElement.lang==='en' || !document.documentElement.lang", timeout=15000)
    _clean(page, f"Screens in {lang}")


def test_switching_from_one_language_to_another_in_the_chooser(page, parley):
    """Item 57.7, as a person does it: pick each language in turn from the chooser, without reloading. Each choice
    redraws the screen from its English, not from the language shown before; English comes back without a reload."""
    page.keyboard.press("Escape")
    words = [("fr", "Intégrations"), ("th", None), ("el", None), ("ar", None), ("zh-Hans", None), ("zh-Hant", None),
             ("fr", "Intégrations"), ("en", "Integrations")]
    cat = {c: parley.maker.get(f"/i18n/{c}.json").json() for c, _ in words if c != "en"}
    try:
        page.reload()
        page.wait_for_selector("nav")
        for code, word in words:
            word = word or cat[code]["Integrations"]
            for _ in range(5):               # the menu button toggles; the page may still be laying out (Arabic)
                if page.is_visible("#m-language"):
                    break
                page.click("#user-btn")
                page.wait_for_timeout(300)
            page.click("#m-language")
            page.click(f"#modal-root [data-lang='{code}']")
            page.wait_for_function(f"document.documentElement.lang==='{code}'", timeout=10000)
            page.wait_for_function(f"document.querySelector('nav').innerText.includes({word!r})", timeout=10000)
            assert page.evaluate("document.documentElement.dir") == ("rtl" if code == "ar" else "ltr"), code
            if code != "en":
                assert "Integrations" not in page.inner_text("nav"), (code, page.inner_text("nav"))
            page.screenshot(path=str(SHOTS / f"language-switch-{code}.png"))
    finally:
        parley.maker.put("/api/v1/auth/me/language", json={"language": "en"})
        page.reload()
    _clean(page, "Switching languages")


def test_incidents_screen_where_why_fix_and_fix_with_envoy(page, parley):
    """Item 58: a failed message is incident INC…; the Incidents screen lists it; the incident shows why and the
    likely fix; its link opens the message; Fix with Envoy (switched on) saves the suggested spelling and resends,
    and the incident resolves. The settings panel offers Parley only or Jira, ServiceNow and a webhook."""
    iid = parley.deploy(f"id: ui-inc-{secrets.token_hex(3)}\nname: Payments to SWIFT (incident)\n"
                        "outbound: {type: none}\nsource: {format: json}\ntarget: {format: csv, options: {charset: swift_x}}\n"
                        "mapping:\n  fields:\n    - {from: pay.name, to: 'rows[0].beneficiary'}\n")
    name = "王芳" + secrets.choice(["", "丽", "敏"])
    r = parley.ingest(iid, json.dumps({"pay": {"name": name}}, ensure_ascii=False).encode())
    assert r.status_code == 422, r.text
    mid = r.headers["x-message-id"]
    assert parley.maker.post("/api/v1/incidents/scan").status_code == 200
    items = parley.maker.get(f"/api/v1/incidents?integration={iid}").json()["items"]
    assert len(items) == 1 and items[0]["link"]["id"] == mid, items
    number = items[0]["number"]
    was = parley.maker.get("/api/v1/assist/settings").json().get("enabled")
    parley.maker.put("/api/v1/assist/settings", json={"enabled": True, "engine": "builtin"})
    try:
        page.keyboard.press("Escape")
        page.evaluate("showTab('incidents')")
        page.fill("#inc-q", iid)
        page.press("#inc-q", "Enter")
        page.wait_for_selector(f"#inc-table [data-inc='{number}']", timeout=10000)
        assert page.is_visible("#inc-count")
        page.screenshot(path=str(SHOTS / "incidents.png"))
        # the link opens where it happened
        page.click(f"#inc-table [data-goto='{number}']")
        page.wait_for_function(f"!document.querySelector('#tab-messages').classList.contains('hidden')", timeout=10000)
        page.wait_for_selector("#d-charset", timeout=10000)
        # the incident: why, likely fix, Fix with Envoy
        page.evaluate(f"location.hash='#incident/{number}'")
        page.wait_for_selector("#modal-root #inc-go", timeout=10000)
        text = page.inner_text("#modal-root .modal")
        assert number in text and "character set" in text and "Fix characters" in text
        page.select_option("#modal-root #inc-cat", "critical")          # a person changes the category
        page.wait_for_function("document.querySelector('#modal-root #inc-cat') && "
                               "document.querySelector('#modal-root #inc-cat').value==='critical'", timeout=10000)
        for _ in range(50):                                            # the screen saves it in the background
            if parley.maker.get(f"/api/v1/incidents/{number}").json()["category"] == "critical":
                break
            page.wait_for_timeout(200)
        assert parley.maker.get(f"/api/v1/incidents/{number}").json()["category"] == "critical"
        page.wait_for_function("document.querySelector('#inc-envoy') && "
                               "document.querySelector('#inc-envoy').innerText.includes('Wang Fang') && "
                               "document.querySelector('#modal-root #inc-fix')", timeout=15000)
        page.wait_for_timeout(500)                       # the incident has finished redrawing
        page.locator("#modal-root .modal").screenshot(path=str(SHOTS / "incident.png"))
        page.once("dialog", lambda d: d.accept())
        page.click("#modal-root #inc-fix")
        page.wait_for_function("document.querySelector('#modal-root .modal') && "
                               "document.querySelector('#modal-root .modal').innerText.includes('Resolved by')",
                               timeout=20000)
        assert parley.maker.get(f"/api/v1/incidents/{number}").json()["status"] == "resolved"
        page.keyboard.press("Escape")
        page.evaluate("closeModal()")
        # links of the other kinds open the right screen and submenu
        for screen, view, group in (("drift", "drift", "checks"), ("compliance", "compliance", "checks"),
                                    ("recon", "recon", "operations")):
            page.evaluate(f"goToIncidentLink({{screen:'{screen}', id: 0}})")
            page.wait_for_function(f"document.querySelector('#q-views button[data-v=\"{view}\"]').classList.contains('on')",
                                   timeout=10000)
            page.evaluate("closeModal()")
            assert page.evaluate(f"document.querySelector('nav button[data-qgroup=\"{group}\"]').classList.contains('active')"
                                 " || qgroup==='{group}'"), screen
        page.evaluate("showTab('settings')")
        page.wait_for_selector("#inc-settings [data-is-on='jira']", timeout=10000)
        assert page.is_visible("#inc-settings [data-is-on='servicenow']")
        # a Teams rule: fatal and critical payments incidents to the Payments ops channel
        page.click("#is-teams-add")
        page.fill("#tr-name", "Payments ops channel")
        page.fill("#tr-sec", "TEAMS_PAYMENTS_WEBHOOK")
        page.check("[data-tr-kind='message']")
        page.fill("#tr-int", "payments-*")
        page.click("#tr-ok")
        page.click("#is-save")
        page.wait_for_selector("#is-teams [data-tr-test='0']", timeout=10000)
        rules = parley.maker.get("/api/v1/incidents/settings").json()["teams"]["rules"]
        assert [(r["name"], r["categories"], r["kinds"], r["integrations"]) for r in rules] == [
            ("Payments ops channel", ["fatal", "critical"], ["message"], ["payments-*"])]
        page.wait_for_timeout(500)
        page.locator("#inc-settings").screenshot(path=str(SHOTS / "incident-settings.png"))
    finally:
        parley.maker.put("/api/v1/incidents/settings", json={"mode": "parley", "teams": {"rules": []}})
        parley.maker.put("/api/v1/assist/settings", json={"enabled": bool(was)})
    _clean(page, "Incidents, where it happened and Fix with Envoy")
