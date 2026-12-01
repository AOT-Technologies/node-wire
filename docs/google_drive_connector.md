<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Google Drive connector

This document covers the Google Drive connector under `src/node_wire_google_drive`, in this order:

1. **[Google Drive service account setup](#google-drive-service-account-setup)** — Create a GCP service account, enable the Drive API, configure `.env`, share a folder, and verify connectivity.
2. **[Multi-tenancy](#multi-tenancy)** — Per-tenant Drive credentials and folders.
3. **[User OAuth](#upstream_bearer)** — Optional: per-user Drive access by relaying the caller's own bearer token, instead of the shared service account.
4. **[REST API reference](#rest-api-reference)** — All 50 operations (one REST route each), request/response shapes, and the platform error taxonomy.

For **MCP** (for example, ToolHive), tools are named `google_drive_<action>` from the connector manifest (for example, `google_drive_drive_files_list`). Legacy dotted names (`google_drive.drive_files_list`) still work on `tools/call` but are not what `tools/list` advertises. End-to-end agent setup is documented in [toolhive_agent_scenario.md](toolhive_agent_scenario.md).

---

## Google Drive service account setup

This guide walks you through creating a Google Cloud service account and connecting it to Node Wire. A service account is a special type of Google account used by applications (rather than humans) to authenticate with Google APIs.

**Time to complete:** ~10 minutes

### Prerequisites

- A Google account
- Access to [Google Cloud Console](https://console.cloud.google.com/)
- Node Wire installed and configured (see [Installation guide](installation.md))

### Step 1: Create or select a GCP project

1. Go to [Google Cloud Console](https://console.cloud.google.com/).
2. Click the project dropdown at the top of the page.
3. Click **New Project** (top right of the dialog).
4. Give it a name (for example, `node-wire`) and click **Create**.
5. Make sure the new project is selected in the dropdown before continuing.

If you already have a project, you can use it instead; make sure it's selected.

### Step 2: Enable the Google Drive API

The Drive API must be enabled before your service account can access Drive.

**Via the Console UI:**

1. In the left sidebar, go to **APIs & Services > Library**.
2. Search for `Google Drive API`.
3. Click on it, then click **Enable**.

**Via the `gcloud` CLI (alternative):**

```bash
gcloud config set project <your-project-id>
gcloud services enable drive.googleapis.com
```

Replace `<your-project-id>` with the ID of the project from step 1.

### Step 3: Create a service account

1. In the left sidebar, go to **IAM & Admin > Service Accounts**.
2. Click **+ Create Service Account** at the top.
3. Fill in the details:
   - **Service account name:** for example, `node-wire-drive-connector`
   - **Service account ID:** auto-filled (for example, `node-wire-drive-connector@your-project.iam.gserviceaccount.com`)
   - **Description:** for example, `Service account for Node Wire Drive access`
4. Click **Create and Continue**.
5. On the **Grant access** step: you can skip role assignment here (Drive access is controlled by folder sharing, not IAM roles). Click **Continue**.
6. Click **Done**.

### Step 4: Download the JSON key

The service account needs a key file so the platform can authenticate as it.

1. On the **Service Accounts** list page, find the account you created.
2. Click the three-dot menu (Actions) on the right → **Manage keys**.
3. Click **Add Key > Create new key**.
4. Select **JSON** and click **Create**.
5. Your browser downloads a `.json` file. **Keep this file safe** — it grants full access to anything the service account can access.

The file looks like the following excerpt; the downloaded file has a few more fields:

```json
{
  "type": "service_account",
  "project_id": "<your-project-id>",
  "private_key_id": "<private-key-id>",
  "private_key": "<private-key>",
  "client_email": "node-wire-drive-connector@<your-project-id>.iam.gserviceaccount.com",
  "client_id": "<client-id>",
  "auth_uri": "https://accounts.google.com/o/oauth2/auth",
  "token_uri": "https://oauth2.googleapis.com/token"
}
```

You don't edit these values: `<your-project-id>`, `<private-key-id>`, `<private-key>` (a PEM block), and `<client-id>` are filled in by Google Cloud.

### Step 5: Configure the connector

Move the downloaded JSON key file to a safe location on your machine (for example, `~/.secrets/google-drive-sa.json`).

Add the following to your `.env` file:

```env
# Absolute path to your downloaded service account JSON key file
GOOGLE_DRIVE_SA_JSON=/Users/you/.secrets/google-drive-sa.json
```

**For Windows (PowerShell) — alternative to editing `.env` directly:**

```powershell
# Read the service account JSON and set it as an environment variable
$saPath = "C:\path\to\service_account.json"  # Replace with your actual path
$env:GOOGLE_DRIVE_SA_JSON = Get-Content -Path $saPath -Raw
```

This sets the variable for the current PowerShell session. To persist it across sessions, use `[System.Environment]::SetEnvironmentVariable("GOOGLE_DRIVE_SA_JSON", (Get-Content -Path $saPath -Raw), "User")` or add the path to your `.env` file manually.

For ToolHive deployment, instead of a file path, paste the entire JSON content as a single-line string into the ToolHive secret named `GOOGLE_DRIVE_SA_JSON`. See [toolhive_agent_scenario.md](toolhive_agent_scenario.md).

### Step 6: Share a Google Drive folder with the service account

The service account starts with no access to any Drive files. You must explicitly share folders or files with it, the same way you share with any other Google user.

1. Open [Google Drive](https://drive.google.com/) in your browser.
2. Create a new folder (or use an existing one) the connector will work with.
3. Right-click the folder → **Share**.
4. In the **Add people and groups** field, paste the service account's email address. You can find it in the downloaded JSON file under `"client_email"`, or in the Cloud Console under IAM & Admin > Service Accounts.

   Example: `node-wire-drive-connector@your-project.iam.gserviceaccount.com`

5. Set the role to **Editor** (so the connector can create and change files).
6. Uncheck **Notify people** (the service account doesn't have an inbox).
7. Click **Share**.

### Step 7: Get the folder ID

Use the folder ID in queries, for example `'<folder id>' in parents`. The connector does not read `GOOGLE_DRIVE_FOLDER_ID` itself.

1. Open the shared folder in Google Drive.
2. Look at the URL in your browser. It looks like the following:
   ```text
   https://drive.google.com/drive/folders/1ABCdef_GHIjklMNOpqrSTUvwxYZ
   ```
3. The folder ID is the string after `/folders/` — in this example: `1ABCdef_GHIjklMNOpqrSTUvwxYZ`.

Add it to your `.env`:

```env
GOOGLE_DRIVE_FOLDER_ID=1ABCdef_GHIjklMNOpqrSTUvwxYZ
```

### Verification

Start the platform and test the connection with a quick file list:

```bash
# Start the REST API (local only: auth and scope policy relaxed)
NW_ALLOWED_CONNECTORS=google_drive NW_REST_AUTH_DISABLED=true \
NW_MCP_SCOPE_POLICY_DEFAULT=allow MODE=API uv run node-wire

# In another terminal, list files visible to the service account
curl -X POST http://localhost:8000/connectors/google_drive/drive_files_list \
  -H "Content-Type: application/json" \
  -d '{"pagesize": 5}'
```

A successful response includes `"success": true` and a `files` array under `data.raw`. The full response shape and optional fields are in the [REST API reference](#rest-api-reference).

You can also use the **Swagger UI** at `http://localhost:8000/docs` to test interactively.

**Content, compared with the earlier hand-written connector:** `drive_files_upload` (new, hand-written) uploads a file with its content in one multipart request, up to 5 MB, with `content` (text) or `content_base64` (binary). `drive_files_create` and `drive_files_update` take `name`, `mime_type`, `description` and `parents` as JSON (so they make folders, rename and move files), and `trashed: true` on update moves a file to the trash (what the old delete did; the generated `drive_files_delete` is permanent, and a service account that is only an Editor of a shared drive may be refused). Shared drives are on by default (`supportsAllDrives`, and `includeItemsFromAllDrives` on list), as before. **Still not supported:** downloading file content, replacing the content of an existing file, and uploads over 5 MB (resumable). `drive_files_export` does not return binary formats correctly.

### Common errors (setup)

| Error | Likely cause | Fix |
|---|---|---|
| `GDRIVE_AUTH` / `401` or `403` | Service account key file path is wrong, or the JSON is invalid | Double-check `GOOGLE_DRIVE_SA_JSON` points to the correct absolute path |
| `GDRIVE_AUTH` / `403` on a specific file | Service account doesn't have permission to that file/folder | Share the folder with the service account email |
| `GDRIVE_BUSINESS_RULE` / `404` | Folder ID is wrong | Check the URL in Drive and re-copy the folder ID |
| `ValueError`: "service account file not found" | `GOOGLE_DRIVE_SA_JSON` is not inline JSON and its path doesn't exist | Use an absolute path, not a relative one |

### Security notes

- **Never commit the JSON key file to version control.** Add it to `.gitignore`:
  ```gitignore
  *.json
  service-account*.json
  *-sa.json
  ```
- Store the key in a secrets manager (for example, AWS Secrets Manager, HashiCorp Vault) in production environments.
- Use a dedicated service account per application — don't reuse accounts across services.
- Grant only the minimum required permissions. If the connector only needs one specific folder, only share that folder.
- Rotate the key periodically: Cloud Console → IAM & Admin → Service Accounts → Manage Keys → Add new key, then delete the old one.

---

## Multi-tenancy

With `NW_MULTITENANCY_ENABLED=true`, each tenant can have its own Drive credentials and folder
in a named config, instead of the shared `GOOGLE_DRIVE_SA_JSON` / `GOOGLE_DRIVE_FOLDER_ID`. For
example, tenant `acme` reads `NW_ACME_GOOGLE_DRIVE_SA_JSON`. How tenant secrets are named, and how
MCP sessions select a tenant and config, is in [Tenancy](architecture/tenancy.md).

---

## User OAuth (OIDC / upstream bearer) { #upstream_bearer }

For **per-user Google Drive access** (each caller uses their own Drive), use the `upstream_bearer` provider.

`upstream_bearer` is a **credential relay**, not an ordinary auth provider: Node Wire
forwards the caller's own inbound MCP bearer token to Google Drive's API as-is. It does
not verify that token is actually valid for Drive — audience binding is the host
application's responsibility (for example, only enable this when the IdP issuing the inbound
token is one whose tokens are already scoped to Drive). Fails closed by design: setting
the provider alone does nothing.

Set the provider in `connectors.yaml`:

```yaml
google_drive:
  auth:
    provider: upstream_bearer
```

Or set the environment variable (overrides `connectors.yaml` when present):

```env
GOOGLE_DRIVE_AUTH_PROVIDER=upstream_bearer
```

**And**, independently, add `google_drive` to the explicit relay allowlist — required in
addition to the preceding setting, not instead of it:

```env
NW_UPSTREAM_BEARER_CONNECTORS=google_drive
```

Allowed values: `service_account` (default), `upstream_bearer`.

Run the **google-drive-only** MCP server (`python -m agents.google_drive_mcp`) with `NW_MCP_TRANSPORT=streamable-http`. The `Authorization: Bearer` token on each MCP request must be the Google access token (typically issued via ToolHive embedded OIDC). Do **not** set `NW_MCP_API_KEY`, `NW_MCP_JWT_SECRET`, or `GOOGLE_DRIVE_SA_JSON` for this profile.

**ToolHive OIDC manifests:** copy and adapt from [mcp-builder `out/google-drive-mcp/deploy/`](https://github.com/stacklok/mcp-builder/tree/main/out/google-drive-mcp/deploy) (`mcpexternalauthconfig.yaml`, `mcpoidcconfig.yaml`, `mcpserver.yaml`) — use image/entrypoint `nw-google-drive` / `python -m agents.google_drive_mcp`.

Passthrough activates for any MCP server that exposes an explicit, bounded connector list (`connector_ids=[...]`, never the unrestricted "exposes everything" default) containing at least one relay-allowlisted connector. Google Drive is the only connector this repo configures for it. The unified `mcp_entrypoint` with multiple connectors keeps API-key/JWT MCP auth unless one of those connectors is also allowlisted.

With `NW_MCP_SCOPE_POLICY_DEFAULT=deny` (recommended for production), the google-drive MCP server auto-grants the per-action MCP scopes (`mcp:google_drive.<action>`) from its manifest to upstream bearer callers so `tools/list` is not empty. Google OAuth on the `Authorization: Bearer` token remains the boundary for Drive API access—refresh that access token when Drive calls fail with auth errors.

For **shared-folder automation** (single service identity), keep the [service account setup](#google-drive-service-account-setup).

---

## REST API reference

The connector exposes **one REST route per operation** (`POST /connectors/google_drive/<action>`, for example, `drive_files_list`). The `action` field on the request body selects which Google Drive operation runs for `BaseConnector` dispatch. All responses share a common output shape and error taxonomy enforced by the runtime.

### Operations overview

All requests go through:

- Connector ID: `google_drive`
- REST endpoint: `POST /connectors/google_drive/<action>` (for example, `POST /connectors/google_drive/drive_files_list`)

Each operation uses `action` as a discriminator. The 50 actions (48 generated from Google's Drive v3 API, one of them, `drive_files_export`, hand-adjusted, plus the hand-written `drive_files_upload` and `drive_files_download`):

| Group | Actions |
|---|---|
| About (1) | `drive_about_get` |
| Files (14) | `drive_files_list`, `drive_files_get`, `drive_files_create`, `drive_files_upload`, `drive_files_download`, `drive_files_update`, `drive_files_copy`, `drive_files_delete`, `drive_files_empty_trash`, `drive_files_export`, `drive_files_generate_ids`, `drive_files_list_labels`, `drive_files_modify_labels`, `drive_files_watch` |
| Permissions (5) | `drive_permissions_list`, `drive_permissions_get`, `drive_permissions_create`, `drive_permissions_update`, `drive_permissions_delete` |
| Comments (5) | `drive_comments_list`, `drive_comments_get`, `drive_comments_create`, `drive_comments_update`, `drive_comments_delete` |
| Replies (5) | `drive_replies_list`, `drive_replies_get`, `drive_replies_create`, `drive_replies_update`, `drive_replies_delete` |
| Revisions (4) | `drive_revisions_list`, `drive_revisions_get`, `drive_revisions_update`, `drive_revisions_delete` |
| Shared drives (7) | `drive_drives_list`, `drive_drives_get`, `drive_drives_create`, `drive_drives_update`, `drive_drives_delete`, `drive_drives_hide`, `drive_drives_unhide` |
| Team drives, older API (5) | `drive_teamdrives_list`, `drive_teamdrives_get`, `drive_teamdrives_create`, `drive_teamdrives_update`, `drive_teamdrives_delete` |
| Changes and channels (4) | `drive_changes_get_start_page_token`, `drive_changes_list`, `drive_changes_watch`, `drive_channels_stop` |

**Content, compared with the earlier hand-written connector:** `drive_files_upload` (new, hand-written) uploads a file with its content in one multipart request, up to 5 MB, with `content` (text) or `content_base64` (binary). `drive_files_create` and `drive_files_update` take `name`, `mime_type`, `description` and `parents` as JSON (so they make folders, rename and move files), and `trashed: true` on update moves a file to the trash (what the old delete did; the generated `drive_files_delete` is permanent, and a service account that is only an Editor of a shared drive may be refused). Shared drives are on by default (`supportsAllDrives`, and `includeItemsFromAllDrives` on list), as before. **Still not supported:** downloading file content, replacing the content of an existing file, and uploads over 5 MB (resumable). `drive_files_export` does not return binary formats correctly.

**Download and export:** `drive_files_get` still returns a file's metadata as JSON. To read a file's content, use `drive_files_download` (a PDF, an image or an uploaded Word file: `files.get` with `alt=media`) or `drive_files_export` (a Google Doc, Sheet or Slide, in the MIME type you ask for, such as `text/plain`, `text/markdown` or `application/pdf`; see [Google's export formats](https://developers.google.com/workspace/drive/api/guides/ref-export-formats)). Both answer with `file_id`, `content_type`, `size`, `encoding` and `content`. Text comes back as the text itself (`encoding: utf-8`) and anything else as Base64 (`encoding: base64`): decode `content` to get the bytes. For a Google Doc, a `text/markdown` or `text/plain` export is much smaller for an agent than a PDF. A call returns at most 5 MB. Set `max_download_bytes` in the connector's entry in `connectors.yaml` to change that (Google itself limits an export to 10 MB). It must be a positive whole number of bytes; a number written as text, such as one that comes from `${VAR}`, is accepted, and anything else is ignored with a warning in the log, so the 5 MB default applies. A bigger file fails with `DRIVE_CONTENT_TOO_LARGE` and is never held in memory. The connector asks Drive for the uncompressed file, so the limit is exact. A gzip or deflate response is still decoded within the limit, and any other content encoding is refused with `DRIVE_CONTENT_UNREADABLE`. The three hand-written actions (upload, download and export) send the same authentication as the generated ones, including a key sent in the query string. `acknowledgeAbuse` is never sent, so a file Drive flags as abusive is refused, with Drive's own reason in the message. Partial downloads, earlier revisions and Google's long-running `files.download` are not supported.

**Using Drive for the lending workflow:** the agent needs to list and read the credit policy and upload the memo, and nothing else. The exposure profile `google-drive-lending` (`expose/google_drive/`) grants exactly `drive_files_list`, `drive_files_get`, `drive_files_export`, `drive_files_download` and `drive_files_upload`. It leaves out delete, trash (`drive_files_update` with `trashed`), copy, create, permissions and empty trash. Run the server with `NW_EXPOSE_PROFILE=google-drive-lending`. For a second lock inside Google, give the service account the narrower scopes `https://www.googleapis.com/auth/drive.readonly` and `https://www.googleapis.com/auth/drive.file` instead of the full `drive` scope (`drive.file` lets it write only files it created; check this against your own Drive before relying on it).

Per-operation request and response schemas are generated from the connector's Pydantic
models and published live — do not duplicate them here:

- **Swagger UI** — `http://localhost:8000/docs`, under `google_drive`
- **Raw OpenAPI** — `http://localhost:8000/openapi.json`
- **MCP** — the same models drive the tool schemas in `tools/list`

Field-level meaning lives on the models in `src/node_wire_google_drive/schema.py`.

### Error taxonomy

All Google Drive errors are mapped into the platform error taxonomy using wrapper exceptions:

- `GDRIVE_AUTH` (`AUTH`): authentication/authorization issues (for example, 401, 403 without rate-limit reason).
- `GDRIVE_RATE_LIMIT` (`RETRYABLE`): quota or rate limit issues (403 with `quotaExceeded`/`rateLimitExceeded`, 429, 5xx).
- `GDRIVE_BUSINESS_RULE` (`BUSINESS`): invalid IDs, conflicts, not found (400, 404, 409).
- `GDRIVE_FATAL` (`FATAL`): any unhandled `HttpError` status or unexpected exception.

The REST API maps these categories to HTTP status codes:

- `BUSINESS` → 400
- `AUTH` → 401
- `RETRYABLE` → 503
- `FATAL` → 500

The connector never raises raw `HttpError`; it always translates errors into one of these exception classes so Layer A can apply consistent retry and circuit-breaker behavior.

### Related

- AI-orchestrated workflows (ToolHive, MCP agent): [toolhive_agent_scenario.md](toolhive_agent_scenario.md)
