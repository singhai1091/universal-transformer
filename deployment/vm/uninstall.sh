#!/bin/sh
# Remove Parley from this server.
#   sudo ./uninstall.sh                    stop and remove the services and all installed releases
#   sudo ./uninstall.sh --release 1.1.0    remove one installed release only (not the running one)
#   sudo ./uninstall.sh --purge            also delete settings (/etc/parley) and data (/var/lib/parley)
# The database is never touched.
set -eu
PREFIX="${PARLEY_PREFIX:-/opt/parley}" ETC="${PARLEY_ETC:-/etc/parley}" DATA="${PARLEY_DATA:-/var/lib/parley}"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
if [ "${1:-}" = "--release" ]; then
  R="$PREFIX/releases/${2:?version}"
  [ "$(readlink "$PREFIX/current" 2>/dev/null)" = "$R" ] && { echo "$R is the running release" >&2; exit 1; }
  rm -rf "$R"; echo "removed $R"; exit 0
fi
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  systemctl disable --now parley-web.service parley-worker.service 2>/dev/null || true
  rm -f /etc/systemd/system/parley-web.service /etc/systemd/system/parley-worker.service /etc/systemd/system/parley-db-upgrade.service
  systemctl daemon-reload
fi
rm -rf "$PREFIX"
echo "removed $PREFIX and the services"
if [ "${1:-}" = "--purge" ]; then
  rm -rf "$ETC" "$DATA"
  userdel parley 2>/dev/null || true
  echo "removed $ETC, $DATA and the parley user"
else
  echo "kept $ETC (settings) and $DATA (integrations, files); use --purge to delete them"
fi
