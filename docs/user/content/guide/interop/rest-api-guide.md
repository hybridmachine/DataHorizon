The desktop app, the CLI, and the Python SDK all use the same authenticated **REST API**. You can call it from any language or tool. The API is described by an **OpenAPI 3.0.3** specification, and every running service serves an interactive explorer at `/docs`.

## Launching the Service

Start a standalone service from the repository root. Python's `-I` (isolated) flag is required, and the launcher path must be absolute:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: skip reason="starts a long-running service" -->
```sh
python3 -I -B -X utf8 "$PWD/service/datahorizon/launch.py"
```
=== Windows (PowerShell)
<!-- doc-test: skip reason="starts a long-running service" -->
```powershell
python -I -B -X utf8 "$PWD\service\datahorizon\launch.py"
```
:::

The service keeps running until you press `Ctrl+C`. The first line it prints is a JSON object:

```json
{"url": "http://127.0.0.1:54321", "token": "…", "api_version": 1}
```

- `url` is the service address. The service listens on `127.0.0.1` only, on a free port chosen at startup; pass `--port <number>` to choose the port yourself.
- `token` is a private bearer token for this service process. Send `Authorization: Bearer <token>` with every `/v1/*` request; a missing or wrong token returns `401` with `UNAUTHORIZED`.
- `api_version` is the version of this startup protocol (currently `1`).

> [!NOTE]
> **Interactive explorer:** Open `<url>/docs` in a browser on the same computer, paste the token, and try requests. Each operation and job endpoint shows its request schema and an example. The raw specification is at `<url>/openapi.json`. The [REST API Reference](../../reference/rest-api-reference.html) lists all {{count:api_endpoints}} endpoints.

## Calling the API

Run these in a second terminal while the service is running. Replace `54321` and the token with the values from the startup line.

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: skip reason="needs a running service and its token" -->
```sh
export DATAHORIZON_TOKEN="<token from the startup line>"
DH_URL="http://127.0.0.1:54321"

# Service capabilities and limits
curl -sS -H "Authorization: Bearer $DATAHORIZON_TOKEN" "$DH_URL/v1/capabilities"

# Open (or create) a workbook and get a handle
curl -sS -X POST \
  -H "Authorization: Bearer $DATAHORIZON_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"path":"demo.dhwb","create":true}' \
  "$DH_URL/v1/open"
```
=== Windows (PowerShell)
<!-- doc-test: skip reason="needs a running service and its token" -->
```powershell
$env:DATAHORIZON_TOKEN = "<token from the startup line>"
$headers = @{ Authorization = "Bearer $env:DATAHORIZON_TOKEN" }
$base = "http://127.0.0.1:54321"

# Service capabilities and limits
Invoke-RestMethod -Uri "$base/v1/capabilities" -Headers $headers

# Open (or create) a workbook and get a handle
$book = Invoke-RestMethod -Method Post -Uri "$base/v1/open" -Headers $headers `
  -ContentType "application/json" -Body '{"path":"demo.dhwb","create":true}'
$book.id
$book.state
```
:::

A relative `path` in a REST request is resolved against the **service's** working directory, not the caller's. The CLI and SDK convert paths to absolute paths before sending them.

## Core Request Lifecycle

1. **Open a workbook:** `POST /v1/open` with `{"path": "demo.dhwb", "create": true}` (add `"readonly": true` to open read-only). The response includes:
   - `id`: the **handle** for this open workbook. Use it as `{workbook}` in every `/v1/workbooks/{workbook}/…` URL.
   - `workbook_id`: the workbook's permanent identity, stored in the file. It is not a handle.
   - `state`: the current state token, plus `sheets`, `format_version`, `readonly`, and other metadata.
2. **Read:** For example `POST /v1/workbooks/{workbook}/range` (a bounded block of cells with values, display text, and styles), `GET /v1/workbooks/{workbook}`, `GET /v1/workbooks/{workbook}/calculation/status`, `POST /v1/workbooks/{workbook}/calculation/wait`, `POST /v1/workbooks/{workbook}/names`, `POST /v1/workbooks/{workbook}/tables`, `POST /v1/workbooks/{workbook}/charts`, `GET /v1/functions`, and `POST /v1/format/preview` (no workbook needed).
3. **Write:** `POST /v1/workbooks/{workbook}/operations` with:
   - `operation_id`: a UUID you generate. The service stores the result under this ID, so you can look it up with `GET /v1/workbooks/{workbook}/operations/{operation_id}` if the reply is lost.
   - `expected_state`: the latest `state` you read. If another client changed the workbook since then, the write is rejected with `STALE_STATE` (`409`); read again and retry.
   - `action` and its fields, for example `edit`, `merge_cells`, `sheet_properties_set`, `name_save`, `sheet_table_save`, `rows_insert`, `chart_create`, `table_insert`, `macro_run`, `undo`, or `redo`. The REST API Reference and the `/docs` explorer list every action and its fields.
4. **Close:** `POST /v1/workbooks/{workbook}/close` releases the handle. It does not stop the service.

This PowerShell sequence continues from the example above: it writes one cell, reads it back, and closes the handle.

<!-- doc-test: skip reason="needs a running service and its token" -->
```powershell
$edit = @{
  operation_id   = [guid]::NewGuid().ToString()
  expected_state = $book.state
  action         = "edit"
  sheet          = "Sheet1"
  cells          = @(@{ row = 1; col = 1; source = "Hello" })
} | ConvertTo-Json -Depth 5
$receipt = Invoke-RestMethod -Method Post -Uri "$base/v1/workbooks/$($book.id)/operations" `
  -Headers $headers -ContentType "application/json" -Body $edit
$receipt.outcome   # committed

$cells = Invoke-RestMethod -Method Post -Uri "$base/v1/workbooks/$($book.id)/range" `
  -Headers $headers -ContentType "application/json" `
  -Body (@{ sheet = "Sheet1"; r1 = 1; c1 = 1; r2 = 1; c2 = 2 } | ConvertTo-Json)
$cells.cells

Invoke-RestMethod -Method Post -Uri "$base/v1/workbooks/$($book.id)/close" `
  -Headers $headers -ContentType "application/json" -Body '{}'
