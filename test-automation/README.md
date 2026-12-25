# Parley test automation

The test-automation project for Parley: the use-case library and the framework that runs it.
It lives in the same repository as Parley so that a product change and the test change it needs
land in the same commit. Developer unit tests stay next to the code in `/tests`.

Nothing in this folder ships with Parley (the Docker image copies only `app`, `integrations`,
`accelerators` and `samples/formats`).

## Layout

```
test-automation/
  README.md            this file
  run.py               entry point (run, update, report, test)
  environments.yaml    where the api / ui / performance suites point (local, Render, client test)
  use-cases/           132 business use cases across 8 industries (fictional data)
    retail/ banking/ healthcare/ logistics/ manufacturing/ government/ saas/ ai/
      RET-15-marketplace-order-to-erp-sales-order/
        usecase.yaml       what it is, status, gaps, features shown, how it's tested
        input.json         fictional sample input
        integration.yaml   a real Parley configuration (Integrations → + New → Import)
        expected.xml       the exact output Parley must produce
        target-example.*   (roadmap cases) what the output will look like once supported
  formats/             format catalogue: one folder per file format Parley reads or writes
    x12/  edifact/  hl7/  cobol/  csv/  xml/ …
      format.yaml          what the format is, read / write, options, notes (client wording)
      examples/01-…/       a worked example: usecase.yaml, input.*, integration.yaml, expected.*
  features/
    catalogue.yaml     every Parley feature (66, in client wording) and the tests that prove it
  framework/           the runner and shared helpers (live.py: a running Parley; partners.py: test SFTP / HTTPS / Git partners and a
                       stand-in Teams channel;
                       seed.py: demo data; features.py: the feature test report)
  suites/
    engine/            ✅ in-process transformation checks (fast; run with every pytest run)
    api/               ✅ the use cases and the features, against a running Parley over its public API
    ui/                ✅ browser checks (Playwright): every screen and Quality view opens without errors
    performance/       🟡 large-file benchmark (item 20); messages-per-second benchmark still to come (item 11)
  reports/
    COVERAGE.md        generated coverage table
    FORMATS.md         generated format catalogue
    FEATURES.md        generated feature report (internal: failed tests, tests no feature claims yet)
    DEMO_DATA.md       what the last demo-data load put in
    client/            generated client documents (PDF and Word): use-case library, format catalogue,
                       "Parley feature test report" (PDF, Word and HTML with the screens tested)
```

## Commands (from the repository root)

```bash
python test-automation/run.py run                 # all runnable use cases
python test-automation/run.py run banking         # one industry: retail, banking, healthcare, logistics,
python test-automation/run.py run RET-15          #   manufacturing, government, saas, ai; or one use case
python test-automation/run.py update RET-15       # refresh an expected output after an intended change (review the diff!)
python test-automation/run.py report              # regenerate reports/COVERAGE.md and reports/client/*.pdf|docx
python test-automation/run.py formats run         # the format catalogue (or: formats run x12, formats run FMT-HL7-01)
python test-automation/run.py formats update      # refresh expected outputs of format examples (review the diff!)
python test-automation/run.py formats report      # reports/FORMATS.md and reports/client/Parley format catalogue.pdf|docx
python test-automation/run.py test                # every automated suite with pytest
python test-automation/run.py test test-automation/suites/api      # one suite (api, ui, performance, engine)
python test-automation/run.py features            # EVERY suite, then the feature test report for the client
python test-automation/run.py features --skip-ui  #   (also --skip-performance; --report-only rebuilds from the last run)
python test-automation/run.py seed --self         # demo data: start a Parley, fill it, keep it running for a demo
python test-automation/run.py seed --env test --yes   # demo data in a test environment (environments.yaml)
pytest                                            # developer tests + the engine suite (see pytest.ini)
python test-automation/suites/performance/large_files.py --size 5GB   # large-file benchmark on this machine
```

## Demo data

`run.py seed` fills a Parley with fictional data through the public API, the way a project team would: every
change is proposed by one person and approved by a second. It loads every reference table of the use-case library,
deploys each ready transformation use case as `demo-<id>` and sends its sample (twice by default, `--copies N`)
plus one broken message, so the Messages, Repair and failure-cluster screens have content. It also leaves a merge
window open and one closed, replies accepted, rejected and still awaited, a flow whose steps arrived out of order, an
undone order, glossary terms, specifications, a change waiting for approval with its regression run, a matching job
and a switched-off alert rule. Names start with `demo-` (`--prefix`), nothing is sent outside, and a second run adds
messages without duplicating integrations. A non-local environment needs `--yes`. The result is in
`reports/DEMO_DATA.md`.

## Feature test report

`run.py features` runs the developer tests and every suite (engine, api, ui, performance) with JUnit results,
matches each test to the features in `features/catalogue.yaml`, and writes:

