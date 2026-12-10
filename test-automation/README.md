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
  use-cases/           130 business use cases across 8 industries (fictional data)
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
  framework/           the runner and shared helpers
  suites/
    engine/            ✅ in-process transformation checks (fast; run with every pytest run)
    api/               ⬜ next: the same use cases against a running Parley over its API
    ui/                ⬜ browser checks of the key screens
    performance/       ⬜ throughput benchmark (roadmap item 11)
  reports/
    COVERAGE.md        generated coverage table
    FORMATS.md         generated format catalogue
    client/            generated client documents (PDF and Word): use-case library, format catalogue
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
pytest                                            # developer tests + the engine suite (see pytest.ini)
```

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
