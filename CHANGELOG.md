<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security

- **Junk tokens can no longer stall a server that uses `NW_API_KEYS_FILE`.** Each unknown token cost a scrypt hash on the REST
  and MCP event loop or gRPC's dispatch thread. Registry entries take an optional `prefix` (the key's first 8 characters),
  and a token matching none is refused without hashing: **add it to every entry**, since one entry without it leaves every
  token to be hashed. Hashing now runs on its own two threads with at most 8 keys in progress; past that an unknown key gets
  `503` / `RESOURCE_EXHAUSTED`. JWTs are checked first, and only accepted keys are remembered. See
  [Tenancy](docs/architecture/tenancy.md#tenant-bound-api-keys).
- **A website can no longer reach a local playground by pointing its own name at your machine (DNS rebinding).** With the
  local playground mounted, the server answers only to `localhost`, IP addresses and the names in the new
  `NW_PLAYGROUND_ALLOWED_HOSTS`; any other `Host` gets `403` on every route, `/v1` and the connector routes included.
- **The config address guard now covers every `/v1` write.** Re-`POST`ing an existing config name, editing a disabled
  tenant's config, changing an `auth_schemes` token URL or a top-level `base_url`, and `POST /v1/config/init` could move a
  connector to a new address while keeping its saved secrets. They are now refused (`400`) unless the secrets are sent
  again. `config/init` also refuses to drop a config that has saved secrets (delete it first).
- **One tenant can no longer read, overwrite or delete another's saved secrets through look-alike names**
  (`acme`/`smtp_default` and `acme_smtp`/`default`, `acme-eu` and `acme_eu`, letter case). Saved secrets are now looked
  up by exact tenant, connector, config and key; deleting a config `default` no longer drops the secrets of `default_eu`.
  `/v1` refuses (`409`) a new config or secret name that spells the same `NW_…` variables as one in any tenant, and
  existing look-alikes no longer read that variable from the environment or secret backend (save the secret through
  `/v1`, or rename one). `OverlaySecretProvider` adds `set_scoped()` / `get_scoped()`.

### Added

- **The playground offers to allow a spec host the egress allowlist refused.** A Build a connector run whose spec URL host is not in
  `NW_REST_ALLOWED_HOSTS` now shows a warning with Yes / No instead of `gen-all failed`; Yes adds the host to `.env` (and to the
  running playground) and runs the build again.
- **`nw-connector-builder` repairs three spec defects that used to fail a build or drop operations** (Tier 1): `externalDocs`
  inside `info`, a response with no `description`, and a path parameter that is not in the URL. Each repair is listed under
  `repairs` in `report.json` (with `summary.repaired` and `summary.input_operations`), printed by the builder and `nw gen-all`,
  and shown on the playground's Build a connector and Build with AI screens. A spec the validator already accepts is not
  touched. The draft-4 and default repairs are listed there too.
- **`nw-connector-builder` also repairs guessed defects** (Tier 2), on by default and marked `tier: 2` with `(guess)` in the
  reason: a path parameter renamed to match its URL variable (`{companyNumber}` vs `company_number`), Swagger 1.2 `paramType` /
  `title`, `type: list`, an unknown parameter `type`, and unknown schema keywords (removed). The real Companies House spec
  generates 33 of 34 operations instead of 27. Regenerating such a spec adds actions, which can leave an `expose/<id>/` profile stale.
- **`node-wire-salesforce`** now has **150 actions**: the 8 lead and contact actions plus 142 for the REST API and Bulk API 2.0,
  written against API v68.0 (Winter '27). `api_version` can be set in `connectors.yaml` (default `v68.0`; it was a fixed `v58.0`).
  Four exposure profiles are in `expose/salesforce/`: `salesforce-readonly`, `salesforce-records`, `salesforce-leads-contacts`
  and `salesforce-bulk`. The playground shows a generic "Salesforce" card with every action (when the connector is enabled).
- **Tenants can be disabled.** `PUT /v1/tenants/{tenant_id}/enabled` (`{"enabled": false}`, needs `nw:platform:admin`)
  switches a tenant off without deleting it: its configs and secrets stay, but every connector call for it fails with the new
  `TENANT_DISABLED` code (`AUTH`; `403` on REST) on REST, gRPC and MCP. `GET /v1/tenants` adds a `disabled` list,
  `nw_list_tenants` leaves disabled tenants out and `nw_select_tenant` refuses them, and the list is saved in `tenants.yaml`
  (`disabled_tenants`). The runtime adds `ConnectorConfigStore.set_tenant_enabled()` / `is_tenant_enabled()` /
  `disabled_tenants()` and exports `TenantDisabledError`. The playground's Tenants screen switch now works, and the header's
  tenant switcher hides disabled tenants.
- **Playground Chat: a config per connector.** Chat settings shows a config picker for each connector that has more than one
  config for the header tenant. The choice applies to that chat only and is kept per tenant; a picked config that is later deleted
  falls back to the tenant's default. Each tool call shows the config it ran with. Adds playground database migration
  `007_chat_connector_configs`.
- **Playground circuits: JSONata expressions in transform fields.** A field can be a [JSONata](https://docs.jsonata.org/overview)
  expression over the run context (branching, fallbacks, filters, building objects), next to a value, a ctx path or a text
  template. Expressions run in a separate worker process that is stopped after about a second per expression, so a runaway one
  can't stall the playground. Transform steps now have an error output. New dependencies: `jsonata-python` (Apache-2.0) in the
  repository's development environment and `jsonata` (MIT) in the playground frontend.
- **Playground circuits: `ctx.error`.** When a step fails, the run context also holds the failure as `ctx.error`: `step` (the
  id of the step that failed) plus its `code`, `category`, `message`, and `vendor_code` or `trace_id` when present. One handler
  fed by several error outputs can report whichever step failed. References, text templates and expressions can all read it,
  the editor offers its paths only on steps an error output leads to, and a step anywhere else that reads it gets a warning
  (in the editor and in server-side validation). `ctx.steps.<id>.error` is unchanged. The `incident_to_webhook` and
  `external_patient_viewer` sample circuits now read `ctx.error`.
- **Playground circuits: LLM steps run a custom prompt.** The LLM step's Summarize and Extract fields actions are replaced by
  a prompt (with optional `{{ ctx… }}` placeholders) and **Reply as** Text (`output.text`) or JSON (`output.data`). The model gets
  the prompt and the run context and nothing else. The run context is treated as untrusted: secrets masked, hidden Unicode
  stripped, the context and placeholder values fenced as data the model must not take instructions from, and scanned for prompt
  injection (findings in `output.safety`). A reply with injected instructions, a script or a data-leaking link fails the step
  with the new `CONTENT_UNSAFE` code. Saved summarize and extract steps are converted to prompts when a circuit loads, and
  `output.summary` reads become `output.text`; the `active_patient_summary` sample circuit uses a prompt.
- **Playground circuits: size limits on saved circuits**, checked with a Pydantic schema: at most 200 steps, titles up to 120
  characters, prompts up to 8,000 and any other value up to 20,000. A save over a limit, or with a model id that could pass as a
  `claude` option, is refused.
- **Playground circuits: click to connect.** Clicking a step's dot draws a dashed line that follows the cursor until you click
  another step's dot; Escape or a click on empty canvas cancels it.

### Changed

- **Generated models no longer cap `maxItems` / `maxLength` at 100 000 or more** (it was only `2147483647`). A bound that large
  limits nothing, and the generated model tests build a value that long, which could hang or exhaust memory in the gate. The
  build report notes the fields affected. Regenerating a connector whose spec has such a bound drops that one `max_length`.
- **Breaking: `NW_API_KEYS_FILE` hashes are now scrypt.** Each entry's `hash` is `scrypt$` + 64 hex characters from
  `node_wire_runtime.caller_identity.hash_api_key(key)`; a plain SHA-256 hash fails startup naming the entry. Re-hash existing
  keys (the keys themselves do not change). The hash of each accepted key is remembered, so scrypt runs once per
  key. See [Tenancy](docs/architecture/tenancy.md#tenant-bound-api-keys).
- **`node-wire-fhir-cerner` is rebuilt with 129 actions** (was 5): every R4 read, search, create, update, patch and delete that Oracle's
  Millennium FHIR R4 documentation lists, the CCD, `$docref`, health cards, charge item and batch operations, and the group and patient
  bulk exports. The five original actions keep their names, inputs and Cerner rules (CodeSet 72, charset, authenticator, context period).
  Search results now also return `next_url`; reads and writes return the resource version as `etag`, and updates, patches and deletes take
  it as `if_match`. Errors follow the same policy as `fhir_epic`: a 5xx other than a retried gateway error on a read is the fatal
  `CERNER_SERVER_ERROR` (before it was `CERNER_HTTP_ERROR`, business), and a timeout after a write was sent is not retried. Cerner checks the
  scopes of the token request, so set `CERNER_SCOPES` for the resources you use. The package no longer depends on PyJWT or the httpx `http2`
  extra and requires `node-wire-runtime>=1.1.3`. Release it as a minor version. All 129 actions, writes included, are exposed on REST, gRPC
  and MCP until exposure profiles exist.
- **Salesforce is off by default in the shipped `config/connectors.yaml`** (`enabled: false`, `exposed_via: ["rest"]`), because it now
  includes password resets and bulk deletes. **Migration:** a deployment that used Salesforce over gRPC or MCP must set
  `enabled: true` and `exposed_via: ["rest", "grpc", "mcp"]` in its own `connectors.yaml`, and should set `NW_EXPOSE_PROFILE` (for example
  `salesforce-leads-contacts` for the original 8 actions) so it does not expose all 150. See `docs/salesforce_connector.md`.
- Salesforce actions answer 401 as an auth error, 429 as retryable, and retry 502, 503 and 504 only for `GET` and `DELETE`.
  A 503 on a write such as `create_lead` is no longer retried (the write may already have run); before, any 5xx on the 8 original actions
  was retryable. Error messages carry only Salesforce's `errorCode` and `message` (at most 3, 200 characters each), never the raw body.
- Salesforce requests are sent as JSON (CSV for Bulk API data) instead of the OAuth provider's FHIR media types, which Salesforce refuses.
- The package now requires `node-wire-runtime>=1.1.3`. Because it adds many actions and changes defaults, release it as a minor version.
- `node-wire-fhir-epic` is rebuilt for Epic on FHIR R4 (November 2026): 137 actions, up from five. The five keep their names and
  inputs. New: read and search for 55 more resource types (every Epic R4 search parameter is a field), create and update (the FHIR
  resource as JSON, nine creates and seven updates), `patient_match`, `patient_summary`, `value_set_expand`, the group bulk
  export calls and `fetch_next_page`. Errors now follow the runtime taxonomy (429 and gateway errors on reads retry, 401 and 403 are
  auth errors) and a create or bulk kick-off that timed out after it was sent is not retried. The connector sets the `httpx`
  logger to WARNING so request URLs (patient ids and names) are not logged. `search_patients` takes at most 50 ids. The package no
  longer depends on `PyJWT` (the runtime signs the token) and needs `node-wire-runtime>=1.1.3`. DSTU2 and STU3 are not covered.
- `node-wire-google-drive` is now generated from Google's Drive v3 API: 48 actions (plus the hand-written upload) named `drive_<resource>_<method>` (for example
  `drive_files_list`; they replace `files.list`, `files.get`, `files.create`, `files.update`, `files.delete`, `permissions.create` and
  `files.upload`). `drive_files_upload` (hand-written, up to 5 MB, `content` or `content_base64`) replaces `files.upload`; `drive_files_create` and `drive_files_update` take `name`, `mime_type`, `description` and `parents`, and `trashed: true` on update is the old soft delete. Shared drives stay on by default. **Not supported:** downloading content, replacing the content of an existing file, and uploads over 5 MB. `drive_files_get` cannot return content and binary responses are not returned.
- The generated Google Drive connector accepts a service-account key again, besides an access token. In `connectors.yaml`, set
  `auth: {provider: service_account, sa_json_secret: GOOGLE_DRIVE_SA_JSON}` (the shipped config does); the runtime now allows
  `GOOGLE_DRIVE_SA_JSON` as a declared Google Drive secret. For a REST connector `ServiceAccountAuthProvider(bearer_header=True)`
  returns `Authorization: Bearer <access token>`, fetched from Google and refreshed when it expires; the default (no headers, for
  SDK connectors) is unchanged.
- **Playground circuit steps are named by their titles.** Titles are required and unique within a circuit, and a step's id is its
  title in snake_case (`ctx.steps.fetch_users`), replacing numbered ids such as `http_generic_2`. Renaming a step rewrites every
  input, template and condition that reads it. Circuits saved before get titles from their step ids when loaded. Four steps in the
  sample circuits changed id: `compose` is `compose_incident`, `doc_query` is `document_query`, `chart` is `assemble_chart` and
  `check_active` is `patient_active`.
- **Playground Build page: Python wheels and the standalone MCP server are off by default.** The playground serves connectors over
  its own in-process MCP server, so they are needed only to deploy a connector on its own (Docker or ToolHive). The option is now
  labelled "Standalone MCP server (for Docker/ToolHive)"; to add one later, run `uv run nw gen-mcp --connector-id <id>`.
- **The playground loads faster** and scores 100 in Lighthouse on every page. Nothing moves while a page loads: the tenant
  switcher renders straight away, and the fonts are preloaded with size-matched fallbacks. The first-paint CSS is inlined and the
  home artwork is an inline SVG. The AI models dialog and the header's tenant picker load their code when first used.
- **Playground circuits: the last run shows on the canvas automatically.** After a run finishes, its results stay on the
  canvas while the circuit still matches what ran; changing a step, a line or the run inputs hides them (moving steps doesn't).
  The **Show on canvas** switch is removed; picking a run in **Showing**, or selecting the run status in the top bar, still
  shows that run until the next change.
- **Playground circuits: transform field placeholders are examples built from the step's own ctx paths**, so an empty
  Expression field shows valid JSONata for that step (for example `ctx.error.step & " failed: " & ctx.error.message` after an
  error output). The playground README has a new run context reference and expression examples.

### Removed

- The playground's hand-coded Stripe, Slack and Salesforce panels, their `/scenarios/stripe-*`, `/scenarios/slack-messaging` and
  `/scenarios/salesforce-*` routes, and their Playwright tests (`tests/playground/stripe/`, `slack/` and `salesforce/`). Each connector now
  shows as the generic playground card with all of its actions: Stripe 650 (the old panel reached 5), Salesforce 150 (it reached 8). The
  Slack card is the 174-action `slack_api` connector, shown as "Slack"; the older 3-action `slack` connector has no playground card. The
  HTTP Connector keeps its IT-ops panel.
- The playground's hand-coded "Google Drive & IAM Vault" panel, its `POST /scenarios/gdrive-archival` route and its Playwright tests
  (`tests/playground/gdrive/`). Google Drive now shows as the generic playground card, with every action of the connector.

### Fixed

- **Playground circuits: switching an empty transform field to Expression leaves it empty.** It used to fill in `""` (an empty
  JSONata string), which hid the example placeholder.
- **Playground circuits: a step's top dot is fully clickable.** The step card covered the bottom half of the dot, so only
  its top few pixels took a click.

## [1.1.2] - 2026-11-06

### Added

- **`node-wire-github`** connector package, generated from GitHub's REST OpenAPI spec with
  `nw-connector-builder` (1,239 actions). It is built by `scripts/build-packages.sh` and configured in
  `config/connectors.yaml` and `sample.env`.
- The playground adds a card and a generic form for every REST-exposed connector that has no
  hand-coded panel, listed by `GET /playground/connectors`. A connector built with `nw gen-all`
  appears after a server restart. In multitenancy mode the tenant header, config name and Add
  config dialog work for these connectors (`ConnectorFactory.config_template()`).
- Action exposure profiles: `NW_EXPOSE_PROFILE` serves only the actions listed in
  `expose/<connector_id>/<profile>.yaml` on REST, gRPC, MCP and stacklok servers. Hidden actions
  are left out of listings and refused by `invoke()` with the new `ACTION_NOT_EXPOSED` error
  (`BUSINESS`). Startup fails on an unknown profile or action; `NW_EXPOSE_STRICT_VERSION=true`
  also refuses a profile written for another connector version. See `docs/exposure.md`.
- `nw expose new | resolve [--check] | search` to author profiles from selectors (`method:`,
  `path:`, `name:`, `tag:`; `*` stays within a path segment, `**` crosses them). A select or
  exclude that matches nothing is an error. Search only helps find names; it is never stored. `nw gen-all` re-resolves them, `nw gen-mcp` and
  `nw docker-build` refuse stale ones, and generated images carry `expose/`.
- `@nw_action` accepts `http_method`, `http_path` and `tags`, and `nw gen-all` writes them from the
  spec. The GitHub connector's 1,239 actions now carry them.
- `node_wire_runtime.tool_search` holds the BM25 index (re-exported from
  `bindings.mcp_server.tool_search`).

### Changed

- `bindings.invoke.invoke()` takes a required `exposure=` argument
  (`ActionExposure.unrestricted()` keeps today's behaviour).
- The root Docker image includes the GitHub connector.
- The playground action picker is a searchable dropdown showing each action's HTTP method, and the
  GitHub token field lets you pick a personal access token or an OAuth token.

### Fixed

- `nw-connector-builder` no longer emits a redundant `pass` in generated schema models, which
  raised CodeQL `py/unnecessary-pass` alerts.
- `pyasn1` upgraded to 0.6.5 and GitHub Actions upgraded to resolve Dependabot security alerts.

## [1.1.1] - 2026-10-28

### Fixed

- Code-scanning alerts in the connector builder, stacklok builder, runtime error and REST modules,
  and the ToolHive request handler.
- Dependency lockfiles and GitHub Actions upgraded to resolve Dependabot security alerts.

## [1.1.0] - 2026-10-22

### Added

- **`nw` CLI** (`nw-cli`): one command for the OpenAPI → connector → wheel → MCP server → Docker
  pipeline (`nw gen-all`), with standalone `gen-whl`, `gen-mcp` and `docker-build` stages. See
  `docs/nw-cli.md`.
- **`nw-connector-builder`**: generates a connector package from an OpenAPI 3.0–3.2 or Swagger 2.0
  spec, with flat tool arguments, the spec's descriptions, schema constraints enforced on input, and
  a promotion gate for review. Operations the builder can't handle are dropped and reported instead
  of failing the build. Field-by-field support is in `docs/cli/openapi-coverage.md`.
- **`nw-mcp-builder`**: generates a standalone MCP server project from a connector.
- **`nw gen-stacklok`**: builds a [stacklok mcp-builder](https://github.com/stacklok/mcp-builder)
  server from an `mcp-scope.yaml` on the node-wire runtime, with tenants routed by ToolHive
  `MCPRemoteProxy`. See `docs/stacklok-mcp-servers.md`.
- **Multi-tenancy** across REST, gRPC, MCP and the playground: per-tenant configuration and secrets,
  tenant selection, and credential isolation for every connector.
- **MCP tool-search mode** (`NW_MCP_TOOL_MODE=search`): replaces the full `tools/list` with
  `nw_search_tools` and `nw_call_tool` for large connectors.
- **`node-wire-runtime` 1.1.0**: `headers:` in `connectors.yaml` for fixed request headers, refresh
  token rotation for `oauth2`, `envelope_ok_field` for APIs that answer `200 OK` with
  `{"ok": false}`, `apikey_query` auth, OpenTelemetry metrics and audit events, and
  `host_logging` for MCP hosts.
- **`node-wire-connectors`** meta-package: installs the runtime and every public connector.
- Playground LLM provider switching (OpenAI, Groq, Anthropic, Gemini), a Grafana **Connector Calls &
  Logs** dashboard, a REST `/ready` endpoint, and a published documentation site.

### Changed

- **Every package is a pure-Python `py3-none-any` wheel** instead of Cython-compiled per-platform
  wheels, and Python 3.11–3.13 is supported across the repository
  ([ADR 0003](docs/adr/0003-python-3-11-to-3-13.md)).
- **One error taxonomy on every surface** (`docs/errors.md`). MCP failures are `isError: true` with
  a code, REST refusals return the error envelope, and a missing secret is `SECRET_NOT_FOUND` /
  `TENANT_SECRET_NOT_FOUND`. **Clients matching the old codes must update.**
- **REST wire encoding**: booleans are sent as `true` / `false`, form values as JSON, and text/XML
  bodies as text. Generated packages require `node-wire-runtime>=1.1.0`.
- **Circuit breaker** counts only upstream-health failures, once per invocation, and thresholds are
  configurable per connector (`NW_BREAKER_<CONNECTOR_ID>_FAIL_MAX` / `_RESET_TIMEOUT`).
- The generic HTTP connector publishes as `node-wire-http`.

### Security

- **The playground is opt-in.** **Upgrade note:** set `NW_REST_PLAYGROUND_ENABLED=true` (and
  `NW_REST_AUTH_DISABLED=true`) to use it locally.
- **The `/v1` config and secret admin API requires scopes** (`nw:config:read`, `nw:config:write`,
  `nw:secrets:write`, `nw:platform:admin`).
- **MCP streamable-HTTP is stateless** and resolves identity, tenant and upstream bearer per
  request; `GET /mcp` returns `405`.
- **Config documents can't send process secrets to a caller-chosen host.** **Upgrade note:** add
  overriding hosts to `NW_REST_ALLOWED_HOSTS`.
- **`NW_MCP_SCOPE_POLICY_DEFAULT` accepts only `allow` or `deny`**; any other value fails startup
  instead of silently becoming `allow`.
- Generated Dockerfiles use a digest-pinned base image, a non-root user and no secrets in the image.

### Fixed

- `ErrorMapper` no longer leaks one connector's error code into another connector's errors.
- A race on the MCP HTTP transport no longer lets concurrent requests read another tenant's session
  or configuration.
- `grpcio-tools` moved to the optional `grpc-codegen` extra, fixing Windows installs without a
  matching wheel.

## [1.0.0] - 2026-06-27

First stable release. The public API is now **frozen under Semantic Versioning** —
see [docs/versioning.md](docs/versioning.md) for the stability and deprecation
policy and [docs/public-api.md](docs/public-api.md) for the supported surface.

### Added

- Versioning, stability, and deprecation policy (`docs/versioning.md`).
- Public API reference enumerating the frozen surface (`docs/public-api.md`).
- `node_wire_runtime.__version__`.
- DCO sign-off enforcement, Dependabot, weekly secret scanning, and `SUPPORT` /
  `GOVERNANCE` docs.
- Automated GitHub Release workflow with version and changelog validation, SBOM
  generation, release manifest generation, and GitHub release artifact upload.
- Tag-based PyPI publish workflow with release prerequisite checks, wheel checksum
  artifacts, and Sigstore attestations.
- CI badges in `README.md` and cross-platform pytest coverage on Linux, macOS,
  and Windows for Python 3.11 and 3.12.
- Test-coverage gate (`fail_under`) and updated security-audit install guidance
  for monorepo connector packages.

### Changed

- Promoted from Beta to **Production/Stable**; all nine packages versioned `1.0.0`.
- Connectors now require `node-wire-runtime>=1.0.0`.
- REST API authentication is now scoped to `/connectors/*` only. The playground UI
  (`/playground/*`), scenario API (`/scenarios/*`), and OpenAPI docs (`/docs`,
  `/redoc`, `/openapi.json`) are publicly accessible without credentials, making
  demo and discovery workflows viable when auth is enabled.
- Release and packaging documentation now use the `1.0.0` release flow and
  versioned MCP image examples.

### Fixed

- Connector authentication misconfiguration (OAuth2, Google service account, SMTP) now reports
  clear, actionable errors naming the setting to fix instead of library exceptions.

## [0.1.0] - 2026-06-26

### Added

- Initial public release of the Node Wire platform: runtime, connectors, and bindings.
- Nine publishable Python packages: runtime plus eight connectors (HTTP generic, Google Drive, SMTP, Stripe, Epic FHIR, Cerner FHIR, Salesforce, Slack).
- REST, gRPC, and MCP entrypoints with authentication, scope policy, and observability hooks.
- Per-connector MCP Docker images and unified MCP server (`agents.mcp_entrypoint`).
- ToolHive agent scenario documentation and sample agent workflow.
- CI quality gates: Ruff, Mypy, pytest, Bandit, pip-audit, and REUSE compliance.
- Governance docs: contributing guide, security policy, code of conduct, privacy notes, and HIPAA considerations.

### Fixed

- gRPC protobuf stubs committed and importable for production startup.
- REST API no longer requires the optional `playground` package at import time.
- Dependency lockfile upgraded to resolve known CVEs in transitive packages.
- Packaging, publish workflow, and security scanning aligned on the nine-package surface.

[1.1.2]: https://github.com/AOT-Technologies/node-wire/releases/tag/v1.1.2
[1.1.1]: https://github.com/AOT-Technologies/node-wire/releases/tag/v1.1.1
[1.1.0]: https://github.com/AOT-Technologies/node-wire/releases/tag/v1.1.0
[1.0.0]: https://github.com/AOT-Technologies/node-wire/releases/tag/v1.0.0
[0.1.0]: https://github.com/AOT-Technologies/node-wire/releases/tag/v0.1.0
