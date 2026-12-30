<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Playground

A local web app for trying node-wire from a checkout. Set up connector configs per tenant, test a
connection, call any action, chat with a model that uses the connectors as tools, wire actions into
circuits and run them, and build new connectors from an OpenAPI spec or with Claude Code.

The playground runs from a checkout and never commits anything. It isn't in any wheel. To run it
for a team, the deployed image adds sign-in, a mounted master key and drops the features that only
work on your own machine: see [docker/playground/README.md](../docker/playground/README.md).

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
- **Tenants**: list, search, create, enable or disable, and delete tenants. A disabled tenant keeps
  its configs, but its connector calls are refused and the header's tenant switcher doesn't offer
  it; disabling the current tenant switches the header to another one. Rename is shown but disabled
  until a later release.
- **Chat**: a model calls the connectors set up for the header tenant as tools.
- **Circuits**, the circuit editor (called wire-kit in the UI) and the run view.
- **Build a connector** and **Build with AI**.
- **Kit**: the component catalogue.

The tenant switcher in the header drives every screen.

### AI models

Every agent in the playground (Chat, circuit LLM steps and Build with AI) picks its model from
one shared list, managed in **AI models** (the button in the header, or the last row of any model
picker). The playground does not read provider keys from `.env`.

To add a provider, follow these steps:

1. Select **AI models**, then **Add provider**.
2. Pick the service: Anthropic, OpenAI (or an OpenAI-compatible gateway), Groq, OpenRouter,
   NVIDIA, or Ollama.
3. Name it (lowercase, for example `anthropic-team`; the name can't change later), enter the API
   key (Ollama needs none) and, for OpenAI-compatible gateways or Ollama, the URL if it isn't the
   default.
4. Select **Test and save provider**. The server asks the service for its model list with those
   credentials and saves the provider only if that works.

Then, in the provider's page, turn on the models the pickers should offer (a short list starts all
on; a long one starts with a few recommended models), or add a model id the service didn't list.
**Test connection** re-reads the list; **Edit** replaces the credentials; **Remove provider**
deletes it and its key. The header button shows a dot when a provider failed its last test or has
no model turned on.

**Claude** can be connected two ways, and you can set up both. In **Add provider**, select
**Claude**, then choose how to connect:

- **API key**: an Anthropic API key, saved like any other provider (encrypted). Its models work in
  Chat, circuit LLM steps and Build with AI.
