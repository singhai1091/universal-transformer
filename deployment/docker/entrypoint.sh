#!/bin/sh
# Parley container commands. Usage: parley <command> [arguments]
#   web          the API and screens (default); WEB_CONCURRENCY processes on PORT
#   worker       Kafka / RabbitMQ consumers (python -m app.worker)
#   db-upgrade   upgrade the database to this release, then exit
#   db-status    show the database's version, then exit (exit code 1 if it needs an upgrade)
#   db-sql       write upgrade SQL for a DBA, e.g.  db-sql --dialect oracle --from 0001
#   <anything>   run that command instead (for support, e.g. "python -m app.dbmigrate history")
set -eu

# Where Parley is installed: /app in the container image, /opt/parley/current on a plain server (deployment/vm)
PARLEY_HOME="${PARLEY_HOME:-/app}"
cd "$PARLEY_HOME"

cmd="${1:-web}"
[ "$#" -gt 0 ] && shift

seed_samples() {
  # Example integrations, only when asked for and only into an empty folder (never overwrites)
  if [ "${PARLEY_SEED_SAMPLES:-false}" = "true" ] && [ -z "$(ls -A "${UT_INTEGRATIONS_DIR}" 2>/dev/null)" ]; then
    cp -R "$PARLEY_HOME/samples/integrations/." "${UT_INTEGRATIONS_DIR}/"
    echo "parley: example integrations copied into ${UT_INTEGRATIONS_DIR}"
  fi
}

case "$cmd" in
  web)
    seed_samples
    if [ "${UT_METRICS:-off}" = "on" ]; then
      # Prometheus counters are added up across the web processes through files here; start empty
      export UT_METRICS_DIR="${UT_METRICS_DIR:-/tmp/parley-metrics}"
      rm -rf "$UT_METRICS_DIR" && mkdir -p "$UT_METRICS_DIR"
    fi
    exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers "${WEB_CONCURRENCY:-4}" \
      --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" "$@"
    ;;
  worker)      exec python -m app.worker "$@" ;;
  db-upgrade)  exec python -m app.dbmigrate upgrade ;;
  db-status)   exec python -m app.dbmigrate status ;;
  db-sql)      exec python -m app.dbmigrate sql "$@" ;;
  *)           exec "$cmd" "$@" ;;
esac
