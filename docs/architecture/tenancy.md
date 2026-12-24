<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Tenancy

How Node Wire isolates callers by tenant: where the tenant comes from, how named configs entitle
it, where its secrets live, and how MCP sessions select them. This page owns that behaviour.
Environment variables are listed in [Configuration — Multi-tenancy](../configuration.md#multi-tenancy).
A runnable walkthrough is in [Use a connector](../connectors.md).

Read [Domain](domain.md#tenancy) and [Seams](seams.md) first.

The following diagram shows the model in brief. Each tenant gets an instance pinned to its own config and secrets, and a tenant with no config is refused:

![Requests from tenants acme and globex get instances pinned to their own config and credentials. Tenant initech has no config and is refused.](../images/media/tenancy.svg)

## Single-tenant by default

With `NW_MULTITENANCY_ENABLED` unset or `false`, every call resolves to `__default__`, and the
connectors enabled in `config/connectors.yaml` are that tenant's configs. Set it to `true` to
resolve a tenant per request. `NW_TENANTS_PATH` (default `config/tenants.yaml`, gitignored) holds
the named configs and per-tenant secret overlays. REST, gRPC and standalone MCP
(`agents.mcp_entrypoint`, generated hosts, ToolHive images) all load it at startup.
The format is shown in the `config/tenants.example.yaml` that `nw gen-stacklok` writes into a generated project ([stacklok MCP servers](../stacklok-mcp-servers.md#what-the-generated-server-does)); the repository's own `config/` has no example file.

## Entitlement and named configs

- **A config existing is what entitles a tenant** to a connector. A tenant with no config gets
  `ConfigNotFoundError` from the factory, which is `403` on REST.
- The first config created for a `(tenant, connector)` pair becomes its default. Pick another with
  `config_name` (the `factory.get` argument, the REST body field or the MCP tool argument).
- Configs are created, changed and deleted through the store: the REST API
  (`POST`/`GET`/`PUT`/`DELETE /v1/connectors/{cid}/configs[/{name}]`, `PUT …/{name}/default`), the
  playground's Connector detail and Tenants screens (which call those `/v1` routes), or by editing
  `tenants.yaml`. **MCP never writes configs.** `__default__` is the
  exception: it comes from `connectors.yaml` only, and `/v1` writes to it return `400`.
- A store write takes effect on the next `get()`, because the cached instance for that config is
  dropped at once.
- **Saved secrets only go where they were entered for.** A `/v1` write that changes an address
  (under `config`, `auth`, `auth_schemes` or `base_url`) of a config with saved secrets must send
  all of them again, whether it is a `PUT` or a `POST` of an existing name. `POST /v1/config/init`
  carries no secrets, so it can't move such a config, or drop it (delete it first). Names that
  would share secrets are refused: see [Tenant secrets](#tenant-secrets).

## Disabling a tenant

A tenant can be switched off without deleting anything. Its configs and secrets stay, and they can
still be read and edited, but every connector call for it fails with `TENANT_DISABLED` (`AUTH`) on
REST (`403`), gRPC and MCP. The check is in the store's `resolve()`, which every call goes through.

- Switch it with `PUT /v1/tenants/{tenant_id}/enabled` and the body `{"enabled": false}` (or
  `true`). It needs `nw:platform:admin`, and each change logs one `audit_event=config_change` line
  (`tenant.disable` or `tenant.enable`). An unknown tenant returns `404`; `__default__` can't be
  disabled (`400`).
- `GET /v1/tenants` still lists every tenant under `tenants`, and the disabled ones under
  `disabled`.
- The disabled list is saved in `tenants.yaml` (`disabled_tenants`, written only when it isn't
  empty), so it survives a restart.
- Deleting a tenant's last config removes the tenant; if it is created again it starts enabled.
- In code: `ConnectorConfigStore.set_tenant_enabled()`, `is_tenant_enabled()` and
  `disabled_tenants()`; `resolve()` raises `TenantDisabledError`.

## How the tenant is resolved

The highest source wins:

| Transport | 1st | 2nd | 3rd |
|---|---|---|---|
| REST / gRPC | The caller's tenant (tenant-bound key or JWT `tenant` claim), else `X-Tenant-ID` header (see [Who may pick a tenant](#who-may-pick-a-tenant)) | — | — |
| MCP streamable-http | The caller's tenant, else `X-Tenant-ID` header (per request) | — | — |
| MCP stdio | `nw_select_tenant` selection, unless `NW_MCP_TENANT_PIN_LOCKED=true` | `NW_TENANT_ID` pin | — |

- `NW_TENANT_ID_HEADER` renames the header. The tenant never comes from the URL, and it is never a
  connector-tool argument.
- With multi-tenancy on, a request with no tenant fails with `400 MISSING_TENANT`. There is no
  fallback to `__default__`.
- On streamable-http the per-request tenant always wins, so one client's `nw_select_tenant` can
  never shadow another concurrent client's tenant. A tool's `tenant_id` argument cannot leave the
  request tenant either. `NW_TENANT_ID` is read only on stdio.
- Streamable-http is stateless: every `POST` is authenticated and its tenant and upstream bearer
  resolved on its own, so a refreshed token or a new `X-Tenant-ID` applies to the next call. No
  `Mcp-Session-Id` is issued, and `GET` (server-to-client stream) returns `405`.
- A tenant claim (JWT or key) that disagrees with the header or session tenant fails closed with
  `403 TENANT_IDENTITY_MISMATCH`. It is never silently overridden.

## Who may pick a tenant

The `X-Tenant-ID` header is supplied by the caller, so node-wire does not trust it on its own.

- **`__default__` is operator-only.** A caller can never select it, by header or by token claim
  (`403 TENANT_IDENTITY_MISMATCH`). It is reached only through the `NW_TENANT_ID` stdio pin and
  operator/YAML configuration. It holds the operator's env-backed secrets.
- **Tenant-bound credentials** carry their own tenant, so the header can only agree with it.
  Use a JWT with a `tenant_id` claim, or an API-key registry file.
- **Tenant-less credentials** (the shared `NW_*_API_KEY`, or a JWT with no tenant claim) may supply a
  header only when `NW_TRUSTED_TENANT_HEADER=true`, meaning an authenticating gateway in front sets
  it. Otherwise the request is rejected with `403 TENANT_IDENTITY_MISMATCH`.
- With auth disabled (local development) or an embedding host that authenticates itself, there is
  no identity and the header is taken as given.

At startup, with multi-tenancy on, each binding refuses to start if **its own** shared API key is
configured (`NW_REST_API_KEY` for REST, `NW_GRPC_API_KEY` for gRPC, `NW_MCP_API_KEY` for MCP over
HTTP) unless `NW_API_KEYS_FILE` or `NW_TRUSTED_TENANT_HEADER=true` is set. Another binding's key left
in a shared `.env` does not matter, and MCP over stdio has no such rule: it has no header, so a
shared key cannot pick a tenant there. It logs the chosen tenancy mode.

### Tenant-bound API keys

Point `NW_API_KEYS_FILE` at a JSON array. It is used by REST, gRPC and MCP, and is read once at
startup (restart to change it):

```json
[{"key_id": "acme-prod", "hash": "scrypt$<64 hex>", "prefix": "<first 8 characters>", "tenant": "acme", "scopes": ["mcp:acme.read"]}]
```

Only the hash is stored. Generate the key with `openssl rand -hex 32` and hash it with the runtime's
`hash_api_key` (scrypt):

```bash
printf '%s\n' "$KEY" | uv run python -c \
  "from node_wire_runtime.caller_identity import hash_api_key; print(hash_api_key(input()))"
```

Give every entry its `prefix`, the key's first 8 characters. A token that matches no prefix is then
refused without running scrypt, which is slow on purpose. `prefix` is optional, but **one entry
without it** means any token could be that key, so every unknown token is hashed. Hashing never
blocks other requests, and at most 8 keys are checked at a time: past that, an unknown key gets
`503` (REST, MCP) or `RESOURCE_EXHAUSTED` (gRPC) and can retry. During a flood that can include a
real key the server hasn't accepted since it started; accepted keys and JWTs are not affected.

The server remembers the hash of each accepted key, so scrypt runs once per key, not on every
request. A key is presented like any API
key (`Authorization: Bearer` or `X-API-Key`) and its `scopes` apply to it alone;
`NW_*_API_KEY_SCOPES` apply only to the shared key.

The file is validated when the server starts, and a bad entry fails startup naming it (`entry 2`;
the hash is never printed). Each entry needs a non-blank `key_id`, `hash` and `tenant`; `hash` must
be `scrypt$` followed by 64 hex characters (a plain SHA-256 hash from an older release fails
startup: hash the key again); `scopes`, if present, must be a list of strings; `tenant` cannot be
`__default__`; `prefix`, if present, must be exactly 8 characters with no spaces; and no two entries may share a `hash` or a `key_id`. A blank tenant is refused
because it would make a tenant-less key, which can pick any tenant by header when
`NW_TRUSTED_TENANT_HEADER=true`.
To rotate, add a second entry for the same tenant, then remove the old one.

### Upgrading

| Change | Migration |
|---|---|
| Callers can no longer select `__default__` | Use a named tenant. |
| MCP streamable-http with no tenant is `400`, not `__default__` | Send a tenant header, or use a tenant-bound key. |
| Multi-tenant + shared API key refuses to start | Set `NW_API_KEYS_FILE`, or `NW_TRUSTED_TENANT_HEADER=true` behind a gateway. |
| A JWT with no tenant claim can no longer pick a tenant by header | Add a `tenant_id` claim, or set `NW_TRUSTED_TENANT_HEADER=true`. |
| `NW_API_KEYS_FILE` hashes are scrypt (`scrypt$<hex>`), not SHA-256; an old entry fails startup | Re-hash each key with `hash_api_key` (see [Tenant-bound API keys](#tenant-bound-api-keys)) and replace its `hash`. |

## The pin contract (hosts embedding the factory)

Resolve the request tenant once, with `resolve_tenant_id` in bindings or your own auth, then call
`ConnectorFactory.get(tenant_id=...)`. **Omitting `tenant_id` on `get` always resolves
`__default__`, never "the current request".** The returned instance is pinned. `run()` may omit
`tenant_id`, and a conflicting `run(tenant_id=...)` returns `TENANT_MISMATCH` (`ErrorCategory.AUTH`)
without running the action. Nested `call_action` calls inherit the pin.

## Tenant secrets

A named tenant's secret belongs to one exact tenant, connector, config and key. In environment
variables and cloud backends it has one scoped name:

- `NW_{TENANT}_{CONNECTOR}_{KEY}` for the default config;
- `NW_{TENANT}_{CONNECTOR}_{CONFIG}_{KEY}` for a named config (one credential vault per named config).

A value saved through `/v1` or the config's `secrets:` block in `tenants.yaml` is loaded into an
in-memory overlay, looked up first by those exact ids. Otherwise the scoped name is read from the
environment or the secret backend. Non-alphanumeric characters become `_`
and the name is upper-cased: config `test-drive` for tenant
`acme` on Google Drive reads `NW_ACME_GOOGLE_DRIVE_TEST_DRIVE_SA_JSON`. A missing secret fails
with `tenant secret not found: <tenant>/<connector>/...`.

The scoped name is not unique: tenant `acme` with config `smtp_default` and tenant `acme_smtp`
with config `default` spell the same one, as do `acme-eu` and `acme_eu`, or `acme` and `Acme`. So:

- `/v1` refuses (`409`) a new config or secret name that spells the same names as one in any tenant.
- Where two configs already do, or the secrets were saved for another one, neither reads that
  name from the environment or the backend. Save those secrets through `/v1`, or rename one.

### Where tenant secrets are stored

Secrets sent through `/v1` (`PUT /v1/connectors/{cid}/secrets`, or `secrets` in a config body) are
never written to `tenants.yaml`. That file holds configs and secret **names** only, and is created
`0600`. Values go to a secret store, and **with no store configured those requests fail with
`400`** (nothing is saved).

For development, enable the encrypted local file:

| Name | Value |
|------|--------|
| `NW_ALLOW_LOCAL_SECRET_FILE` | `true` |
| `NW_LOCAL_SECRET_KEY` | a Fernet key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `NW_LOCAL_SECRET_FILE` | absolute path **outside the source tree** (and outside `/app` in the image), for example a mounted volume |

The file is Fernet-encrypted and created `0600`. Startup refuses a missing key, a relative path or a
path inside the source tree. A wrong key is an error, never an empty store. There is no key
rotation yet. In production, supply secrets through environment variables or a cloud secret backend
(`NW_SECRET_BACKEND`), which is read-only.

Inline secret fields in a config (`*_value`, `password`, ...) are not read by any connector and are
dropped, with a warning, when `tenants.yaml` is written.

#### Upgrading

| Change | Migration |
|---|---|
| `/v1` secret writes return `400` until a store is configured | Enable the local file (see [Where tenant secrets are stored](#where-tenant-secrets-are-stored)), or use env vars / a cloud backend. |
| An existing `tenants.yaml` with plaintext `secrets:` | With a store configured it migrates automatically on the next start and the file is rewritten as names only. With no store it still loads (a warning is logged) and is kept `0600`. |
| Inline secret fields are no longer written | None needed. |

## MCP tenant and config tools

With multi-tenancy on, every Node Wire MCP server (`agents.mcp_entrypoint`, per-connector images
and `nw-mcp-builder` hosts) adds these tools:

| Tool | Does |
|---|---|
| `nw_list_tenants` `{connector_id?}` | Lists enabled tenants with configs, plus `current_tenant_id` / `pinned_tenant_id`. `NW_MCP_ALLOWED_TENANTS` limits the list. |
| `nw_select_tenant` `{tenant_id}` | Sets the session tenant for **every connector** on this process and returns its configs. On stdio it overrides the `NW_TENANT_ID` pin. On streamable-http the request's tenant still wins, so the selection does not change which tenant tool calls use. Rejected when `NW_MCP_TENANT_PIN_LOCKED=true`. Unknown tenants fail closed; a disabled tenant returns `TENANT_DISABLED`. |
| `nw_list_configs` `{connector_id?, tenant_id?}` | Lists named configs for the selected or pinned tenant. |
| `nw_select_config` `{config_name}` | Makes that name the default for **every connector** on this process. It returns `connectors_with_config` / `connectors_missing_config`. |

The dotted aliases (`nw.list_tenants`, …) still work. Every connector tool also accepts an optional
per-call `config_name`, which overrides `nw_select_config` for that call only.

Things that surprise people:

- **One config name for all connectors.** If tenant `acme` has Drive config `test-drive` but Epic
  only `test`, Epic calls fail until you select a name that exists on every connector you call, or
  add the missing config.
- **On streamable-http, select the tenant with the request.** Every HTTP request already carries a
  tenant (the caller's tenant or `X-Tenant-ID`), and that tenant outranks `nw_select_tenant`.
  A tool's `tenant_id` argument cannot leave the request tenant. To switch tenant over HTTP,
  send a different `X-Tenant-ID`.
- **Selections are per process.** Two images (Drive, Epic) are two processes, and selecting on one
  does not change the other. Run one MCP server with both connectors (`agents.mcp_entrypoint`) when
  one selection should cover both.
- `nw gen-stacklok` servers fix the tenant at the ToolHive proxy and expose only the config tools
  ([stacklok MCP servers](../stacklok-mcp-servers.md#what-the-generated-server-does)).

A typical session:

```text
1. tools/call nw_list_tenants  { "connector_id": "google_drive" }   # optional filter
2. tools/call nw_select_tenant { "tenant_id": "<id from step 1>" }  # returns configs
3. tools/call nw_select_config { "config_name": "<name from step 2>" }
4. tools/call google_drive_files_list  { "page_size": 10 }
```

### Running one multi-tenant MCP container under ToolHive

For the unified image over stdio, mount host `config/tenants.yaml` read-only at
`/app/config/tenants.yaml` and set:

| Name | Value |
|------|--------|
| `NW_MCP_TRANSPORT` | `stdio` |
| `NW_ALLOWED_CONNECTORS` | for example, `google_drive,fhir_epic` |
| `NW_MULTITENANCY_ENABLED` | `true` |
| `NW_TENANTS_PATH` | `/app/config/tenants.yaml` |
| `NW_MCP_AUTH_DISABLED` | `true` (local only) |
| `NW_MCP_SCOPE_POLICY_DEFAULT` | `allow` (local only) |
| `NW_MCP_TENANT_PIN_LOCKED` | `false` |

Connector credentials can live in the file's `secrets:` blocks or in per-tenant env vars, so flat
ToolHive secrets are optional.

## Next steps

- [Use a connector](../connectors.md): call a connector per tenant, in-process or over REST.
- [stacklok MCP servers](../stacklok-mcp-servers.md): how generated servers fix the tenant at the proxy.
