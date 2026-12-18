# Air-gapped installs (no internet)

Everything a bank needs to install Parley without internet access, in one checked archive.

| File | What it does |
|---|---|
| `build-bundle.sh` | Builds the bundle for the current release, on a machine with internet access (or your mirrors). |
| `verify-bundle.sh` | Checks an unpacked bundle before anything is installed. A copy is inside every bundle. |
| `licences.py` | Lists the licence of every Python package in the bundle (`LICENSES.txt`). |
| `sbom.py` | Writes the software bill of materials of the bundle's Python packages (`SBOM.cdx.json`, CycloneDX 1.5). |

## Building the bundle (connected side)

```
./build-bundle.sh                        # image (needs Docker), Helm chart (needs Helm), wheels, source
./build-bundle.sh --sign <gpg-key-id>    # also sign the checksums
./build-bundle.sh --no-image             # for plain-server installs only
```

Result: `dist/parley-<version>-offline.tar.gz`, about 130 MB without the image.

| In the bundle | What it is |
|---|---|
| `source/` | Parley's code and `deployment/`: install scripts, Helm chart, database SQL, guides |
| `wheels/` | Every Python package, for Linux x86_64, for Python 3.11, 3.12 and 3.13 |
| `image/parley-<version>.tar` | The container image (`docker save`) |
| `helm/parley-<version>.tgz` | The packaged Helm chart |
| `LICENSES.txt` | Every third-party package with its licence |
| `SBOM.cdx.json` | Software bill of materials (CycloneDX 1.5): every package, version, licence and wheel SHA-256, for your vulnerability scanner |
| `MANIFEST.txt` | Version, commit, build date, image id |
| `SHA256SUMS` (+ `.asc`) | A checksum of every file, optionally GPG-signed |

The bundle is built from the last Git commit, so uncommitted changes are left out, with a warning.

## On the air-gapped side

1. Copy the `.tar.gz` across with your approved transfer process, unpack it and check it:
   ```
   tar -xzf parley-1.1.0-offline.tar.gz && cd parley-1.1.0-offline
   ./verify-bundle.sh                     # or: ./verify-bundle.sh --key vendor-public-key.asc
   ```
   It stops if any file is changed, missing or added.

2. Install by your route:
   - **Kubernetes or OpenShift:** put the image in your registry, then install the chart.
     ```
     docker load -i image/parley-1.1.0.tar          # or: podman load …, or skopeo copy docker-archive:… docker://…
     docker tag parley:1.1.0 registry.bank.local/parley/parley:1.1.0 && docker push registry.bank.local/parley/parley:1.1.0
     helm install parley helm/parley-1.1.0.tgz -n parley -f my-values.yaml
     ```
     See `source/deployment/kubernetes/README.md`.
   - **Plain server:**
     ```
     sudo ./source/deployment/vm/install.sh --wheels ./wheels
     ```
     See `source/deployment/vm/README.md`.
   - **Docker Compose:** `docker load -i image/parley-1.1.0.tar`, then follow `source/deployment/docker/README.md`.

3. Database: the SQL for the DBA is in `source/deployment/database/sql/`.

## What Parley contacts on its own: nothing

Parley makes no outbound call unless something you configure asks for it. Every call goes to an address in
an integration's configuration or in a setting:
- partner APIs and live lookups
- databases, queues and mailboxes
- SMTP
- the secret manager
- the bank's own model server for Envoy, if switched on

There are no update checks, telemetry, licence servers or downloads at run time. OCR (Tesseract) is in the image.
`tests/test_items_offline.py` fails if a hard-coded external address ever appears in the code.

## Licences to review

`LICENSES.txt` lists them all. Most are MIT, BSD or Apache-2.0. Points for your legal team:
- `psycopg` (the PostgreSQL driver) is **LGPL-3.0**. Parley uses it unmodified, as a separate library.
- `pypdfium2` includes PDFium's own licences (BSD and Apache-2.0).
- `qrcode` is BSD; its metadata also carries a "Proprietary" classifier.

## Tested

- Built here without the image: 251 files, 79 wheels.
- Verified, and caught a changed file and an added file.
- A plain-server install from the bundle alone, with pip forbidden from contacting any index; every package imported.
- GitHub Actions builds the full bundle with the image and chart on every change, verifies it, and runs the
  loaded image with no network at all (`--network none`).
