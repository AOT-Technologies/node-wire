<!--
SPDX-FileCopyrightText: 2026 AOT Technologies
SPDX-License-Identifier: Apache-2.0
-->

# Drafting `draft-openapi.yaml`

- `openapi: 3.0.3`, `info.title` = the API's name, `info.version` = the API version or `1.0.0`.
- `servers`: exactly one HTTPS URL (the generator and runtime refuse plain HTTP at call time).
- `operationId`: snake_case, verb first, unique: `list_orders`, `get_order`, `create_order`,
  `update_order`, `delete_order`. These become the connector's action names.
- `summary`: one short sentence per operation; `description` only when it adds something.
- `tags`: group operations by resource (`orders`, `customers`); exposure profiles can select by tag.
- Parameters: declare every path parameter; query parameters with `schema.type`; mark required
  ones `required: true`.
- Bodies: `application/json` with an object schema built from the samples (`type`, `properties`,
  `required`). Use `components/schemas` for shapes reused across operations.
- Responses: a `200`/`201` with a JSON schema from the samples; add `default` with the API's
  error shape when the resources show one.
- Security: one `components/securitySchemes` entry for the default scheme + top-level `security`.
- Examples: allowed, but never with real credentials or personal data (use `<redacted>`).
- Leave out what you can't describe from the resources; list it under **Left out** in
  `build-summary.md`.

## Sources, by reliability

1. HAR files and request/response samples: real traffic, trust their shapes.
2. Postman collections: real requests; response shapes only when examples are saved.
3. PDFs and docs pages: descriptive, may be outdated; prefer samples when they disagree, and say so.
