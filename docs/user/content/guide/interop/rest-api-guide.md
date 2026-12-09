Every managed DataHorizon client—the Qt 6 Desktop GUI, the Managed CLI, and the Python SDK—speaks the exact same authenticated **REST API** documented by an **OpenAPI 3.0** specification and an interactive local Swagger-style explorer.

## Launching the Service

Start the standalone loopback service in isolated Python mode:

```sh
python3 -I -B -X utf8 "$PWD/service/datahorizon/launch.py"
```

The first line written to `stdout` is a JSON object containing:
- `url` — e.g. `http://127.0.0.1:54321` (loopback-only in the current preview), and
- `token` — a private per-process bearer token.

Send `Authorization: Bearer <token>` on every `/v1/*` request.

> [!NOTE]
> **Built-in interactive explorer:** Open `<url>/docs` in a browser on the same machine, paste your bearer token, and explore action-specific request schemas and runnable examples for every mutation and job endpoint. Fetch the raw schema anytime at `<url>/openapi.json`.

## Core Request Lifecycle

1. **Open a workbook handle:** `POST /v1/open` with `{"path": "/tmp/demo.dhwb", "create": true}`. Returns a handle ID (`workbook`), current `state` token, sheet list, and metadata.
2. **Read cells, calculation status, or metadata:** `POST /v1/workbooks/{workbook}/range` (returning sparse cells with `effective_style`, viewport-scoped `sheet_styles`, and `calculation_generation`), `GET /v1/workbooks/{workbook}/calculation/status`, `POST /v1/workbooks/{workbook}/calculation/wait`, `POST /v1/workbooks/{workbook}/merges`, `POST /v1/workbooks/{workbook}/sheet-styles`, `POST /v1/workbooks/{workbook}/sheet-tables`, `POST /v1/workbooks/{workbook}/names`, `POST /v1/format/preview` (stateless custom number format preview), `GET /v1/workbooks/{workbook}`, `GET /v1/functions`, `POST /v1/workbooks/{workbook}/tables`, and `POST /v1/workbooks/{workbook}/charts`.
3. **Commit mutations with optimistic concurrency:** `POST /v1/workbooks/{workbook}/operations` with:
   - `operation_id` — caller-generated UUID (used for durable receipt lookup and idempotent reconciliation),
   - `expected_state` — the latest reviewed `state` token (prevents blind overwrites if another client modified the workbook), and
   - `action` + action-specific payload (`edit`, `sheet_styles_set`, `merge_cells`, `unmerge_cells`, `sheet_properties_set`, `name_save`, `sheet_table_save`, `sheet_table_delete`, `auto_filter_set`, `auto_filter_clear`, `rows_insert`, `chart_create`, `table_insert`, `macro_run`, `undo`, `redo`, etc.).
4. **Close handle:** `POST /v1/workbooks/{workbook}/close` releases the server-side handle cleanly without terminating an independent service.

```sh
# Example: check service capabilities and function catalog
curl -sS -H "Authorization: Bearer $DATAHORIZON_TOKEN" \
  "http://127.0.0.1:$PORT/v1/capabilities"

# Example: open a workbook handle
curl -sS -X POST \
  -H "Authorization: Bearer $DATAHORIZON_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"path":"/tmp/demo.dhwb","create":true}' \
  "http://127.0.0.1:$PORT/v1/open"
```

## Asynchronous Job Endpoints

Long-running operations use explicit cancellable job lifecycles so HTTP requests stay fast and bounded:

| Job Type | Endpoints | Purpose |
| --- | --- | --- |
| **Calculation jobs** | `/v1/workbooks/{wb}/calculation/jobs` | Bounded background formula evaluation over viewport tiles or selected ranges. |
| **Chart jobs** | `/v1/workbooks/{wb}/charts/jobs` | Resolving series data and rendering SVG charts (30-second budget; one slot per workbook). |
| **SQL query jobs** | `/v1/workbooks/{wb}/queries/jobs` | Executing read-only SQLite `SELECT` queries on private snapshots with paginated result reads. |
| **Import / Export jobs** | `/v1/import/{xlsx,ods,csv}/jobs`, `/v1/workbooks/{wb}/export/{xlsx,ods}/jobs` | Streaming large whole-workbook uploads, conversion reports, and SHA-256 verified downloads. |
| **Durable operation jobs** | `/v1/workbooks/{wb}/operation-jobs` | Staging chunked multi-batch edits (`create` → `append` → `seal` → `start`/`resume` → `release`) with v2 durable sidecar journals. |

## Security & Network Boundary

- **Loopback default:** In the current development preview, external network binding is disabled (`127.0.0.1` only). Production opt-in external binding with TLS, mTLS, and username/password authentication is part of the roadmap.
- **No code approval over HTTP:** No REST route can grant Python code approval. Approval is restricted strictly to operator startup flags (`--approve-code`) or the private process owner stdin channel (`--owner-channel`).
- **No proxies / no redirects:** All official clients bypass system proxies and reject HTTP redirects so tokens never leak.

Browse every live endpoint in the auto-generated [REST API Reference](../../reference/rest-api-reference.html).