- `reports/FEATURES.md`: every feature with its passed and failed tests, the failed tests by name, and any test no
  feature claims yet (add it to the catalogue);
- `reports/client/Parley feature test report.pdf` / `.docx` / `.html`: for the client: date, Parley version, where it
  ran, totals by area, each feature in client wording with its result, the use-case library totals, the demo data
  loaded, and (HTML) the screens the browser suite captured.

A feature passes when all its tests pass; it fails when any fails; "not run" means none of its tests ran (a skipped
suite). The command exits non-zero when a feature fails. Point it at a client test environment with
`PARLEY_ENV=<name>` (environments.yaml), the same as the api and ui suites.

## Where the api and ui suites run

By default they start their own Parley for the run: a fresh database in a temporary folder, a data key,
metrics on, queue and large-file workers on, and fictional partner systems on this machine (an SFTP server, an
HTTPS server that requires a client certificate, a Git host, and a stand-in Microsoft Teams channel that records
the cards Parley posts). `PARLEY_SELF_DB` points it at an empty database instead of
SQLite, e.g. PostgreSQL. Every change goes through maker-checker: the suite's administrator proposes, a second user
it creates approves.

To test an existing environment, name it from `environments.yaml` and set its users' credentials in the
environment variables it names (never in the repository):

```bash
PARLEY_ENV=render PARLEY_RENDER_USER=… PARLEY_RENDER_PASSWORD=… \
PARLEY_RENDER_CHECKER_USER=… PARLEY_RENDER_CHECKER_PASSWORD=… python test-automation/run.py test test-automation/suites/api test-automation/suites/ui
```

There, integrations get a `ta-` id and are removed again through maker-checker at the end. Checks that would change
shared data or need partner systems on this machine (reference tables, document reviews, SFTP, client
certificates, metrics token, key rotation) are skipped with that reason. Runs can be repeated.

| Suite | What it checks |
|---|---|
| api · use cases | Each runnable use case: propose `integration.yaml`, approve it, send `input.*` to `/api/v1/ingest/<id>`, compare the reply with `expected.*`, check the stored message and its timeline. Reference tables in a use case's `reference/` folder are uploaded and approved first; OCR documents are approved in review |
| api · features | Queue (202, order per account, depth); very large files (upload with checksum, chunks, bad records, control totals, error report without values, download, duplicate refused); output character sets; protected fields and key rotation with re-encryption; SFTP pick-up and delivery with checksum; large files over SFTP; delivery with a client certificate and a private CA; Prometheus metrics; background-jobs lease |
| ui | Sign in; every menu entry and every Quality view opens with no script error or server error; Operations › Large files shows a processed file. Screenshots go to `reports/ui/` |
| performance | The large-file benchmark (a small run on every test run; `--size 5GB` and up on the instance being quoted, results in `reports/performance/large-files.md`) |

GitHub Actions (`.github/workflows/tests.yml`) runs the developer tests on SQLite and PostgreSQL, the use-case
library, the format catalogue and the api, ui and performance suites on every push and pull request.

## Use-case status

| Status | Meaning |
|---|---|
| ✅ `ready` | Runs end to end today; checked automatically on every test run |
| 🟡 `partial` | The transformation runs today and is checked; something around it is on the roadmap (a connector, a calculation, a file type), named in `gaps` |
| ⬜ `roadmap` | Sample data and target prepared; needs a capability that isn't built yet, named in `gaps` |

All data is **fictional**. Third-party target formats (Shopify, Amazon, DHL, FHIR, ServiceNow…) are
illustrative and simplified; in a real project Parley is configured and validated against the partner's
actual specification, held in the customer's own format directory.

## Adding a use case

1. Create `use-cases/<industry>/<ID>-<short-name>/` with `usecase.yaml` (copy one from the same industry)
   and a fictional `input.*`.
2. If it runs today, add `integration.yaml` (id `uc-<id>`), run `python test-automation/run.py update <ID>`,
   check `expected.*` by hand, and set `test.kind: transform`.
3. If it doesn't, set `status: roadmap`, list the missing capability under `gaps` with its roadmap item,
   and add a `target-example.*`.
4. Run `python test-automation/run.py report` and commit everything.

## When a roadmap item ships

Move the use cases it unlocks from `roadmap` / `partial` to `ready`, add their configs and expected
outputs, and regenerate the report. The "What the roadmap unlocks" table shows which use cases each
roadmap item opens up.

## Adding a format (or a new example)

Every format Parley supports must have a folder under `formats/` with at least one read example and,
if Parley writes it, one write example; the engine suite fails otherwise. Add the folder with
`format.yaml` and `examples/NN-name/` (usecase.yaml, input, integration.yaml), run
`python test-automation/run.py formats update <ID>`, check the expected output by hand, then
`formats report` and commit.
