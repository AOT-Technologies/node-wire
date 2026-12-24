<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Configuration guide

Node Wire is configured primarily through environment variables and a YAML configuration file.

## Environment variables

All secrets and settings are loaded from environment variables. A template is provided at `sample.env`. To create your `.env` from it, run:

```bash
# Linux/macOS/PowerShell
cp sample.env .env

# Windows (CMD)
copy sample.env .env
```

### Required variables

The following variables control which connectors load:

| Variable | Description |
|----------|-------------|
| `NW_ALLOWED_CONNECTORS` | **Required.** A comma-separated list of connector names to load (for example, `fhir_epic,http_generic`). Node Wire defaults to a fail-closed policy: unset or empty loads **no** connectors, even when they are `enabled` in `config/connectors.yaml`. |
| `NW_CONNECTOR_MODULE_PREFIX` | Optional. Connectors whose entry-point target module does not start with this prefix are skipped with a warning. Default `node_wire_`; set to `""` to disable the check. |

### Connector secrets

Each connector reads its credentials from the following variables:

| Section | Key Variables | When Needed |
|---------|---------------|-------------|
| **FHIR Epic** | `EPIC_FHIR_BASE_URL`, `EPIC_TOKEN_URL`, `EPIC_CLIENT_ID`, `EPIC_KID`, `EPIC_PRIVATE_KEY` | Epic EHR integration |
| **FHIR Cerner** | `CERNER_FHIR_BASE_URL`, `CERNER_TOKEN_URL`, `CERNER_CLIENT_ID`, `CERNER_KID`, `CERNER_PRIVATE_KEY`, `CERNER_SCOPES` | Cerner EHR integration |
| **Google Drive** | `GOOGLE_DRIVE_SA_JSON`, `GOOGLE_DRIVE_FOLDER_ID` | Google Drive connector |
| **SMTP** | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USE_TLS`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `FROM_EMAIL` | Sending emails; relay pinned on the server (env or `connectors.yaml`, not request payload) |
| **Postgres** | `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DATABASE`, `POSTGRES_SSLMODE`, `POSTGRES_USERNAME`, `POSTGRES_PASSWORD`; optional `NW_POSTGRES_MODE`, `NW_POSTGRES_STATEMENT_TIMEOUT_MS`, `NW_POSTGRES_MAX_ROWS`, `NW_POSTGRES_POOL_MAX`, `NW_POSTGRES_ALLOWED_SCHEMAS`, `NW_POSTGRES_ALLOWED_TABLES` | Postgres connector; connection target is server-side only |
| **Slack** | `SLACK_BOT_TOKEN` | Sending Slack messages |
| **n8n** | `N8N_API_KEY` (`instance_url` is set in `connectors.yaml`) | n8n public API and workflow webhooks |
| **Stripe** | `STRIPE_BASIC_AUTH` | Stripe payments |
| **Salesforce** | `SALESFORCE_INSTANCE_URL`, `SALESFORCE_TOKEN_URL`, `SALESFORCE_CLIENT_ID`, `SALESFORCE_CLIENT_SECRET`, `SALESFORCE_REFRESH_TOKEN` | Salesforce CRM integration |
| **LLM / Agent** | `LLM_PROVIDER`, `GROQ_API_KEY` / `GROQ_MODEL`, `NVIDIA_API_KEY` / `NVIDIA_BASE_URL` / `NVIDIA_MODEL`, `OPENROUTER_API_KEY` / `OPENROUTER_BASE_URL` / `OPENROUTER_MODEL` / `OPENROUTER_MODELS`, `OLLAMA_BASE_URL` / `OLLAMA_MODEL` / `OLLAMA_API_KEY` (or other provider keys) | AI agent and ToolHive (Groq, NVIDIA, OpenRouter, local Ollama). The playground does not read these: its agents use the providers added in AI models. OpenRouter free models log prompts — do not send PHI/confidential data. |

### Transport & binding config

The following variables control how each binding listens and who may call it:

| Variable | Description | Default |
|----------|-------------|---------|
| `MODE` | Execution mode (`API` or `GRPC`). There is no working `MODE=MCP` — that value starts a stub process (`McpServer()` then an infinite sleep loop, no JSON-RPC handling) left over from an early proof of concept. Run MCP via `python -m agents.mcp_entrypoint` instead (see [MCP overview](mcp.md#which-mcp-path)). | `API` |
| `PORT` | Port for the REST API | `8000` |
| `NW_REST_HOST` | REST API bind address | `127.0.0.1` |
| `NW_REST_PLAYGROUND_ENABLED` | Mount the local [playground](https://github.com/AOT-Technologies/node-wire/blob/main/playground/README.md) at `/playground/` (UI, assets and `/playground/api/*`) when `true`. **Off by default** (checkout only: it is not in any wheel or image). `uv run nw playground` sets it for its own process | `false` |
| `NW_REST_PLAYGROUND_ALLOW_WITH_AUTH` | Mount the playground even when REST auth is configured (`NW_REST_API_KEY` / `NW_REST_JWT_SECRET`). Without it the playground is not mounted and an error is logged. With it, `/playground/*` (including its API) is public on that server; auth on the other routes is unchanged. `nw playground --allow-with-auth` sets it | `false` |
| `NW_MCP_TRANSPORT` | MCP transport mode (`stdio` or `streamable-http`) | `stdio` |
| `NW_MCP_HOST` | MCP streamable-http bind address | `127.0.0.1` |
| `NW_MCP_PORT` | Port for streamable-http MCP | `8081` |
| `NW_REST_AUTH_DISABLED` | Disable REST API authentication (local dev only) | `false` |
| `NW_MCP_AUTH_DISABLED` | Disable MCP authentication (local dev only); default (unset) enforces auth. The legacy `NW_MCP_AUTH_ENABLED` flag is deprecated. | `false` |
| `NW_MCP_API_KEY` | Shared secret for MCP API-key auth (set in production) | _(unset)_ |
| `NW_MCP_TOOL_MODE` | `list` — every tool in `tools/list`; `search` — list only `nw_search_tools` + `nw_call_tool` and hand out tool schemas on demand (for large connectors). Unknown values fail at startup | `list` |
| `NW_EXPOSE_PROFILE` | Serve only the actions in `expose/<connector_id>/<profile>.yaml` on every surface; unset exposes everything. See [Action exposure](exposure.md) | _(unset)_ |
| `NW_EXPOSE_DIR` | Folder holding the exposure profiles | `expose/` beside `config/` |
| `NW_EXPOSE_STRICT_VERSION` | `true` refuses to start when a profile was written for another connector version (otherwise a warning) | `false` |
| `NW_MCP_SCOPE_POLICY_DEFAULT` | Scope policy when action map has no entry: `deny` (conventional `mcp:<connector>.<action>`) or `allow` (map-only). Exactly `allow` or `deny` (any case); **any other value fails startup** with a message naming the variable | `deny` |
| `NW_MCP_SCOPE_POLICY_STRICT` | Fail startup if scope policy would be disabled (`allow` + empty map) | `false` |
| `NW_GRPC_API_KEY` | Shared secret for gRPC metadata (`authorization` or `x-api-key`) | _(unset)_ |
| `NW_GRPC_API_KEY_SCOPES` | Scopes for gRPC API key (same format as `NW_MCP_API_KEY_SCOPES`) | _(empty)_ |
| `NW_GRPC_AUTH_DISABLED` | Disable gRPC authentication (local dev only; pair with `NW_MCP_SCOPE_POLICY_DEFAULT=allow` or scoped dev keys) | `false` |
| `NW_GRPC_TLS_CERT_PATH` | gRPC server TLS certificate | _(unset)_ |
| `NW_GRPC_TLS_KEY_PATH` | gRPC server TLS private key | _(unset)_ |
| `NW_GRPC_REQUIRE_TLS` | Fail startup if TLS credentials are missing | `false` |
| `NW_JWT_AUDIENCE` | Expected JWT `aud` claim when any `*_JWT_SECRET` is set (MCP / REST / gRPC) | _(required with JWT secret)_ |
| `NW_JWT_ISSUER` | Expected JWT `iss` claim when any `*_JWT_SECRET` is set | _(required with JWT secret)_ |
| `NW_SMTP_ALLOWED_HOSTS` | Optional comma-separated SMTP relay hostnames permitted for `smtp.send_email` (recommended for production) | _(unset = env relay only)_ |
| `NW_HTTP_GENERIC_ALLOWED_HOSTS` | Optional egress allowlist for the `http_generic` connector only | _(unset)_ |
| `NW_REST_ALLOWED_HOSTS` | Egress allowlist for `RestConnector` / OpenAPI-generated connectors (comma-separated hostnames). Distinct from `NW_HTTP_GENERIC_ALLOWED_HOSTS`. **Required** for any `base_url` (YAML, `tenants.yaml` or `/v1`) whose host differs from the connector's spec server; without it such configs are rejected at write time and at call time. | _(unset)_ |
| `NW_REST_DNS_CACHE_SECONDS` | How long a host that passed the outbound SSRF DNS check (no loopback, private or metadata address) is trusted before it is resolved again. Hosts that fail the check are re-resolved on every call. `0` resolves on every call. | `30` |
| `NW_REST_TRUST_ENV` | When `true`, generated REST connectors construct httpx with `trust_env=True` so `HTTPS_PROXY` / `HTTP_PROXY` apply. Default remains SSRF-safe (`false`); enabling this re-introduces proxy-based egress — the operator is responsible for proxy trust. Redirects stay disabled. | `false` |

### Authentication & request limits

Defaults in the following table are the values in code, not recommendations — see
[Security best practices](#security-best-practices) for what to set in production.

| Variable | Description | Default |
|----------|-------------|---------|
| `NW_REST_API_KEY` | Shared secret for REST API-key auth. Send as `Authorization: Bearer <key>` or `X-API-Key: <key>` | _(unset)_ |
| `NW_REST_API_KEY_SCOPES` | Scopes granted to `NW_REST_API_KEY` (JSON array, or comma/space-separated) | _(empty)_ |
| `NW_MCP_API_KEY_SCOPES` | Scopes granted to `NW_MCP_API_KEY` (same format) | _(empty)_ |
| `NW_REST_JWT_SECRET` | HS256 secret for REST JWT ingress auth. Requires `NW_JWT_AUDIENCE` + `NW_JWT_ISSUER` | _(unset)_ |
| `NW_MCP_JWT_SECRET` | HS256 secret for MCP JWT ingress auth | _(unset)_ |
| `NW_GRPC_JWT_SECRET` | HS256 secret for gRPC JWT ingress auth | _(unset)_ |
| `NW_REST_LOAD_DOTENV` | Load `.env` from disk at startup. Set `false` in production | `true` |
| `NW_REST_MAX_BODY_BYTES` | Max JSON body on `/connectors/*` and `/v1/*`, rejected before parsing | `10485760` (10 MiB) |
| `NW_REST_TRUSTED_PROXY_HOPS` | Number of reverse proxies in front of the app, so REST's client-IP fallback cannot be spoofed via `X-Forwarded-For`. `0` ignores the header | `0` |

### Rate limiting

Two independent limiters. The **global token bucket** is always on (unless disabled) and is
shared by every caller, so one noisy identity can still exhaust it for everyone. The
**per-identity sliding window** is opt-in and isolates callers from each other. Both are
`node_wire_runtime` facilities shared by REST, MCP, and gRPC.

| Variable | Description | Default |
|----------|-------------|---------|
| `NW_RATE_LIMIT_DISABLED` | Disable the global token bucket entirely | `false` |
| `NW_RATE_LIMIT_BURST` | Global bucket capacity | `50` |
| `NW_RATE_LIMIT_REFILL_RATE` | Global bucket refill, tokens per second | `10.0` |
| `NW_RATE_LIMIT_PER_IDENTITY_ENABLED` | Enable the per-identity sliding-window limiter | `false` |
| `NW_BREAKER_<CONNECTOR_ID>_FAIL_MAX` | Failed invocations that open that connector's circuit breaker, per tenant instance. `<CONNECTOR_ID>` is upper-cased with non-alphanumerics as `_` (`http_generic` is `HTTP_GENERIC`). A connector can also set the `breaker_fail_max` class attribute; the variable wins. Only upstream-health failures count (see [Domain](architecture/domain.md#results-and-errors)) | `5` |
| `NW_BREAKER_<CONNECTOR_ID>_RESET_TIMEOUT` | Seconds the breaker stays open before one trial call is allowed. Class attribute: `breaker_reset_timeout` | `30` |
| `NW_RATE_LIMIT_PER_IDENTITY_MAX_REQUESTS` | Requests allowed per window, per identity | `120` |
| `NW_RATE_LIMIT_PER_IDENTITY_WINDOW_SECONDS` | Window size in seconds | `60` |
| `NW_RATE_LIMIT_PER_IDENTITY_MAX_TRACKED_KEYS` | LRU cap on tracked identities (bounds memory) | `10000` |
| `NW_RATE_LIMIT_PER_IDENTITY_KEY_TTL_SECONDS` | Idle eviction for a tracked identity (bounds memory) | `3600` |

The limiters key callers as follows:

| Transport | Bucket key | Fallback |
|---|---|---|
| REST | API-key / JWT fingerprint when auth is enabled | client IP (honours `NW_REST_TRUSTED_PROXY_HOPS`) |
| MCP | authenticated principal | one shared per-transport bucket |
| gRPC | authenticated principal | one shared per-transport bucket |

The REST-only `NW_REST_RATE_LIMIT_ENABLED` family (`_MAX_REQUESTS`, `_WINDOW_SECONDS`,
`_MAX_TRACKED_KEYS`, `_KEY_TTL_SECONDS`) still works as a **deprecated alias**; the canonical
`NW_RATE_LIMIT_PER_IDENTITY_*` names take precedence when both are set.

### Multi-tenancy

The following variables control tenant resolution:

| Variable | Description | Default |
|----------|-------------|---------|
| `NW_MULTITENANCY_ENABLED` | When `true`, resolve tenant from header / `NW_TENANT_ID` / JWT and require a tenant (missing → error). When `false`, always `__default__`. | `false` |
| `NW_TENANT_ID` | **MCP stdio only** — default process pin. Chat can override via `nw_select_tenant` unless `NW_MCP_TENANT_PIN_LOCKED=true`. Do not set on multi-tenant streamable-http (use `X-Tenant-ID` instead). | _(unset)_ |
| `NW_TENANT_ID_HEADER` | HTTP/gRPC header name for tenant id (case-insensitive) | `X-Tenant-ID` |
| `NW_ALLOW_LOCAL_SECRET_FILE` | `true` enables the encrypted local secret file (development). Without a secret store, `/v1` secret writes fail with 400. See [Tenancy](architecture/tenancy.md#where-tenant-secrets-are-stored). | `false` |
| `NW_LOCAL_SECRET_KEY` | Fernet key that encrypts the local secret file. Required with `NW_ALLOW_LOCAL_SECRET_FILE`. | unset |
| `NW_LOCAL_SECRET_FILE` | Absolute path of the local secret file, outside the source tree. Required with `NW_ALLOW_LOCAL_SECRET_FILE`. | unset |
| `NW_API_KEYS_FILE` | JSON file of tenant-bound API keys `[{key_id, hash, prefix, tenant, scopes}]` (`scrypt$` hashes from `hash_api_key`; `prefix` is the key's first 8 characters), used by REST, gRPC and MCP. See [Tenancy](architecture/tenancy.md#tenant-bound-api-keys). | unset |
| `NW_TRUSTED_TENANT_HEADER` | `true` when an authenticating gateway sets the tenant header, so tenant-less credentials may use it. Required for the shared API key in multi-tenant mode unless `NW_API_KEYS_FILE` is set. | `false` |
| `NW_TENANTS_PATH` | Path to the YAML file that persists runtime named configs + tenant secret overlays (`config/tenants.yaml` by default; gitignored). Loaded by REST, gRPC, and standalone MCP (`McpServer` / `agents.mcp_entrypoint`) at startup. | `config/tenants.yaml` |
| `NW_MCP_ALLOWED_TENANTS` | Comma-separated tenant ids the MCP server may list or select. Empty = all tenants that have configs. | _(unset)_ |
| `NW_MCP_TENANT_PIN_LOCKED` | When `true`, reject `nw_select_tenant` (pin always wins). | `false` |
| `NW_PROXY_SECRET` | **stacklok-built servers only.** Shared secret the ToolHive tenant proxies send as `X-NW-Proxy-Secret`; when set, a request without the matching header cannot claim a tenant. The generated placeholder `REPLACE_ME_PROXY_SECRET` is always rejected. Set from `deploy/proxy-secret.yaml` (see [stacklok MCP servers](stacklok-mcp-servers.md)). | _(unset = not checked)_ |

How these combine (tenant precedence per transport, entitlement, tenant secret naming, the MCP
tenant/config tools, the pin contract for embedded hosts) is described once, in
[Tenancy](architecture/tenancy.md).

### nw CLI

The `nw` CLI reads these variables:

| Variable | Description | Default |
|----------|-------------|---------|
| `NW_DEBUG` | Any value except empty, `0` or `false` makes `nw` print the full traceback with an error, like `--debug`. | _(unset)_ |

### Playground

The playground server reads these variables. The mount itself is controlled by
`NW_REST_PLAYGROUND_ENABLED` and `NW_REST_PLAYGROUND_ALLOW_WITH_AUTH` in the
**Transport & binding config** table. How the playground works is in
[`playground/README.md`](https://github.com/AOT-Technologies/node-wire/blob/main/playground/README.md).

| Variable | Description | Default |
|----------|-------------|---------|
| `NW_PLAYGROUND_DATA_DIR` | Folder for the playground's SQLite database (`playground.db`) and build job folders (`jobs/<id>/`). Delete the folder to reset the playground | `playground/.data` |
| `NW_PLAYGROUND_ALLOWED_HOSTS` | Comma-separated extra host names a local playground's server answers to, besides `localhost` and IP addresses. Other names get `403` on every route. Not used in deployed mode | (none) |
| `NW_PLAYGROUND_KEEP_RUNS` | Circuit runs kept per circuit. Older runs are pruned at startup and after each run | `50` |
| `NW_PLAYGROUND_KEEP_JOB_DAYS` | Days a finished build job (row and folder) is kept | `30` |
| `NW_PLAYGROUND_SECRETS_DIR` | Where `nw playground` keeps its encrypted local secret file (`secrets.enc`) and generated key (`secret.key`) when no secret store is configured (not used for that when `NW_SECRET_BACKEND` is not `env` or `NW_ALLOW_LOCAL_SECRET_FILE` is already set). Also holds `chat-keys.key`, the key that encrypts the API keys of AI model providers | `~/.node-wire/playground` |
| `NW_CLAUDE_BIN` | Path to the Claude Code CLI used by Build with AI and by circuit LLM steps on a `claude/…` model | `claude` on `PATH` |

---

## Configuration file (`config/connectors.yaml`)

This file determines which connectors are enabled and which protocols they are exposed through. Each entry has the following shape:

```yaml
connectors:
  google_drive:
    enabled: true
    exposed_via:
      - rest
      - grpc
      - mcp
```

- **enabled**: Whether to load the connector at startup.
- **exposed_via**: List of protocols (`rest`, `grpc`, `mcp`).

---

## Secrets management

The factory selects a secret provider from `NW_SECRET_BACKEND`. Env lookups use the key as
given, then `key.upper()` (for example, `my_key` then `MY_KEY`).

| Variable | Description | Default |
|----------|-------------|---------|
| `NW_SECRET_BACKEND` | Secret provider to use: `env` or `aws_env` (see [Secret backend](#secret-backend-nw_secret_backend)) | `env` |
| `NW_ENV_SECRET_LEGACY_EMPTY` | Return `""` instead of raising for a missing key. Legacy behaviour — do not use in production | `false` |
| `NW_AWS_SECRETS_MANAGER_SECRET_ID` | Secret name or ARN. **Required** when `NW_SECRET_BACKEND=aws_env` | _(unset)_ |
| `AWS_REGION` | AWS region for `aws_env` | `us-east-1` |

Missing keys raise `SecretNotFoundError` (fail-closed) unless `NW_ENV_SECRET_LEGACY_EMPTY=true`.
A connector call then fails with `SECRET_NOT_FOUND` (`TENANT_SECRET_NOT_FOUND` for a tenant's
secret), category `FATAL`: the server is misconfigured, so REST answers 500, not 401.

### Secret backend (`NW_SECRET_BACKEND`)

The backend values behave as follows:

| Value | Behavior |
|---|---|
| `env` _(default)_ | Reads from process environment. Raises `SecretNotFoundError` for absent keys (fail-closed). |
| `aws_env` | Tries AWS Secrets Manager JSON bundle first; falls back to env on `SecretNotFoundError`. Propagates `SecretProviderError` immediately (broken provider is never silently swallowed). |

Additional cloud backends (`vault`, `azure`, `gcp`) ship as optional extras in
`node-wire-runtime` but are **not** wired into the factory — using them
requires custom composition:

```bash
pip install "node-wire-runtime[aws]"    # boto3
pip install "node-wire-runtime[vault]"  # hvac
pip install "node-wire-runtime[azure]"  # azure-keyvault-secrets
pip install "node-wire-runtime[gcp]"    # google-cloud-secret-manager
```

### Google Drive service account (local example)

For local development, you can set `GOOGLE_DRIVE_SA_JSON` to the absolute path of your service account JSON file.

**PowerShell (Windows):**

```powershell
$saPath = "C:\path\to\service_account.json"
$env:GOOGLE_DRIVE_SA_JSON = Get-Content -Path $saPath -Raw
```

**Bash (Linux/macOS):**

```bash
export GOOGLE_DRIVE_SA_JSON=$(cat /path/to/service_account.json)
```

---

## Security best practices

- **Production REST:** Set `NW_REST_API_KEY` and send `Authorization: Bearer <key>` or `X-API-Key: <key>`.
- **Disable dotenv:** Set `NW_REST_LOAD_DOTENV=false` in production to prevent loading from a `.env` file on disk.
- **Fail closed:** Always explicitly list allowed connectors in `NW_ALLOWED_CONNECTORS`.
- **Scope policy:** Unset `NW_MCP_SCOPE_POLICY_DEFAULT` defaults to **deny** in code. Configure `NW_MCP_API_KEY_SCOPES`, `NW_REST_API_KEY_SCOPES`, and `NW_GRPC_API_KEY_SCOPES` (or JWT claims) for each transport. Use `NW_MCP_SCOPE_POLICY_DEFAULT=allow` only for intentional local fail-open.
- **JWT ingress auth:** When using `NW_MCP_JWT_SECRET`, `NW_REST_JWT_SECRET`, or `NW_GRPC_JWT_SECRET`, set `NW_JWT_AUDIENCE` and `NW_JWT_ISSUER`. Minted tokens must include `exp`, `iat`, `aud`, and `iss` (HS256; asymmetric RS256 is not yet supported for bindings).
- **Log redaction:** A platform-wide logging filter redacts PHI-like field names and values (for example `search_params`, `body`, patient identifiers). FHIR connectors log operation mode, HTTP status, and counts only—not request parameters or raw FHIR response bodies.
- **Rate limiting:** The always-on global bucket is shared by every caller, so it only gives coarse DoS protection. Set `NW_RATE_LIMIT_PER_IDENTITY_ENABLED=true` to isolate callers from each other, and set `NW_REST_TRUSTED_PROXY_HOPS` to your reverse-proxy depth so the REST IP fallback is not spoofable. Full reference: [Rate limiting](#rate-limiting).
- **REST body size:** Set `NW_REST_MAX_BODY_BYTES` (default 10 MiB) to cap JSON bodies on `/connectors/*` and `/v1/*` before handlers parse them. Also set `client_max_body_size` (or equivalent) on your reverse proxy for defense in depth.
- **Config admin API (`/v1`):** every route needs a scope in the caller's JWT `scopes` or in `NW_REST_API_KEY_SCOPES`. Config reads (including secret key names) need `nw:config:read`; config create/update/delete/set-default need `nw:config:write`; secret writes, including `secrets` sent inline with a config, need `nw:secrets:write`. `POST /v1/config/init` for one tenant (with `X-Tenant-ID`) needs `nw:config:write`; the headerless full init, `GET /v1/tenants` and `PUT /v1/tenants/{tenant_id}/enabled` need `nw:platform:admin`. `nw:platform:admin` satisfies every scope; the connector wildcard `*` does not. Without admin, a caller acts only on its JWT `tenant_id`, so API keys, tenantless JWTs and single-tenant (`__default__`) writes need admin. Each change logs one `audit_event=config_change` line (principal, tenant, connector, config and the number of secret keys written; never names or values).
- **Network bindings:** MCP streamable-http defaults to `NW_MCP_HOST=127.0.0.1`; set `0.0.0.0` only when intentionally exposing beyond localhost. For gRPC, set `NW_GRPC_TLS_CERT_PATH` and `NW_GRPC_TLS_KEY_PATH`, or enable `NW_GRPC_REQUIRE_TLS=true` in production to refuse plaintext startup. Terminate TLS at a reverse proxy if not terminating in-process.

## Related

- [Tenancy](architecture/tenancy.md): how the multi-tenancy variables combine.
- [Troubleshooting](troubleshooting.md): common configuration errors and fixes.
