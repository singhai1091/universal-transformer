#!/bin/sh
# Install or upgrade Parley on a plain server (RHEL / Rocky / Alma 8-9, Ubuntu 22.04-24.04) with systemd.
#
#   sudo ./install.sh                       install from this checkout or unpacked bundle, packages from PyPI
#   sudo ./install.sh --wheels ../wheels    offline: Python packages from the bundle's wheels folder
#
# Options:
#   --source DIR       Parley source (folder with app/ and requirements.txt); default: two levels above this script
#   --wheels DIR       install Python packages only from DIR (air-gapped servers)
#   --python PATH      Python 3.11+ to use (default: the newest python3.1x found)
#   --no-db-upgrade    don't upgrade the database (the DBA runs the SQL in deployment/database/sql)
#   --no-start         install only; don't enable or start the services
#   --with-worker      also enable the Kafka / RabbitMQ worker
#   --skip-packages    don't install OS packages (tesseract) with dnf / apt
#
# Layout:  /opt/parley/releases/<version>   code and virtual environment of each installed release
#          /opt/parley/current              link to the running release (switch back with rollback.sh)
#          /etc/parley/parley.env           settings (created from the example on first install, never overwritten)
#          /var/lib/parley/{integrations,files}   data written by Parley
set -eu

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
SOURCE=$(cd "$SCRIPT_DIR/../.." && pwd)
WHEELS="" PYTHON="" DB_UPGRADE=1 START=1 WORKER=0 PACKAGES=1
PREFIX="${PARLEY_PREFIX:-/opt/parley}" ETC="${PARLEY_ETC:-/etc/parley}" DATA="${PARLEY_DATA:-/var/lib/parley}"

while [ $# -gt 0 ]; do
  case "$1" in
    --source) SOURCE=$(cd "$2" && pwd); shift ;;
    --wheels) WHEELS=$(cd "$2" && pwd); shift ;;
    --python) PYTHON="$2"; shift ;;
    --no-db-upgrade) DB_UPGRADE=0 ;;
    --no-start) START=0 ;;
    --with-worker) WORKER=1 ;;
    --skip-packages) PACKAGES=0 ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '\n==> %s\n' "$*"; }