- **Claude Code CLI**: the `claude` CLI on the machine that runs the playground, with the account
  signed in there; no key is stored. Its models work in circuit LLM steps and Build with AI (Chat
  needs an API key, because it calls connector tools through the provider's API). To connect it,
  sign in once on that machine (run `claude` and use `/login`), then select **Test connection** on
  its page; the test sends one short prompt with Claude Haiku and no tools. On the same page, turn
  the Claude models on or off, or add a full model id (for example `claude-opus-4-1`) to pin a
  version. The playground finds the CLI as `claude` on `PATH`, or at `NW_CLAUDE_BIN`.

Claude Code then stays at the top of AI models, under **CLI on this server**.

Model ids are `local/<provider>/<model>` for provider models and `claude/<model>` for Claude Code
(`opus`, `sonnet`, `haiku` or a full model id). What each picker lists:

| Where | Lists |
| --- | --- |
| Chat | Provider models only (the chat agent calls tools through the provider) |
| Circuit LLM step | Claude Code models and provider models |
| Build with AI | Claude Code models, and the models of Anthropic providers (Claude Code then runs with that provider's API key) |

A picker whose model was turned off (in a provider or in Claude Code), or whose provider was
removed, says so and asks for another model; the server refuses to run it.

The API key is encrypted (AES-256-GCM, bound to its provider) with a subkey of the playground's
master key before it is stored in the playground database, and the API never returns it (only its
last four characters). Locally, the master key is generated once in `~/.node-wire/playground/master.key`
(`NW_PLAYGROUND_SECRETS_DIR` overrides the folder, `NW_PLAYGROUND_MASTER_KEY_FILE` the file). Keys saved
by an earlier playground are re-encrypted at the next start. A deployed playground needs the master
key as a mounted secret file. A custom endpoint must be a public host. For Ollama, a non-public URL is
allowed only for the local default or the server's `OLLAMA_BASE_URL`.

### Chat

A chat uses the model picked in Chat settings (the settings chip in the message box).

Chat settings also lists the connectors the agent can use, each with an on/off switch. A connector
whose configs haven't passed a connection test says so (failed, or not tested yet) and links to its
page with **Configure**. A connector with more than one config for the header tenant gets a config
picker. It uses the tenant's default config unless you pick another. The choice applies to that chat
only. It is kept per tenant, so switching tenants never carries a config name across. If the picked
config is deleted, calls fall back to the tenant's default. The agent can't choose a tenant or
config itself, and every tool call in the thread shows the config it ran with.

Tools run through node-wire's MCP server in-process. Set `TOOLHIVE_MCP_URL` to go through the
ToolHive proxy instead; if the proxy is unreachable you get an error, not a silent fallback. Write
actions run without an approval step. Attachments are text files only (`.txt`, `.md`, `.json`,
`.csv`, `.yaml`, up to 1 MB).

### Circuits

A circuit is a saved graph of steps: connector action, condition, transform, or LLM step. Circuits
are shared by all tenants; a run uses the header tenant and its configs. Five sample circuits ship
in `playground/templates/`.

- Every step has a title, unique within the circuit, and its title names its output: a step titled
  "Fetch users" writes to `ctx.steps.fetch_users.output`. Renaming a step updates every input,
  template and condition that reads it. The editor won't run a circuit while a title is missing
  or duplicated. A step saved without a title gets one from its step id when the circuit loads.
- To connect two steps, drag from a step's bottom dot to another step's top dot, or click one dot
  and then the other. After the first click, a dashed line follows the cursor. Press Escape or
  click empty canvas to cancel. To remove a line or a step, select it and press Delete.
- A transform step builds an object from named fields. Each field is **Text** or an
  **Expression**. [Transform fields](#transform-fields) shows how to write both.
- A connector step's config is **Tenant default** unless you pin one. Tenant default uses the
  default config of whichever tenant runs the circuit, so the circuit works for every tenant.
  A pinned config is looked up by name in the running tenant and warns when that tenant has no
  config with that name.
- A connector, LLM or transform step set to **Use error output** follows its error dot when it
  fails, and the run still succeeds (counted as a handled error). The steps after it read the
  failure from `ctx.error` (see [Run context](#run-context)). One handler can take several steps'
  error outputs and report whichever failed. Reading `ctx.error` in a step that no error output
  leads to is flagged in the editor.
- Retries happen only inside the runtime (retryable errors, up to 3 attempts). The engine adds none.
- The error view shows the node-wire error code, category, message and trace id. It never shows a
  traceback or a raw vendor response.
- An LLM step runs your prompt on the model picked in the step: Claude Code headless (`claude -p`)
  with your own Claude login, or a provider model from AI models (one completion). The model gets
  the prompt and the run context, and nothing else: no tools, files or settings. The prompt can
  name ctx paths, and `{{ ctx… }}` placeholders put a value into it. **Reply as** Text saves the
  reply in `output.text`; JSON parses it into `output.data`, and a reply that isn't JSON fails the
  step. The prompt and the run context go to that model's service. The Claude binary is `claude`
  on `PATH`, or `NW_CLAUDE_BIN`. Steps saved with the earlier Summarize or Extract fields actions
  are converted to prompts when the circuit loads.
- The LLM step treats the run context as untrusted, because it holds data from outside systems.
  Secret-looking values are masked. Hidden Unicode is stripped. The run context and every value a
  placeholder fills in are fenced as data that the model is told never to take instructions from,
  and both are scanned for prompt injection. Findings are listed in the step's `output.safety`.
  The reply is scanned too: injected instructions, a script, an event handler or a data-leaking
  link in it fails the step with `CONTENT_UNSAFE`, which an error output can handle. The run
  context sent is limited to 200,000 characters and the reply to 100,000.
- The other steps never run their data as code. Placeholders are filled in one pass, so a value
  that looks like `{{ ctx… }}` or a JSONata expression stays text. Expressions run in a separate
  worker process with a time, memory and output limit. Conditions use a fixed list of operators.
  The editor shows every output as text. A circuit holds at most 200 steps, with titles up to
  120 characters, prompts up to 8,000 and any other value up to 20,000; saves over these are
  refused.
- While a run is in progress, the canvas shows each step's state. When the run finishes, its
  results stay on the canvas for as long as the circuit still matches what ran. Changing a step,
  a line or the run inputs hides them and brings back the editor's warnings; moving steps doesn't.
  To see a run anyway, pick it in **Showing** in the run panel or select the run status in the
  top bar; it stays on the canvas until your next change.

#### Run context

Every step reads earlier results from the run context, `ctx`. The **{ }** button next to a field
lists the paths that step can read. The run context holds the following:

| Path | Holds |
|---|---|
| `ctx.tenant` | The tenant the run uses |
| `ctx.trigger.<key>` | A run input, entered when the run starts |
| `ctx.steps.<id>.output` | A finished step's output |
| `ctx.steps.<id>.status` | `ok`, `failed` or `skipped` |
| `ctx.steps.<id>.result` | A condition's result, `true` or `false` |
| `ctx.steps.<id>.error` | A failed step's error: `code`, `category`, `message`, and `vendor_code` or `trace_id` when there is one |
| `ctx.error` | The latest failure: `step` (the id of the step that failed) plus that step's error fields |

Read `ctx.error` in the steps an error output leads to; anywhere else the editor flags it,
because no failure is guaranteed to have happened there. `<id>` is the step id, the snake_case
form of the step's title.

#### Transform fields

A **Text** field is a string with `{{ … }}` placeholders, each holding one ctx path:

```text
Step {{ ctx.error.step }} failed: {{ ctx.error.message }}
```

An **Expression** field is [JSONata](https://docs.jsonata.org/overview) over the run context. It
reads ctx paths directly, without `{{ }}`. Strings take double quotes, `&` joins them, and
`condition ? a : b` picks a value. Some examples, one per line:

```text
ctx.trigger.sev = "high" ? "#oncall" : "#alerts"
$count(ctx.steps.fetch_users.output.items) > 0 ? "found" : "none"
[ctx.steps.fetch_users.output.items[active].email]
$exists(ctx.trigger.note) ? ctx.trigger.note : "default"
ctx.error.step & " failed: " & ctx.error.message
```

An empty field shows an example like these, built from the paths that step can read, and an empty
Expression field lists these format rules under it. The editor checks an expression as you type
and marks it when it doesn't parse.

Switching a field's kind converts it where the result stays the same (a ctx path, a plain string,
or text with placeholders). Expressions run on the server in a separate worker process. The
worker is stopped after about a second per expression, so an infinite loop or a pathological
regex can't stall the playground. A failing expression fails the step, or follows its error
output.

### Build a connector

Building a connector runs four stages, in order:

1. **Generate** runs `nw gen-all` on an uploaded spec, or passes a spec URL straight to it.
   `nw gen-all` downloads the URL and any files a split spec refers to (see
   [nw CLI](../docs/cli/nw-cli.md#nw-gen-all)). Config wiring is always on. **Advanced** holds the
   other build options and the exact command. The wheels and the standalone MCP server (MCP
   host) are both off by default: the playground serves connectors over its own in-process MCP
   server, so you only need them to deploy the connector on its own (Docker/ToolHive). The
   standalone server needs the wheels, so ticking it builds them too. To add one later, run
   `uv run nw gen-mcp --connector-id <id>`. When the spec URL's host is not in
   `NW_REST_ALLOWED_HOSTS`, the run stops with a warning that offers to add the host to `.env` and
   run again; nothing is written until you click Yes.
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

### Export and import a connector

**Export** on a connector's page saves it as one `.zip`; **Import** on the Connectors page adds one: choose the file, check what
it holds, import, then add a config with your own secrets. What the file holds and what gets refused:
[`nw export` and `nw import`](../docs/cli/nw-cli.md#nw-export-and-nw-import). **Undo import** puts everything back; the connector
stays loaded until the next restart. Importing runs the sender's code, so only import files from people you trust. Deployed, both
need an admin.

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
