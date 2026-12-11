##
## SPDX-FileCopyrightText: 2026 AOT Technologies
## SPDX-License-Identifier: Apache-2.0
##

# node-wire Playground: deployed image
# ====================================
# The playground and everything it runs on, in one image: the REST + MCP server, the connectors,
# the web UI, and the generator toolchain for Build a connector / Build with AI.
#
# It runs in deployed mode (python -m playground.serve): sign-in with two-factor in front of every
# route, no Claude Code, and it refuses to start without two mounted secrets (mode 600):
#   /run/secrets/nw_playground_master_key      openssl rand -base64 32
#   /run/secrets/nw_playground_admin_password  the first admin's password (12+ characters)
# State (database, encrypted secrets, tenants, build jobs) lives in /data: mount a volume there.
# See docker/playground/README.md.
#
# Build (repo root as context; docker/playground/Dockerfile.dockerignore applies):
#   docker build -f docker/playground/Dockerfile -t node-wire-playground .
#
# Only this image is affected by what's below: the local `nw playground` still uses the full dev
# environment from pyproject.toml / uv.lock, which this file doesn't change.

# ---- 1. the web UI ------------------------------------------------------------------------
FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS web
WORKDIR /src/playground/web
RUN corepack enable
COPY playground/web/package.json playground/web/pnpm-lock.yaml ./
RUN --mount=type=cache,id=nw-playground-pnpm,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile
COPY playground/web/ ./
# vite writes to ../dist (playground/dist)
RUN pnpm exec vite build

# ---- 2. uv --------------------------------------------------------------------------------
FROM ghcr.io/astral-sh/uv:0.9.21@sha256:15f68a476b768083505fe1dbfcc998344d0135f0ca1b8465c4760b323904f05a AS uv

# ---- 3. build: the environment and the precompiled checkout -------------------------------
# Digest-pinned base (same as the root Dockerfile; update both when bumping).
FROM python:3.13-slim@sha256:7c61056e61ac89e852de05f3dc6fa51a6dd2181797bceed46aa725dd7cb2cd3b AS build
COPY --from=uv /uv /usr/local/bin/
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# The dev group brings the generator CLI (nw-cli and its builders) and pytest, which Build a
# connector runs on the code it generates. Everything else in it is tooling a running playground
# never imports: computed from uv.lock as what only those dev tools need, and skipped here.
ARG DEV_ONLY_PACKAGES="ast-serialize bandit boolean-py cachecontrol cfgv coverage cyclonedx-bom \
cyclonedx-python-lib defusedxml diff-cover distlib execnet filelock greenlet identify librt \
license-expression licenseheaders lxml msgpack mypy nodeenv packageurl-python pip pip-api \
pip-audit pip-licenses pip-requirements-parser playwright pre-commit prettytable py-serializable \
pyee pytest-base-url pytest-cov pytest-playwright pytest-xdist python-debian python-discovery \
python-magic python-slugify regex reuse sortedcontainers stevedore text-unidecode tomli tomli-w \
tomlkit virtualenv wcwidth"
# The Gemini client (agents extra) and what only it needs: the playground offers no Gemini
# provider, and src/agents loads it only when one is asked for.
ARG UNUSED_PACKAGES="google-generativeai google-ai-generativelanguage grpcio-status"

# Dependencies first, so they stay cached while only the code changes.
COPY pyproject.toml uv.lock README.md ./
COPY packages/ ./packages/
COPY nw-cli/ ./nw-cli/
COPY nw-connector-builder/ ./nw-connector-builder/
COPY nw-mcp-builder/ ./nw-mcp-builder/
COPY nw-stacklok-builder/ ./nw-stacklok-builder/
COPY src/ ./src/
RUN --mount=type=cache,id=nw-playground-uv,target=/root/.cache/uv \
    set -eu; skip=""; \
    for p in $DEV_ONLY_PACKAGES $UNUSED_PACKAGES; do skip="$skip --no-install-package $p"; done; \
    uv sync --frozen --extra agents --no-group docs $skip

COPY . .
COPY --from=web /src/playground/dist ./playground/dist
# Precompile the checkout (the environment already is): otherwise every new container compiles
# the connectors' large schema modules before it can serve. Timestamp-checked, so code that a
# build rewrites is recompiled.
RUN python -m compileall -q \
        src playground packages nw-cli/src nw-connector-builder/src nw-mcp-builder/src \
        nw-stacklok-builder/src

# ---- 4. the image -------------------------------------------------------------------------
FROM python:3.13-slim@sha256:7c61056e61ac89e852de05f3dc6fa51a6dd2181797bceed46aa725dd7cb2cd3b

LABEL org.opencontainers.image.title="node-wire-playground" \
      org.opencontainers.image.description="node-wire Playground, deployed mode (sign-in, encrypted secrets)" \
      org.opencontainers.image.source="https://github.com/AOT-Technologies/node-wire"

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home /data --shell /usr/sbin/nologin app \
    && install -d -o app -g app /data

# uv stays: a build's optional wheels step runs `uv build`. The environment stays root-owned
# (read-only to the app); the checkout belongs to the app, because builds write into it.
COPY --from=uv /uv /usr/local/bin/
COPY --from=build /opt/venv /opt/venv
COPY --from=build --chown=app:app /app /app
COPY --chmod=0755 docker/playground/entrypoint.sh /usr/local/bin/nw-playground-entrypoint

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_CACHE_DIR=/tmp/uv-cache \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    NW_PLAYGROUND_MODE=deployed \
    NW_PLAYGROUND_DATA_DIR=/data \
    NW_TENANTS_PATH=/data/tenants.yaml \
    NW_MULTITENANCY_ENABLED=true \
    NW_PLAYGROUND_DEFAULT_CONNECTORS=fhir_cerner,fhir_epic,github,google_drive,http_generic,n8n,postgres,salesforce,slack,smtp,stripe \
    NW_REST_LOAD_DOTENV=false \
    NW_PLAYGROUND_HOST=0.0.0.0 \
    NW_PLAYGROUND_PORT=8000 \
    HOME=/data

WORKDIR /app
USER app
VOLUME ["/data"]
EXPOSE 8000

# Checked every 2 s while starting (so it reports healthy as soon as it serves), then every 30 s.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s --retries=3 CMD \
    python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# Started as root (compose.yaml, kubernetes.yaml), the entrypoint hides the mounted secrets from
# builds and then drops to `app` for good; started as `app` (this default), it runs directly.
ENTRYPOINT ["/usr/local/bin/nw-playground-entrypoint"]
CMD ["python", "-m", "playground.serve"]