die() { printf 'install: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run as root (sudo)"
[ -f "$SOURCE/app/main.py" ] && [ -f "$SOURCE/requirements.txt" ] || die "no Parley source in $SOURCE (use --source)"
VERSION=$(sed -n 's/^current: *"\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$SOURCE/app/release_notes.yaml" | head -1)
[ -n "$VERSION" ] || die "can't read the version from app/release_notes.yaml"
RELEASE="$PREFIX/releases/$VERSION"

# ---------------------------------------------------------------- Python 3.11+
if [ -z "$PYTHON" ]; then
  for p in python3.13 python3.12 python3.11 python3; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
      PYTHON=$(command -v "$p"); break
    fi
  done
fi
[ -n "$PYTHON" ] || die "Python 3.11 or later is needed (RHEL 9: dnf install python3.11; Ubuntu 22.04: python3.11 from your mirror)"
"$PYTHON" -c 'import venv' 2>/dev/null || die "$PYTHON has no venv module (Ubuntu: apt install python3.11-venv)"

say "Installing Parley $VERSION into $RELEASE (Python: $PYTHON)"

# ---------------------------------------------------------------- OS packages (OCR)
if [ "$PACKAGES" = 1 ]; then
  if command -v tesseract >/dev/null 2>&1; then :
  elif command -v dnf >/dev/null 2>&1; then dnf install -y tesseract tesseract-langpack-fra tesseract-langpack-tha tesseract-langpack-ell tesseract-langpack-ara tesseract-langpack-chi_sim tesseract-langpack-chi_tra || echo "install: tesseract not installed (scanned PDFs won't be read)"
  elif command -v apt-get >/dev/null 2>&1; then apt-get install -y tesseract-ocr tesseract-ocr-fra tesseract-ocr-tha tesseract-ocr-ell tesseract-ocr-ara tesseract-ocr-chi-sim tesseract-ocr-chi-tra || echo "install: tesseract not installed (scanned PDFs won't be read)"
  fi
fi

# ---------------------------------------------------------------- user and folders
if ! id parley >/dev/null 2>&1; then
  say "Creating system user parley"
  useradd --system --user-group --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin parley 2>/dev/null \
    || useradd -r -U -d "$DATA" -M -s /sbin/nologin parley
fi
install -d -m 0755 "$PREFIX" "$PREFIX/releases"
install -d -m 0750 -o root -g parley "$ETC"
install -d -m 0750 -o parley -g parley "$DATA" "$DATA/integrations" "$DATA/files"

# ---------------------------------------------------------------- code and virtual environment
[ -e "$RELEASE" ] && die "$RELEASE already exists: remove it first, or run uninstall.sh --release $VERSION"
TMP="$RELEASE.partial"
rm -rf "$TMP"
install -d -m 0755 "$TMP" "$TMP/bin" "$TMP/deployment" "$TMP/samples"
cp -R "$SOURCE/app" "$SOURCE/accelerators" "$TMP/"
cp -R "$SOURCE/deployment/database" "$SOURCE/deployment/vm" "$TMP/deployment/"
cp "$SOURCE/requirements.txt" "$TMP/"
cp -R "$SOURCE/samples/formats" "$TMP/samples/formats"
cp -R "$SOURCE/integrations" "$TMP/samples/integrations"
cp "$SOURCE/deployment/docker/entrypoint.sh" "$TMP/bin/parley-commands"
find "$TMP" -name __pycache__ -type d -prune -exec rm -rf {} +

say "Creating the Python environment"
"$PYTHON" -m venv "$TMP/venv"
if [ -n "$WHEELS" ]; then
  "$TMP/venv/bin/pip" install --no-index --find-links "$WHEELS" -r "$TMP/requirements.txt" -q
else
  "$TMP/venv/bin/pip" install --upgrade pip -q
  "$TMP/venv/bin/pip" install -r "$TMP/requirements.txt" -q
fi

cat > "$TMP/bin/parley" <<WRAP
#!/bin/sh
# Parley commands on this server: web, worker, db-upgrade, db-status, db-sql (see deployment/vm/README.md)
export PARLEY_HOME="$PREFIX/current"
export PATH="\$PARLEY_HOME/venv/bin:\$PATH"
# Outside systemd (which reads it itself), load the settings file
if [ -z "\${INVOCATION_ID:-}" ] && [ -r "$ETC/parley.env" ]; then set -a; . "$ETC/parley.env"; set +a; fi
export UT_INTEGRATIONS_DIR="\${UT_INTEGRATIONS_DIR:-$DATA/integrations}" UT_FILE_ROOTS="\${UT_FILE_ROOTS:-$DATA/files}"
exec sh "\$PARLEY_HOME/bin/parley-commands" "\$@"
WRAP
chmod 0755 "$TMP/bin/parley" "$TMP/bin/parley-commands"
chown -R root:root "$TMP"
mv "$TMP" "$RELEASE"

# ---------------------------------------------------------------- settings (first install only)
if [ ! -f "$ETC/parley.env" ]; then
  sed -e "s#^UT_INTEGRATIONS_DIR=.*#UT_INTEGRATIONS_DIR=$DATA/integrations#" \
      -e "s#^UT_FILE_ROOTS=.*#UT_FILE_ROOTS=$DATA/files#" \
      "$SOURCE/deployment/config/parley.env.example" > "$ETC/parley.env"
  chown root:parley "$ETC/parley.env"
  chmod 0640 "$ETC/parley.env"
  FIRST=1
else
  FIRST=0
fi

# ---------------------------------------------------------------- switch, upgrade the database, start
PREVIOUS=""
[ -L "$PREFIX/current" ] && PREVIOUS=$(readlink "$PREFIX/current")
ln -sfn "$RELEASE" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"
[ -n "$PREVIOUS" ] && echo "$PREVIOUS" > "$PREFIX/previous-release"

if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  cp "$RELEASE/deployment/vm/systemd/"parley-*.service /etc/systemd/system/
  systemctl daemon-reload
  SYSTEMD=1
else
  SYSTEMD=0
fi

if [ "$FIRST" = 1 ]; then
  say "Settings created: $ETC/parley.env"
  echo "    Fill in the database, keys and first admin password, then run this script's next steps:"
  echo "      sudo -u parley $PREFIX/current/bin/parley db-upgrade   (or have the DBA run the SQL)"
  echo "      sudo systemctl enable --now parley-web"
  exit 0
fi

if [ "$DB_UPGRADE" = 1 ]; then
  say "Upgrading the database"
  if [ "$SYSTEMD" = 1 ]; then systemctl start parley-db-upgrade.service
  else su -s /bin/sh parley -c "'$PREFIX/current/bin/parley' db-upgrade"; fi
fi

if [ "$START" = 1 ] && [ "$SYSTEMD" = 1 ]; then
  say "Starting the services"
  systemctl enable parley-web.service >/dev/null
  systemctl restart parley-web.service
  if [ "$WORKER" = 1 ]; then systemctl enable parley-worker.service >/dev/null; systemctl restart parley-worker.service; fi
  systemctl --no-pager --lines=0 status parley-web.service || true
elif [ "$START" = 1 ]; then
  echo "install: systemd not running here; start Parley with: sudo -u parley $PREFIX/current/bin/parley web"
fi

say "Parley $VERSION is installed${PREVIOUS:+ (previous: $(basename "$PREVIOUS"); undo with rollback.sh)}"
