<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Playground

A local web app for trying node-wire from a checkout. Set up connector configs per tenant, test a
connection, call any action, chat with a model that uses the connectors as tools, wire actions into
circuits and run them, and build new connectors from an OpenAPI spec or with Claude Code.

The playground is checkout-only. It is not in any wheel or image, and it never commits anything.

![The circuit editor with the step palette, a sample circuit on the canvas and the inspector](../docs/images/playground-circuit-editor.png)

The home page, the connector list and the component kit:

| Home | Connectors | Component kit |
|---|---|---|
| ![Home page with the hero and three getting-started cards](../docs/images/playground-home.png) | ![Connector list with status, category filter and search](../docs/images/playground-connectors.png) | ![Component kit showing tokens and components in both themes](../docs/images/playground-kit.png) |

Screenshots are regenerated from `scripts/doc-screenshots/screenshots.json` (the `playground-*` shots,
against `uv run nw playground` on port 8000).

## Start it

From the repository root, after the dev install (`uv sync --frozen --extra agents --dev`):

```bash
corepack enable          # once: provides pnpm
uv run nw playground
```

You need Node 22 or newer and pnpm. The first start builds the frontend in `playground/web` into
`playground/dist`. Later starts rebuild only when `playground/web` changed (the hash is kept in
`playground/dist/.build-hash`). `dist/` and `node_modules/` are gitignored.

The server binds `127.0.0.1`, on port 8000 or the next free one, prints the URL and opens your
browser. It takes these flags:

| Flag | Effect |
|---|---|
| `--port N` | Try port `N` first, then the next free one |
| `--no-open` | Don't open the browser |
| `--kit` | Open the component catalogue (`/playground/kit`) |
| `--dev` | Run Vite with hot reload next to a server that reloads on changes in `src/` and `playground/` |
| `--rebuild` | Build the frontend even when it looks unchanged |
| `--allow-with-auth` | Start even though REST auth is configured (see the following paragraph) |

`nw playground` reads `.env` (it never overrides variables already set) and refuses to start when
REST auth is configured (`NW_REST_API_KEY` or `NW_REST_JWT_SECRET`), because the playground's own
API has no auth. With `--allow-with-auth` it starts, and `/playground/*` is public on that server;
the other routes keep their auth.

`uv run node-wire` with `NW_REST_PLAYGROUND_ENABLED=true` also mounts the playground (for example in
Docker from a checkout). The same auth rule applies, with `NW_REST_PLAYGROUND_ALLOW_WITH_AUTH=true`
as the override. The frontend must already be built.

## Routes

The playground adds these routes to the REST server:

| Path | What it serves |
|---|---|
| `/playground/` | The UI (in-app links fall back to `index.html`) |
| `/playground/assets/*` | Built frontend assets |
| `/playground/api/*` | The playground's API. Writes must come from the same origin |

Tenants, configs and secrets go through node-wire's own `/v1` routes and stores, not the playground
database.

## Screens

- **Home**: the three steps (set up connectors, try them in Chat, build and run circuits).
- **Connectors** and **Connector detail**: the Configuration tab creates configs for the header
  tenant and runs **Test connection**. The Docs tab shows the README and every action, each with a
  **Try it** form.
- **Tenants**: list, search, create and delete tenants. Rename and enable/disable are shown but
  disabled until a later release.
- **Chat**: a model calls the connectors set up for the header tenant as tools.
- **Circuits**, the circuit editor (called wire-kit in the UI) and the run view.
- **Build a connector** and **Build with AI**.
- **Kit**: the component catalogue.

The tenant switcher in the header drives every screen.

### Chat

Chat models come from model connections you add in Chat settings (the settings chip in the
message box). The playground does not read provider keys from `.env`.

To add a model connection, follow these steps:

1. Select **Add model**.
2. Pick the provider: Groq, OpenAI (or an OpenAI-compatible gateway), Anthropic, NVIDIA,
   OpenRouter, or Ollama.
3. Enter the API key (Ollama needs none) and, for OpenAI-compatible gateways, NVIDIA, OpenRouter
   or Ollama, the endpoint URL if it isn't the default.
4. Select **Discover models**. The server asks the provider for its model list with that key.
5. Select **Save**.

Then pick any model the connection listed, or type a model id it didn't list. Each connection can
refresh its model list, replace its key, or be removed.

The API key is encrypted with a key file in `~/.node-wire/playground` (`NW_PLAYGROUND_SECRETS_DIR`
overrides) before it is stored in the playground database, and the API never returns it. A custom
endpoint must be a public host. For Ollama, a non-public URL is allowed only for the local default
or the server's `OLLAMA_BASE_URL`.

