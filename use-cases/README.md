# Parley use-case library

130 business use cases across 8 industries. We use them to:

- **test every new feature**: all runnable use cases are part of the test suite;
- **show clients** what Parley does today, what needs a workaround and what is on the roadmap
  (`report/Parley use-case library.pdf` / `.docx`, and [COVERAGE.md](COVERAGE.md)).

All data is **fictional**. Third-party target formats (Shopify, Amazon, DHL, FHIR, ServiceNow…) are
illustrative and simplified; in a real project Parley is configured and validated against the partner's
actual specification, held in the customer's own format directory.

## Folders

```
use-cases/
  retail/  banking/  healthcare/  logistics/  manufacturing/  government/  saas/  ai/
    RET-15-marketplace-order-to-erp-sales-order/
      usecase.yaml       what it is, status, gaps, features shown, how it's tested
      input.json         fictional sample input
      integration.yaml   a real Parley configuration (Integrations → + New → Import)
      expected.xml       the exact output Parley must produce
      target-example.*   (roadmap cases) what the output will look like once supported
  COVERAGE.md            generated coverage table
  report/                generated client document (PDF and Word)
```

## Status

| Status | Meaning |
|---|---|
| ✅ `ready` | Runs end to end today; checked automatically on every test run |
| 🟡 `partial` | The transformation runs today and is checked; something around it is on the roadmap (a connector, a calculation, a file type) and is named in `gaps` |
| ⬜ `roadmap` | Sample data and target prepared; needs a capability that isn't built yet (named in `gaps`) |

## Commands

```bash
python -m tools.usecases run                # all runnable use cases
python -m tools.usecases run banking        # one industry (retail, banking, healthcare, logistics,
python -m tools.usecases run RET-15         #   manufacturing, government, saas, ai) or one use case
python -m tools.usecases update RET-15      # refresh expected output after an intended change (review the diff!)
python -m tools.usecases report             # regenerate COVERAGE.md and the client PDF / Word report
pytest tests/test_usecases.py               # the same checks inside the test suite
```

## Adding a use case

1. Create `use-cases/<industry>/<ID>-<short-name>/` with `usecase.yaml` (copy one from the same industry)
   and a fictional `input.*`.
2. If it runs today, add `integration.yaml` (id `uc-<id>`), run `python -m tools.usecases update <ID>`,
   check `expected.*` by hand, and set `test.kind: transform`.
3. If it doesn't, set `status: roadmap`, list the missing capability under `gaps` with its roadmap item,
   and add a `target-example.*`.
4. Run `python -m tools.usecases report` and commit everything.

## When a roadmap item ships

Move the use cases it unlocks from `roadmap` / `partial` to `ready`, add their configs and expected
outputs, and regenerate the report. The "What the roadmap unlocks" table in the report shows which use
cases each capability opens up.