```

Errors use one JSON shape, `{"code": …, "message": …, "outcome": …}`, with an HTTP status. See [Error Codes](../../reference/error-codes.html).

## Previewing and Applying SQL Changes

With the [Orders example](../relational/sql-queries-and-views.html#sdk-cli-examples) open for editing, send this JSON to `POST /v1/workbooks/{workbook}/sql/preview`. Replace the placeholder with the state token from Open.

```json
{
  "expected_state": "<state>",
  "sql": "UPDATE Orders SET Amount = :amount WHERE OrderId = 3 RETURNING OrderId, Amount",
  "parameters": [{"name": "amount", "type": "number"}],
  "values": {"amount": 130}
}
```

Check `can_apply`, `summary` and `samples` for the expected single update. Preview rolls back and skips Python rules. To apply, send the same body to `POST /v1/workbooks/{workbook}/operations` with three extra fields. Set `action` to `"sql_execute"`, generate an `operation_id`, and copy the preview's `review_digest`. Apply runs the applicable rules. Check the receipt's `outcome`, `sql_summary` and `returning` fields. For `STALE_STATE` or `STALE_REVIEW`, refresh and review again.

## Background Job Endpoints

Long-running work runs as a job that you start, poll, and then release, so each HTTP request stays short:

| Job type | Endpoints | Purpose |
| --- | --- | --- |
| **Calculation** | `/v1/workbooks/{wb}/calculation/jobs` | Calculate a bounded range in the background. |
| **Charts** | `/v1/workbooks/{wb}/charts/jobs` | Resolve chart data or render SVG (30-second budget, one job per workbook at a time). |
| **SQL queries** | `/v1/workbooks/{wb}/queries/jobs` | Run a read-only query on a private snapshot and read the result in pages. |
| **Import / export** | `/v1/import/{xlsx,ods,csv}/jobs`, `/v1/workbooks/{wb}/export/{xlsx,ods}/jobs` | Prepare uploaded files with a Conversion Report, and export whole workbooks with a SHA-256 checksum. |
| **Operation jobs** | `/v1/workbooks/{wb}/operation-jobs` | Stage large edits in batches (`create` → `append` → `seal` → `start` / `resume` → `release`). Batches that committed stay committed if the job is cancelled. |

## Transferring Workbooks in the Explorer

1. In `/docs`, select `PUT /v1/uploads/{upload}`. Replace `{upload}` with a unique ID and choose your XLSX or ODS file. The text example only tests the upload route.
2. Click **Send request**. Copy the returned `upload_id` and use its `sha256` as `upload_sha256` in the corresponding import job. Poll `GET /v1/jobs/{job}` for the review and release the upload with the same digest.
3. Before applying a whole-workbook import, send the destination's `expected_state` to `POST /v1/workbooks/{workbook}/import/target`. If `replace_empty` is false, read `reason` and choose a new workbook or add sheets. Apply checks the destination again.
4. For a completed export job, request `GET /v1/exports/{export}` with its `export_id`. Compare the displayed size and SHA-256 with the job result before saving. The save link expires on your next request. Release the export after saving.

The browser supplies the body length. Other clients must send one decimal `Content-Length` without chunked encoding. The service accepts up to 4 MiB of JSON or a 48 MiB file upload.

## Attaching the Desktop App or CLI

Several clients can share one service and its workbooks. Edits from all of them go into the same Undo history. Set `DATAHORIZON_TOKEN`, then start the desktop app with `--connect`:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: skip reason="launches the desktop app" -->
```sh
export DATAHORIZON_TOKEN="<token from the startup line>"
# macOS
./build/DataHorizon.app/Contents/MacOS/DataHorizon --connect http://127.0.0.1:54321 demo.dhwb
# Linux
./build/DataHorizon --connect http://127.0.0.1:54321 demo.dhwb
```
=== Windows (PowerShell)
<!-- doc-test: skip reason="launches the desktop app" -->
```powershell
$env:DATAHORIZON_TOKEN = "<token from the startup line>"
.\build\Release\DataHorizon.exe --connect http://127.0.0.1:54321 demo.dhwb
```
:::

For the CLI, pass `--url` as described in the [CLI guide](cli-guide.html#attached-service-mode-url).

## Security and Network Boundary

- **Local only:** In this development preview the service binds to `127.0.0.1` and cannot be reached from other computers. Opt-in network binding with TLS, mTLS, and username/password authentication is planned.
- **No code approval over HTTP:** No REST endpoint can approve Python code. Approval comes only from the service operator, through `--approve-code` at startup or the private owner channel that the desktop app uses (`--owner-channel`).
- **No proxies or redirects:** The official clients bypass system proxy settings and refuse HTTP redirects, so the token is sent only to the service.
