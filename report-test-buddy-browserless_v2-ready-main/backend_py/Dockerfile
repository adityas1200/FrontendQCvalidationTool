# RTB Python backend (FastAPI API + worker share this image).
#   API:    default CMD (uvicorn on 0.0.0.0:8100)
#   Worker: docker run … rtb-backend-py:local python -m rtb_backend worker
#   Migrations (later): docker run … rtb-backend-py:local alembic upgrade head
# No .env / secrets are copied (see .dockerignore); configure via task env / Secrets Manager.
#
# Build (behind a corporate proxy):
#   docker build -t rtb-backend-py:local \
#     --build-arg HTTP_PROXY=http://proxy:8080 --build-arg HTTPS_PROXY=http://proxy:8080 \
#     [--build-arg CORP_CA_FILE=bayer-proxy-root-ca.crt]   # file in docker/certs/
#     backend_py

FROM public.ecr.aws/docker/library/python:3.12-slim

# Corporate proxies — build-time only (ARG, never ENV, so not kept in the image config).
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY=127.0.0.1,localhost
ARG http_proxy
ARG https_proxy
ARG no_proxy=127.0.0.1,localhost
# Optional corporate root CA (PEM) in docker/certs/, used ONLY at build time (pip + RDS CA download).
ARG CORP_CA_FILE=bayer-proxy-root-ca.crt
# AWS RDS CA bundle, downloaded at build time (through the proxy args) and verified.
ARG RDS_CA_URL=https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first for layer caching. psycopg[binary] bundles libpq → no system libpq.
COPY pyproject.toml README.md ./
COPY src ./src
COPY docker/certs /tmp/certs
COPY docker/fetch_rds_ca.py /tmp/fetch_rds_ca.py
RUN set -eu; \
    if [ -f "/tmp/certs/${CORP_CA_FILE}" ]; then \
      python -c "import certifi,sys;sys.stdout.write(open(certifi.where()).read())" > /tmp/pip-ca.pem 2>/dev/null \
        || cat /etc/ssl/certs/ca-certificates.crt > /tmp/pip-ca.pem 2>/dev/null || : ; \
      cat "/tmp/certs/${CORP_CA_FILE}" >> /tmp/pip-ca.pem; \
      export PIP_CERT=/tmp/pip-ca.pem; \
      echo "pip: using corporate CA ${CORP_CA_FILE} (build-time only)"; \
    fi; \
    pip install --no-compile . ; \
    python /tmp/fetch_rds_ca.py "${RDS_CA_URL}" /etc/ssl/certs/rds-global-bundle.pem; \
    rm -rf build src/*.egg-info; \
    rm -rf /tmp/certs /tmp/pip-ca.pem /tmp/fetch_rds_ca.py

# libpq sslrootcert for RDS (db.py: remote host -> sslmode=verify-full + this file).
# Override at run time only if the bundle lives elsewhere.
ENV RDS_CA_BUNDLE=/etc/ssl/certs/rds-global-bundle.pem

# Migrations stay in the image so they can be run from it later.
COPY alembic.ini ./
COPY alembic ./alembic

RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin rtb \
    && mkdir -p /app/.data \
    && chown -R rtb:rtb /app/.data
USER rtb

EXPOSE 8100

# GET /healthz → {"ok": true} (no DB). DB check: GET /api/v1/health/db.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8100/healthz', timeout=4).status == 200 else 1)"

# nginx runs in the same task → trust X-Forwarded-* only from localhost.
CMD ["uvicorn", "rtb_backend.main:app", "--host", "0.0.0.0", "--port", "8100", \
     "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1"]