Tools run through node-wire's MCP server in-process. Set `TOOLHIVE_MCP_URL` to go through the
ToolHive proxy instead; if the proxy is unreachable you get an error, not a silent fallback. Write
actions run without an approval step. Attachments are text files only (`.txt`, `.md`, `.json`,
`.csv`, `.yaml`, up to 1 MB).

### Circuits

A circuit is a saved graph of steps: connector action, condition, transform, or LLM step. Circuits
are shared by all tenants; a run uses the header tenant and its configs. Five sample circuits ship
in `playground/templates/`.

- Retries happen only inside the runtime (retryable errors, up to 3 attempts). The engine adds none.
- The error view shows the node-wire error code, category, message and trace id. It never shows a
  traceback or a raw vendor response.
- An LLM step runs Claude Code headless (`claude -p`, no tools) with your own Claude login. Its
  input text goes to Anthropic. The binary is `claude` on `PATH`, or `NW_CLAUDE_BIN`.

### Build a connector

1. **Generate** runs `nw gen-all` on an uploaded spec, or passes a spec URL straight to it.
   `nw gen-all` downloads the URL and any files a split spec refers to (see
   [nw CLI](../docs/cli/nw-cli.md#nw-gen-all)). Config wiring is always on. **Advanced** holds the
   other build options (the MCP host and wheels, both off by default; ticking the MCP host also
   builds the wheels it needs) and the exact command.
2. **Expose actions** serves either all actions or only those in a profile. A profile is built from
   include and exclude rules (with a match count per rule and a live preview) and saved with
   `nw expose new` (see [Action exposure](../docs/exposure.md)). When the spec has `DELETE`
   actions, `method:DELETE` starts as an exclude rule.
3. **Test** runs credential-free checks only: the generator gate (import smoke and generated
   tests), a tenant without a config is refused, hidden actions are refused, and the HTTPS-only and
   SSRF guard. Live action calls, secret leaks, OAuth token requests, `429` and `503` handling are
   listed as not checked.
4. **Publish** hot-loads the connector into the running server. Its public REST routes and `/docs`
   entries appear after the next restart. **Discard** removes the generated package and reverts
   only the edits that build recorded.

### Build with AI

Claude Code drafts an OpenAPI spec from resources that aren't one (Postman collections, samples,
HAR files, PDFs, docs links), using the
[`build-node-wire-connector`](../nw-connector-builder/skills/build-node-wire-connector/SKILL.md)
skill. It works in a folder outside the repository (under the system temp folder), with no web,
shell or MCP access. It may run only the check-only generator
(`nw-connector-builder from-openapi --check-only --scratch-dir … --report-path …`). The real
`nw gen-all` runs only when you publish. Resources and notes are sent to Anthropic.

To use the skill directly in Claude Code, link it into `.claude/skills/` (the link is gitignored):

```bash
ln -s ../../nw-connector-builder/skills/build-node-wire-connector .claude/skills/build-node-wire-connector
```

No build flow uses sandbox or real credentials.

## Data

The playground keeps its own state in SQLite at `playground/.data/playground.db`, with build job
folders in `playground/.data/jobs/<id>/`. Set `NW_PLAYGROUND_DATA_DIR` to use another folder. Delete
the folder to reset the playground.

- Circuit runs: the latest 50 per circuit are kept (`NW_PLAYGROUND_KEEP_RUNS`).
- Finished build jobs: kept 30 days (`NW_PLAYGROUND_KEEP_JOB_DAYS`).
- Nothing secret is stored in SQLite; secret inputs are masked.

When no secret store is configured, `nw playground` uses the runtime's encrypted local secret file
in `~/.node-wire/playground` (`NW_PLAYGROUND_SECRETS_DIR` overrides), with a generated key beside
it. Every variable and its default is in [Configuration](../docs/configuration.md#playground).

## Layout

The `playground/` folder holds:

| Path | Contents |
|---|---|
| `web/` | The React frontend (Vite, React Flow, TanStack Router and Query) |
| `dist/` | The built frontend (generated, gitignored) |
| `api/` | The FastAPI routes, catalogue, chat loop, build jobs and SQLite data module |
| `engine/` | The circuit engine: pure Python over `ConnectorFactory` and `run()` |
| `migrations/` | Numbered SQL migrations for the playground database |
| `templates/` | Sample circuits (JSON) |
| `.data/` | Local state (generated, gitignored) |

## Tests

To run the playground's tests, use these commands:

```bash
pnpm --dir playground/web test                       # frontend unit tests (Vitest)
uv run pytest tests/test_playground_*.py --no-cov     # backend unit tests
uv run python -m playwright install chromium          # once
uv run pytest tests/playground --no-cov               # e2e journeys
```

The e2e journeys start a real `nw playground` server with a temporary data folder, a stub Claude
Code binary and a fake local model. They need Node 22 and pnpm for the frontend build, and no
credentials.
