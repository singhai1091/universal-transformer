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

- `index.html`: the whole site, one self-contained file (styles and script inline; fonts from jsDelivr, falling back to system fonts offline).

## Preview locally

Open `website/index.html` in a browser, or from the repo root:

```powershell
python -m http.server 8080 --directory website
# then open http://localhost:8080
```

## Keep it honest

Every claim follows the **Claims check** in `docs/BRAND.md`. When a roadmap item ships, update `docs/BRAND.md` first, then the
"Live / Next" lists here. Numbers to refresh after each release:

- Use cases and industries: `test-automation/reports/COVERAGE.md` (the `INDUSTRIES` table at the bottom of `index.html`, and the stats strip)
- Formats: `test-automation/reports/FORMATS.md` (or the client format catalogue)
- Industry problems: `docs/client/INDUSTRY_PROBLEMS.md`

Words we avoid: "universal", "fabric", "any-to-any", "AI-powered", "seamless", "revolutionary".

## Before going public

- [ ] Contact address: set `CONTACT_EMAIL` in the script at the bottom of `index.html` (the "Request a pilot" button appears)
- [ ] Founders section: background and LinkedIn link for Ankit Singhai and Maryada Gohil (photos are in `website/assets/`)
- [ ] Trademark and domain check for "Parley" in Singapore and India (roadmap item 14)
- [ ] Point "live demo" at a demo instance with fictional data only
