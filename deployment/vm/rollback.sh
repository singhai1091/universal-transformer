#!/bin/sh
# Switch back to the previously installed Parley release and restart it.
# The database is NOT changed back: if the newer release upgraded it, restore the database backup taken before
# the upgrade first (Parley refuses to run on a database newer than itself).
set -eu
PREFIX="${PARLEY_PREFIX:-/opt/parley}"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
[ -f "$PREFIX/previous-release" ] || { echo "no previous release recorded in $PREFIX/previous-release" >&2; exit 1; }
PREV=$(cat "$PREFIX/previous-release")
[ -d "$PREV" ] || { echo "$PREV no longer exists" >&2; exit 1; }
CUR=$(readlink "$PREFIX/current")
ln -sfn "$PREV" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"
echo "$CUR" > "$PREFIX/previous-release"
echo "switched from $(basename "$CUR") to $(basename "$PREV")"
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  systemctl restart parley-web.service
  systemctl is-enabled parley-worker.service >/dev/null 2>&1 && systemctl restart parley-worker.service || true
fi
