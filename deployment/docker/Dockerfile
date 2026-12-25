# Parley container image. Build from the repository root:
#   docker build -f deployment/docker/Dockerfile -t parley:1.1.0 --build-arg PARLEY_VERSION=1.1.0 .
#
# Runs as a non-root user (uid 10001, group 0, so OpenShift's random user ids work too) and can run with a
# read-only root filesystem: everything it writes goes to /data (integrations, file exchange) and /tmp.
# Commands: web (default), worker, db-upgrade, db-status, db-sql. See deployment/docker/README.md.

ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}

ARG PARLEY_VERSION=dev
ARG PARLEY_COMMIT=
LABEL org.opencontainers.image.title="Parley" \
      org.opencontainers.image.description="Enterprise Data Interoperability Platform" \
      org.opencontainers.image.version="${PARLEY_VERSION}" \
      org.opencontainers.image.revision="${PARLEY_COMMIT}" \
      org.opencontainers.image.source="https://github.com/singhai1091/universal-transformer"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp \
    PORT=8000 \
    WEB_CONCURRENCY=4 \
    UT_INTEGRATIONS_DIR=/data/integrations \
    UT_FILE_ROOTS=/data/files \
    PARLEY_COMMIT=${PARLEY_COMMIT}

WORKDIR /app

# Security updates for the base image's own packages (the base is rebuilt less often than Debian publishes fixes;
# the security workflow fails on fixable high or critical findings). Tesseract reads scanned PDF pages and images
# (OCR) in English, French, Thai, Greek, Arabic and Chinese, Simplified and Traditional (roadmap item 57.6).
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra tesseract-ocr-tha tesseract-ocr-ell \
      tesseract-ocr-ara tesseract-ocr-chi-sim tesseract-ocr-chi-tra \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY deployment/database ./deployment/database
COPY accelerators ./accelerators
COPY samples/formats ./samples/formats
# Example integrations, copied into /data/integrations at start only when PARLEY_SEED_SAMPLES=true
COPY integrations ./samples/integrations
COPY deployment/docker/entrypoint.sh /usr/local/bin/parley

RUN useradd --uid 10001 --gid 0 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin parley \
 && mkdir -p /data/integrations /data/files \
 && chown -R 10001:0 /data \
 && chmod -R g=u /data \
 && chmod 0755 /usr/local/bin/parley

USER 10001
EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8000'), timeout=4)"]

ENTRYPOINT ["parley"]
CMD ["web"]
