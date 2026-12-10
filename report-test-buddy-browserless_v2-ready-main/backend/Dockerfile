# Deno-based backend container hosting all edge functions in one process.
# Use AWS Public ECR for the OS because Docker Hub's CloudFront blob endpoint
# is blocked or unreliable on the corporate network.
FROM public.ecr.aws/docker/library/debian:bookworm-slim

ARG DENO_VERSION=1.46.3
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl unzip wget \
    && curl -fsSL \
      "https://github.com/denoland/deno/releases/download/v${DENO_VERSION}/deno-x86_64-unknown-linux-gnu.zip" \
      -o /tmp/deno.zip \
    && unzip /tmp/deno.zip -d /usr/local/bin \
    && chmod +x /usr/local/bin/deno \
    && rm -rf /var/lib/apt/lists/* /tmp/deno.zip \
    && deno --version

WORKDIR /app

# Corporate proxy (optional build-args for VDI builds)
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG http_proxy
ARG https_proxy
ARG NO_PROXY=127.0.0.1,localhost
ARG no_proxy=127.0.0.1,localhost
ENV HTTP_PROXY=$HTTP_PROXY \
    HTTPS_PROXY=$HTTPS_PROXY \
    http_proxy=$http_proxy \
    https_proxy=$https_proxy \
    NO_PROXY=$NO_PROXY \
    no_proxy=$no_proxy

# Copy edge functions and the gateway server
COPY supabase/functions ./functions
COPY backend/server.ts  ./server.ts
COPY backend/deno.json  ./deno.json
COPY backend/docker-entrypoint.sh ./docker-entrypoint.sh
# Strip Windows CRLF line endings (prevents "exec ./docker-entrypoint.sh: no such file or directory")
RUN sed -i 's/\r$//' ./docker-entrypoint.sh && chmod +x ./docker-entrypoint.sh

# AWS RDS CA bundle for DB_BACKEND=rds (verify TLS; never rejectUnauthorized:false).
# Uses bake-time HTTP(S)_PROXY build-args on corporate VDI.
RUN mkdir -p /app/certs \
    && curl -fsSL \
      "https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem" \
      -o /app/certs/global-bundle.pem \
    && test -s /app/certs/global-bundle.pem
ENV RDS_CA_BUNDLE=/app/certs/global-bundle.pem

# Pre-cache all function deps at build time (includes playwright-core for Solo headed).
# --unsafely-ignore-certificate-errors: Bayer SSL inspection breaks Deno's Mozilla CA store.
# Runtime has no outbound DNS for esm.sh on many corp/Docker Desktop setups, so cache MUST succeed.
# Deno 1.46.3 expects boolean nodeModulesDir (not "auto") and has no dep-style
# `deno install`. Normalize config, then cache all function modules
# (includes npm:postgres via functions/_shared/pg.ts).
RUN set -e; \
    sed -i 's/"nodeModulesDir": "auto"/"nodeModulesDir": true/' deno.json; \
    FILES=$(find functions -name '*.ts' ! -name '*.test.ts' | sort); \
    echo "Caching $(echo $FILES | wc -w) files in one resolution..."; \
    deno cache --unsafely-ignore-certificate-errors --no-check $FILES server.ts

EXPOSE 8000
ENV PORT=8000
# Clear bake-time proxy; compose/ECS inject runtime networking env.
ENV HTTP_PROXY= HTTPS_PROXY= http_proxy= https_proxy=

HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://localhost:8000/healthz || exit 1

ENTRYPOINT ["./docker-entrypoint.sh"]