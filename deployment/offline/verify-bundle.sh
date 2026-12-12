#!/bin/sh
# Check an unpacked Parley offline bundle before installing anything from it. Run inside the bundle folder:
#   ./verify-bundle.sh                       checksums of every file
#   ./verify-bundle.sh --key vendor.asc      also the GPG signature, with the public key you were given
set -eu
cd "$(dirname "$0")"
KEY=""
[ "${1:-}" = "--key" ] && KEY="$2"
fail() { echo "verify: $*" >&2; exit 1; }

[ -f SHA256SUMS ] || fail "SHA256SUMS is missing: this is not a complete bundle"
if [ -f SHA256SUMS.asc ]; then
  if [ -n "$KEY" ]; then
    GNUPGHOME=$(mktemp -d); export GNUPGHOME
    gpg --batch --quiet --import "$KEY"
    gpg --batch --verify SHA256SUMS.asc SHA256SUMS 2>/dev/null || fail "the signature does NOT match: don't install"
    rm -rf "$GNUPGHOME"
    echo "signature: good"
  else
    echo "signature: present but not checked (pass --key with the public key you were given)"
  fi
fi
sha256sum --quiet -c SHA256SUMS || fail "a file is missing or changed: don't install"
# nothing added that the checksums don't cover
UNLISTED=$(find . -type f ! -name SHA256SUMS ! -name SHA256SUMS.asc | sed 's#^\./##' | while read -r f; do
  grep -qxF "$(sha256sum "$f")" SHA256SUMS || echo "$f"
done)
[ -z "$UNLISTED" ] || fail "files not listed in SHA256SUMS: $UNLISTED"
echo "checksums: all $(wc -l < SHA256SUMS) files match"
head -6 MANIFEST.txt
