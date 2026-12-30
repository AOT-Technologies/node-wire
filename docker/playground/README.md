<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Deployed playground image

One image with the playground and everything it needs: the REST and MCP server, the connectors,
the web UI, and the generator toolchain that Build a connector and Build with AI use. It runs the
playground in **deployed mode**: everyone signs in, secrets are encrypted with a key you mount, and
features that only make sense on a developer's machine are off.

| Deployed mode | What it means |
|---|---|
| Sign-in on every route | Password plus a code from an authenticator app, for every account. Covers `/playground/*`, node-wire's `/v1` and `/connectors`, MCP and the API docs. Open without a session: `/health`, `/ready`, the sign-in page and its assets. |
| One master key, mounted | Encrypts AI provider keys (AES-256-GCM) and tenant secrets (the runtime's encrypted file, keyed from it). The server refuses to start without it. |
| No local-only AI providers | Claude Code (it would run on one shared server login) and Ollama are for local playgrounds only. Use a hosted provider with an API key (Anthropic, OpenAI or compatible, Groq, OpenRouter, NVIDIA); Build with AI works with any of them. |
| Builds can't reach the keys | A build runs the generator and the tests it wrote with only `PATH`, locale, proxy and `uv` settings in its environment. The container starts as root only to copy the mounted secrets somewhere private, then runs as `app` with no capabilities; the server deletes the copies once read and closes its memory to other processes. |

## Quick start

From the repository root, with Docker running:

```bash
docker/playground/run.sh
```

It creates any missing secrets in `~/.node-wire/secrets` (a random master key, and a random admin
password it prints once), builds the image, starts it, waits until it's healthy and opens
`http://localhost:8000/playground/`. Sign in as `admin`, then set up two-factor with an
authenticator app. Existing secrets are never replaced.
`run.sh logs`, `run.sh down` and `run.sh reset` (deletes all data, asks first) do the rest;
`NW_SECRETS_DIR` and `NW_ADMIN_PASSWORD` change where the secrets live and the first password.
The sections below are the same steps by hand.

## Before you start

You need Docker (or a Kubernetes cluster) and a TLS reverse proxy or Ingress if anyone will reach
the playground from another machine. The session cookie is `Secure`: browsers send it over HTTPS,
or to `localhost`.

Create two secret files somewhere outside the repository:

```bash
mkdir -p ~/.node-wire/secrets && chmod 700 ~/.node-wire/secrets && cd ~/.node-wire/secrets
openssl rand -base64 32 > master_key                  # the master key
printf '%s' 'a long admin passphrase' > admin_password   # the first admin's password, 12+ characters
chmod 600 master_key admin_password
```

Keep them `600`: only the container's start-up (as root) reads them, and nothing the playground
runs afterwards can. On a Linux host that's enforced. Docker Desktop (macOS, Windows) doesn't
enforce file permissions on mounted host files, so there builds could still read them; run on
Linux (or Kubernetes) where that matters.

To keep the plain password off disk, store its hash instead:
`uv run python -m playground.auth hash` (from a checkout) prints one to put in `admin_password`.

Keep a copy of `master_key` apart from the data volume. Without it, saved secrets can't be read;
with it and a copy of the volume, they can.

## Run it with Docker Compose

From the repository root:

```bash
NW_SECRETS_DIR=~/.node-wire/secrets docker compose -f docker/playground/compose.yaml up -d --build
```

Open `http://localhost:8000/playground/`, sign in as `admin` and set up two-factor. The container listens on
`127.0.0.1:8000` only; publish it through your TLS proxy. Compose trusts one proxy's
`X-Forwarded-For` (`NW_REST_TRUSTED_PROXY_HOPS=1`), because sign-in throttling counts failures per
client address; set it to the number of proxies if you chain more than one.

Optional settings, passed through `compose.yaml`:

| Variable | Effect |
|---|---|
| `NW_ALLOWED_CONNECTORS` | Comma-separated connector ids to offer; unset offers the image's list (every shipped connector except the test and demo ones) |
| `NW_REST_TRUSTED_PROXY_HOPS` | Proxies to trust for `X-Forwarded-For` (default `1` in compose; `0` would make every client look like the proxy and share one sign-in lockout) |

## Run it on Kubernetes

[kubernetes.yaml](kubernetes.yaml) has a PersistentVolumeClaim, a one-replica Deployment and a
Service. Create the Secret from your two files first:

```bash
kubectl create secret generic nw-playground \
  --from-file=nw_playground_master_key=./master_key \
  --from-file=nw_playground_admin_password=./admin_password
kubectl apply -f docker/playground/kubernetes.yaml
```

Point the image at your registry's copy (by digest) and route an Ingress with TLS to the Service.
Keep one replica: the database is SQLite and only one build runs at a time. The pod starts as root
to hide the secrets from builds, then drops to uid 10001 with no capabilities; that needs the
`baseline` Pod Security level. Under `restricted`, run it as 10001 with the Secret at mode `0440`
instead, accepting that builds can read the secret files.

## Users

The first admin is created from `admin_password` when the database has no users; after that the
file is ignored and can be removed. Other users are created in **Admin** (the account menu in the
header) with a temporary password. At their first sign-in everyone sets up two-factor (scan a QR
code with an authenticator app, save 10 one-time recovery codes), then picks their own password.
Admins manage users, see the key status and audit log, and own the shared settings: tenants,
connector configs and their secrets, and AI model providers. Users chat, build, and run
connectors and circuits with what an admin set up, but can't change those settings. Give each
person their own account: everyone who signs in can use the connectors' saved credentials.

Lost phone? Sign in with a recovery code, or ask an admin for **Reset two-factor**. New recovery
codes: **Two-factor** in the account menu. Locked out of every admin account? Put a new password
in `admin_password`, start the container once with `NW_PLAYGROUND_ADMIN_RESET=true` (it also
clears that admin's two-factor), sign in, then remove the variable.

## What's kept, and where

Everything the playground saves lives in `/data`: the database (circuits, chats, providers, users,
sessions, audit log), the encrypted tenant-secrets file, tenant configs and build job folders.
Back up the volume and the master key separately.

Connectors you **publish** from Build a connector or Build with AI, and the ones an admin **imports**, are written into the
image's checkout. A copy of each is kept in `/data/connectors` and put back at every start, so they survive a restart and a new
container; **Discard** removes the copy. One that no longer fits the new image is skipped and logged. So is one that takes
over 30 seconds to load, or is left after 45 seconds in total, so a slow restore can't hold up the server; the next start tries
it again. Exposure profiles
(`expose/`) aren't kept: create them again in a new container.

Importing runs the sender's code with access to every tenant's
secrets, so only admins can, and only files from people you trust should be. Extra Python packages can't be added to the image,
so a connector that needs one is refused.

## Exposing it to the internet

Put a TLS reverse proxy (or Ingress) in front and set `NW_REST_TRUSTED_PROXY_HOPS` to the number of
proxies, so sign-in throttling sees real client addresses (the server logs a warning if requests
carry `X-Forwarded-For` while it is `0`). Sign-in is password plus two-factor for
every account, with lockouts after repeated failures; a saved credential is only ever sent to the
address it was entered for (changing a provider's endpoint or a connector config's address asks
for the key again). Run it on Linux so the build isolation above holds.

## What's in the image

About 600 MB: the server, the connectors, the web UI and the generator toolchain (the `nw` CLI,
its builders and `pytest`, which Build a connector runs on the code it generates). Developer-only
tools from the dev group (Playwright, mypy, pre-commit and the like) and the unused Gemini client
are left out, and the code is precompiled, so a new container serves in a few seconds; most of
that time is loading the enabled connectors, so a shorter `NW_ALLOWED_CONNECTORS` starts faster.
None of this changes the local `nw playground`, which keeps the full development environment.

`run.sh` builds from the files git knows about (tracked, plus new files that aren't ignored), so
build output and git-ignored local files never reach the image. A plain `docker build` relies on
`Dockerfile.dockerignore` for the same.

## Limits

- No key rotation yet. Replacing the master key means entering every saved secret again.
- Build with AI on a provider model reads text resources only; a PDF resource is skipped (Claude
  Code reads PDFs, but it's off when deployed). Add docs as links or text instead.
- Builds run as the same OS user as the server. They can't read the keys (see above), but they
  can read the encrypted data in `/data`, including the password hashes (scrypt).
