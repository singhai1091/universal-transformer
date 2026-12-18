#!/bin/sh
# Build the air-gapped bundle for one Parley release, on a machine WITH internet access (or your mirrors).
#
#   ./build-bundle.sh                         everything Docker and Helm can provide on this machine
#   ./build-bundle.sh --no-image              without the container image (plain-server installs only)
#   ./build-bundle.sh --sign KEY-ID           also sign SHA256SUMS with GPG
#   ./build-bundle.sh --python "3.11 3.12"    Python versions to download packages for (default 3.11 3.12 3.13)
#
# Output: dist/parley-<version>-offline.tar.gz, holding parley-<version>-offline/:
#   source/            Parley's code and deployment/ (install scripts, Helm chart, database SQL, guides)
#   wheels/            every Python package, for Linux x86_64, for each Python version
#   image/             parley-<version>.tar (docker save), unless --no-image or Docker is missing
#   helm/              parley-<version>.tgz (helm package), if Helm is installed
#   LICENSES.txt       each Python package with its licence
#   MANIFEST.txt       version, commit, what's inside, image id
#   SHA256SUMS         checksum of every file (SHA256SUMS.asc with --sign)
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
IMAGE=1 SIGN="" PYTHONS="3.11 3.12 3.13" PLATFORM="manylinux2014_x86_64"
while [ $# -gt 0 ]; do
  case "$1" in
    --no-image) IMAGE=0 ;;
    --sign) SIGN="$2"; shift ;;
    --python) PYTHONS="$2"; shift ;;
    --platform) PLATFORM="$2"; shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

VERSION=$(sed -n 's/^current: *"\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$ROOT/app/release_notes.yaml" | head -1)
COMMIT=$(git -C "$ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo unknown)
NAME="parley-$VERSION-offline"
OUT="$HERE/dist/$NAME"
say() { printf '\n==> %s\n' "$*"; }

rm -rf "$OUT" "$HERE/dist/$NAME.tar.gz"
mkdir -p "$OUT/source" "$OUT/wheels"

say "Source (commit $COMMIT)"
if git -C "$ROOT" rev-parse >/dev/null 2>&1; then
  if [ -n "$(git -C "$ROOT" status --porcelain -- app deployment accelerators samples integrations requirements.txt)" ]; then
    echo "build-bundle: uncommitted changes; the bundle is built from the last commit ($COMMIT)" >&2
  fi
  git -C "$ROOT" archive --format=tar HEAD app accelerators samples integrations deployment requirements.txt README.md \
    | tar -x -C "$OUT/source"
else
  cp -R "$ROOT/app" "$ROOT/accelerators" "$ROOT/samples" "$ROOT/integrations" "$ROOT/deployment" \
        "$ROOT/requirements.txt" "$OUT/source/"
fi
rm -rf "$OUT/source/deployment/offline/dist"

say "Python packages for Python $PYTHONS ($PLATFORM)"
for v in $PYTHONS; do
  python3 -m pip download -q --dest "$OUT/wheels" --only-binary=:all: --platform "$PLATFORM" \
    --platform manylinux_2_17_x86_64 --platform manylinux_2_28_x86_64 --python-version "$v" \
    -r "$OUT/source/requirements.txt" pip
done
echo "$(ls "$OUT/wheels" | wc -l) wheels"

if [ "$IMAGE" = 1 ]; then
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    say "Container image"
    mkdir -p "$OUT/image"
    docker build -q -f "$ROOT/deployment/docker/Dockerfile" -t "parley:$VERSION" \
      --build-arg PARLEY_VERSION="$VERSION" --build-arg PARLEY_COMMIT="$COMMIT" "$ROOT" >/dev/null
    docker save "parley:$VERSION" -o "$OUT/image/parley-$VERSION.tar"
    IMAGE_ID=$(docker image inspect -f '{{.Id}}' "parley:$VERSION")
  else
    echo "build-bundle: Docker isn't available; building without the image (use --no-image to silence this)" >&2
    IMAGE_ID="not included"
  fi
else
  IMAGE_ID="not included"
fi

if command -v helm >/dev/null 2>&1; then
  say "Helm chart"
  mkdir -p "$OUT/helm"
  helm package -d "$OUT/helm" "$OUT/source/deployment/kubernetes/helm/parley" >/dev/null
fi

say "Licences, manifest and checksums"
python3 "$HERE/licences.py" "$OUT/wheels" > "$OUT/LICENSES.txt"
python3 "$HERE/sbom.py" "$OUT/wheels" "$VERSION" "$COMMIT" > "$OUT/SBOM.cdx.json"   # software bill of materials
{
  echo "Parley $VERSION offline bundle"
  echo "Commit:        $COMMIT"
  echo "Built:         $(date -u +%Y-%m-%dT%H:%M:%SZ) on $(uname -sm)"
  echo "Python:        $PYTHONS ($PLATFORM)"
  echo "Image:         $IMAGE_ID"
  if [ -d "$OUT/helm" ]; then echo "Helm chart:    helm/$(ls "$OUT/helm")"
  else echo "Helm chart:    not packaged (use the chart folder source/deployment/kubernetes/helm/parley)"; fi
  echo
  echo "Start with source/deployment/offline/README.md, section 'On the air-gapped side'."
  echo "Check everything first:  ./verify-bundle.sh   (a copy is next to this file)"
} > "$OUT/MANIFEST.txt"
cp "$HERE/verify-bundle.sh" "$OUT/verify-bundle.sh"
(cd "$OUT" && find . -type f ! -name SHA256SUMS ! -name SHA256SUMS.asc | sed 's#^\./##' | LC_ALL=C sort \
  | xargs -d '\n' sha256sum > SHA256SUMS)
if [ -n "$SIGN" ]; then
  gpg --batch --yes --local-user "$SIGN" --armor --detach-sign -o "$OUT/SHA256SUMS.asc" "$OUT/SHA256SUMS"
fi

tar -C "$HERE/dist" -czf "$HERE/dist/$NAME.tar.gz" "$NAME"
say "Built dist/$NAME.tar.gz ($(du -h "$HERE/dist/$NAME.tar.gz" | cut -f1))"
echo "Copy it to the air-gapped network, unpack it and run ./verify-bundle.sh inside."
