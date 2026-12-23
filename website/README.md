# Parley website (internal)

The one-page marketing site for Parley (roadmap item 14, "One-page website").

**This folder is internal and is never shipped to clients.** It is kept out of every client deliverable:

| Deliverable | How `website/` stays out |
|---|---|
| Offline bundle (`deployment/offline/build-bundle.sh`) | The bundle copies a fixed list of folders (`app`, `accelerators`, `samples`, `integrations`, `deployment`); `website/` is not on it |
| Docker image | `website/` is listed in `.dockerignore` |
| Client documents (`docs/client/`, `test-automation/reports/client/`) | Built from their own sources; nothing here is read |

If you add a new packaging route, exclude `website/` there too.

## Files

- `index.html`: the whole site, one file (styles and script inline; fonts from jsDelivr, falling back to system fonts offline).
- `update_data.py`: refreshes the use cases, formats and industry problems shown on the site from the generated reports.
- `assets/`: founder photos.

## What the page shows

Where Parley wins (audit, governance, migration, operations, each with an interactive example), a message run
through Parley step by step, a comparison with the usual way of doing integrations, the use-case library and industry
problems with search and filters, formats, security and deployment, and the founders.

**No roadmap items.** The page shows only what runs today. `update_data.py` leaves out use cases on the roadmap and never
copies "Still missing" or "What is coming" text.

## Preview locally

Open `website/index.html` in a browser, or from the repo root:

```powershell
python -m http.server 8080 --directory website
# then open http://localhost:8080
```

## Keep it honest

Every claim follows the **Claims check** in `docs/BRAND.md`. After each release, regenerate the reports, then:

```powershell
python website/update_data.py
```

It reads `test-automation/reports/COVERAGE.md`, `test-automation/reports/FORMATS.md` and `docs/client/INDUSTRY_PROBLEMS.md`
and rewrites the data block in `index.html`; every number on the page is computed from it. Text in the "Where Parley wins"
tabs and the comparison table is written by hand: check it against `docs/BRAND.md` when a feature changes.

Words we avoid: "universal", "fabric", "any-to-any", "AI-powered", "seamless", "revolutionary".

## Before going public

- [x] Contact address: ankit.singhai@parley.services
- [ ] Founders section: LinkedIn links for Ankit Singhai and Maryada Gohil
- [ ] Trademark and domain check for "Parley" in Singapore and India (roadmap item 14)
- [ ] Point "live demo" at a demo instance with fictional data only
