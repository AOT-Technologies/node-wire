<!--
SPDX-FileCopyrightText: 2026 AOT Technologies
SPDX-License-Identifier: Apache-2.0
-->

# What the node-wire generator accepts

Condensed from the generator contract (`docs/cli/nw-connector-builder-scope.md`) and codegen
behaviour (`docs/cli/nw-connector-builder-codegen.md`) in the node-wire repository. Those pages
are authoritative; this is what matters when you draft a spec.

## Auth

- One connector-level default scheme: top-level `security`, else the most common scheme.
- `apiKey` in `header` or `query`, `http bearer`, `http basic`: supported (self-managed).
- Every `oauth2` flow and `openIdConnect` become a **host-supplied bearer**: the connector sends
  `<ID>_ACCESS_TOKEN` as `Authorization: Bearer …` and never fetches or refreshes tokens. Declare
  the oauth2 scheme honestly; don't invent a token endpoint flow.
- Not supported (operations using only these are soft-dropped): mutualTLS, cookie API keys, two
  schemes that both need `Authorization`.
- Operations needing a different presentable scheme get their own named scheme automatically.

## Spec

- OpenAPI 3.0/3.1 (Swagger 2.0 also accepted), self-contained: **no remote `$ref`s**.
- Only the first `servers` entry is used (per operation too).
- Webhooks/callbacks are ignored.
- Every HTTP method, every parameter style. JSON/form/multipart object bodies become one argument
  per property; other media become one string argument.
- Responses: lowest 2xx, else `2XX`, else `default`. Non-object or ambiguous responses fall back to
  permissive typing (fine, but a modelled object schema is better).
- Recursive schemas are fine.

## Not generated

- No auto-pagination: actions return one page. Model the page parameters (`cursor`, `page`,
  `limit`) as plain query parameters.
- No rate-limit metadata from the spec.

## Soft-drop vs. failure

An operation the generator can't handle is skipped and listed in `report.json`; the build
continues. The build fails only when **no** usable operation is left. The gate then imports the
generated package and runs its generated offline tests: `report.json` → `gate.ok`.
