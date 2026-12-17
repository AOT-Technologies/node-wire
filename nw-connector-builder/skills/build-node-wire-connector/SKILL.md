---
name: build-node-wire-connector
description: Build a node-wire connector from API resources that aren't an OpenAPI spec (Postman collections, request/response samples, HAR files, PDFs, saved docs pages). Review the resources and ask at most 4 questions, then draft an OpenAPI document the node-wire generator accepts, self-checking it with a check-only generator run. Use when someone wants a node-wire connector for an API that has no usable OpenAPI spec. Node-wire connectors only; not for MCP scoping (use ai-scoping for that).
argument-hint: <work-folder with resources/>
---

<!--
SPDX-FileCopyrightText: 2026 AOT Technologies
SPDX-License-Identifier: Apache-2.0
-->

# Build a node-wire connector

You turn loose API material into `draft-openapi.yaml`: an OpenAPI 3.0 document the
node-wire generator (`nw-connector-builder`) turns into a working connector. You never write
connector code yourself; the generator does that from your spec.

## Work folder contract

Everything happens in the current folder (the work folder). Read and write only inside it.

In:
- `resources/`: the user's material. Postman v2.x collections (`.json`), request/response samples
  (`.json .txt .http`), HAR files, PDFs, and docs pages the server saved as text (`link-NN.txt`,
  first line `Source: <url>`).
- `notes.md`: notes from the user for you.
- In Build mode, the answers to your review questions arrive in the prompt.

Out:
- **Review mode** → `review.json` (contract below). Nothing else.
- **Build mode** → `draft-openapi.yaml` and `build-summary.md`.
- On failure, end your reply with one line `FAILED: <reason>`; otherwise end with `DONE`.

The only command you may run is `./check-spec`: a check-only generator run on
`draft-openapi.yaml` (codegen + gate into `./scratch`, nothing goes into any repository). It writes
`report.json`. You have no web access and no other shell: everything you know comes from
`resources/`, `notes.md` and the prompt.

## Review mode

1. Read every file in `resources/`. Note what each one tells you (base URL, auth, endpoints,
   request and response shapes, errors, pagination).
2. Judge coverage per area: `auth`, `endpoints`, `schemas`, `errors`, `pagination`, each as
   `good`, `partial` or `missing` with a one-line note.
3. Ask **at most 4 questions**, only ones whose answer changes the spec (most often: which auth
   scheme, which base URL, which endpoints to include, whether to leave out destructive ones).
   Each question has a reason, exactly 2 options, and allows a free answer.
4. Write `review.json`:

```json
{
  "summary": "One paragraph: what the API is and what you found.",
  "resources": [
    {"name": "collection.json", "findings": ["24 requests across 5 folders", "Bearer auth on every request"]}
  ],
  "coverage": [
    {"area": "auth", "level": "good", "note": "Bearer token in every request"}
  ],
  "questions": [
    {"id": "auth", "question": "Which credential should the connector send?",
     "reason": "The samples show both an API key header and a bearer token.",
     "options": [{"value": "bearer", "label": "Bearer token"}, {"value": "api_key", "label": "X-API-Key header"}],
     "allow_free": true}
  ]
}
```

`resources[].name` must match the file names in `resources/`. Don't draft the spec in Review mode.

## Build mode

1. Apply the answers. "Let the agent decide the rest" means: decide unanswered questions
   yourself and record each decision in `build-summary.md`.
2. Write `draft-openapi.yaml` (OpenAPI 3.0.3) following [references/spec-rules.md](references/spec-rules.md):
   one `servers` entry, one `operationId` per operation (snake_case, verb first:
   `list_orders`, `get_order`, `create_order`), request bodies and 2xx responses with schemas
   taken from the samples, the auth scheme as a `securityScheme`.
3. Run `./check-spec`. Read `report.json`: `gate.ok` must be true. If it isn't, or operations
   were soft-dropped, fix the spec and run it again. Stop after 5 attempts with `FAILED: <reason>`.
   Entries under `repairs` are fixes the generator made itself: don't hand-edit those spots or treat
   them as failures.
4. Write `build-summary.md`: what the connector covers, the auth it expects (the secret name from
   `report.json`), decisions you made, and a **Left out** section listing every operation you
   didn't include or were asked to remove, with the reason.

Later prompts may ask you to **leave out** or **restore** actions, or to **fix failed checks**.
Edit `draft-openapi.yaml` accordingly (remove or re-add the operations), run `./check-spec`
again, and update `build-summary.md`.

## Rules

- node-wire connectors only. Don't produce `mcp-scope.yaml` or any MCP server material.
- No credentials anywhere: never put tokens, keys or passwords from the samples into the spec,
  its examples or the summary. Replace them with `<redacted>`.
- Prefer leaving an operation out (and saying why in **Left out**) over guessing its shape.
- The generator's limits are in [references/generator.md](references/generator.md). Read it
  before deciding how to express auth, bodies or pagination.
