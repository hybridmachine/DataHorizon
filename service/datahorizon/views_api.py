# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for saved views, and for the review of an edit that a view cannot follow."""
from .saved_views import MAX_NESTING, MAX_VIEWS

ROUTES = {
    "/v1/workbooks/{workbook}/views/preview": ("post", "Check the SQL of a view without saving it, and what it would do to the views that read it"),
    "/v1/workbooks/{workbook}/views/read": ("post", "Read one saved view with its SQL"),
    "/v1/workbooks/{workbook}/views/review": ("post", "Check the fixes for an edit that returned VIEW_REVIEW_REQUIRED, without changing anything"),
}
REQUESTS = {"/views/preview": "ViewPreviewRequest", "/views/read": "ViewReadRequest", "/views/review": "ViewReviewRequest"}
RESPONSES = {"/views/preview": "ViewPreview", "/views/read": "ViewDefinition", "/views/review": "ViewReview"}


def install(schemas, actions, common):
    text = {"type": "string"}
    texts = {"type": "array", "items": text}
    uuid = {"type": "string", "format": "uuid"}
    maybe = {"type": "string", "nullable": True}
    view = {"type": "string", "minLength": 1, "description": "View name or ID"}
    sql = {"type": "string", "minLength": 1, "maxLength": 65536, "description":
           "One SELECT or WITH ... SELECT without parameters. It reads tables, sources and other views, and uses only what SQLite 3.31 "
           "supports. Every * is replaced by the present columns when the view is saved"}
    name = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$", "description":
            f"SQL name, unique among tables, indexes, sources and views. At most {MAX_VIEWS} views per workbook, nested at most {MAX_NESTING} deep"}
    definition = {"name": name, "sql": sql, "view": {**view, "description": "Present to change an existing view: its name, its sql or both"},
                  "query": {"type": "string", "description": "Name or ID of a saved query without parameters to convert, instead of sql"}}
    example = {"name": "SalesByRegion", "sql": "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region"}
    actions["view_save"] = ([], definition, example)
    actions["view_delete"] = (["view"], {"view": view}, {"view": "SalesByRegion"})
    actions["view_restore"] = ([], {"view": {**view, "description": "View whose SQLite view another program changed"},
                                    "source": {**view, "description": "Source whose SQLite view another program changed"}}, {"view": "SalesByRegion"})
    state = {"type": "string", "description": "State from the reviewed workbook"}

    def record(properties, optional=(), **extra):
        return {"type": "object", "required": [key for key in properties if key not in optional], "properties": properties, **extra}
    kind = {"type": "string", "enum": ["table", "source", "view"]}
    reads = {"id": uuid, "name": text, "kind": kind}
    summary = {
        "id": uuid, "name": name, "columns": texts, "reads": {"type": "array", "items": record(reads)},
        "external_ready": {"type": "boolean", "description": "Whether other SQLite programs can read the view now"},
        "external_reason": {**maybe, "description": "Why other programs cannot read it"},
        "attention": {**maybe, "description": "Why the view needs attention. It does not run until that is fixed"},
        "charts": {"type": "array", "items": record({"id": uuid, "name": text, "sheet": text}), "description": "Charts that read the view"},
        "altered": {"type": "boolean", "description": "Another program changed or deleted the SQLite view. view_restore puts the stored definition back"}}
    schemas["SavedView"] = record(summary, description="A query that the workbook file holds as a read-only SQLite view (native format 18)")
    schemas["ViewReadRequest"] = record({"view": view, "expected_state": state}, additionalProperties=False,
                                        example={"view": "SalesByRegion", "expected_state": "copy-from-workbook-info"})
    used = record({**reads, "columns": texts})
    schemas["ViewDefinition"] = record({"state": text, "view": record({**summary, "sql": text, "reads": {"type": "array", "items": used}})})
    schemas["ViewPreviewRequest"] = record({**definition, "expected_state": state}, tuple(definition), additionalProperties=False,
                                           example={**example, "expected_state": "copy-from-workbook-info"})
    warnings = {**texts, "description": "What another SQLite version can calculate differently"}
    fix = {"oneOf": [
        record({"view": view, "action": {"type": "string", "enum": ["edit"]}, "sql": sql}, additionalProperties=False),
        record({"view": view, "action": {"type": "string", "enum": ["remove_column", "match_names", "follow_renames", "delete"], "description":
                "match_names keeps the names in the SQL: the view then reads the columns that have these names after the edit. follow_renames "
                "says that the columns of a source were only renamed: the view reads the columns in the same places, under their new names"}}, additionalProperties=False),
        record({"source": {**text, "description": "Source name or ID"}, "action": {"type": "string", "enum": ["leave_out"]}}, additionalProperties=False)]}
    digest = {"type": "string", "pattern": "^[0-9a-f]{64}$", "description": "From the review. It covers the change and every view, not the fixes"}
    fixes = {"digest": digest, "fixes": {"type": "array", "items": fix, "description": "One fix for each view, and leave_out for a source whose new column names do not fit"}}
    schemas["ViewReviewRequest"] = record(fixes, additionalProperties=False, example={
        "digest": "0" * 64, "fixes": [{"view": "SalesByRegion", "action": "remove_column"}]})
    offered = {"type": "array", "items": {"type": "string", "enum": ["edit", "remove_column", "match_names", "follow_renames", "delete", "leave_out"]}}
    change = record({
        "id": uuid, "name": text, "kind": kind, "new_name": maybe, "unavailable": {**maybe, "description": "Why nothing can read it after the edit"},
        "removed": texts, "added": texts,
        "moved": {**texts, "description": "Names that another column has now, for example after a table was pasted with its columns in another order"},
        "renamed": {"type": "array", "items": record({"before": text, "after": text})},
        "replaced": {"type": "array", "items": record({"before": text, "after": text}), "description":
                     "When no column of a source kept its name: the old and the new name in each place. removed and added list them too"},
        "columns": {**texts, "description": "The columns after the edit"}})
    lost = {"type": "array", "items": record({"id": uuid, "name": text, "sheet": text, "columns": texts}), "description":
            "Charts that would lose what they show, with the columns they lose. They do not stop the edit. A chart follows a column that only got another name"}
    item = record({
        "view": uuid, "name": text, "charts": lost,
        "status": {"type": "string", "enum": ["needs_fix", "waiting", "fixed", "deleted", "updated", "healed"], "description":
                   "waiting: it reads a view that must be fixed first. updated: DataHorizon follows a new name itself. healed: a view that needed attention can be read again"},
        "problem": {**text, "description": "What the view does that the edit breaks, such as: Groups by Region"},
        "lost_columns": texts, "fixes": offered, "sql": {**maybe, "description": "The SQL now, or after a fix. Null when the review is too large; read the view"},
        "columns": {**texts, "description": "Result columns after a fix"}, "warnings": warnings,
        "error": {"type": "object", "description": "Why the chosen fix does not work", "required": ["code", "message"],
                  "properties": {"code": text, "message": text, "position": {"type": "integer"}, "item": text, "replacement": text}}},
        ("problem", "lost_columns", "fixes", "sql", "columns", "warnings", "error", "charts"))
    source = record({"source": uuid, "name": text, "column": text, "problem": text, "fixes": offered,
                     "status": {"type": "string", "enum": ["needs_fix", "fixed"]}})
    schemas["ViewReview"] = record({
        "digest": digest, "complete": {"type": "boolean", "description": "Whether the edit can be saved with these fixes"},
        "summary": text, "changes": {"type": "array", "items": change}, "sources": {"type": "array", "items": source},
        "views": {"type": "array", "items": item, "description": "The affected views, each after the views it reads"},
        "stale": {"type": "boolean", "description": "The answer belonged to an earlier review; this is the present one"}}, ("stale",))
    schemas["ViewPreview"] = record({
        "state": text, "view": {**maybe, "description": "ID of the view being changed"}, "name": text,
        "sql": {**text, "description": "The SQL that will be saved, with every * replaced"}, "columns": texts,
        "reads": {"type": "array", "items": used}, "warnings": warnings, "charts": lost,
        "review": {"allOf": [{"$ref": "#/components/schemas/ViewReview"}], "nullable": True, "description": "What happens to the views that read this one"}})
    common["view_review"] = {"allOf": [{"$ref": "#/components/schemas/ViewReviewRequest"}], "description":
                             "The answer to VIEW_REVIEW_REQUIRED: submit the same edit again with a fix for each view. The edit and the fixes commit together"}
    common["confirm_large_structure"] = {"type": "boolean", "default": False, "description":
                                         "The answer to LARGE_STRUCTURE_CONFIRMATION_REQUIRED: the edit clears Undo and Redo"}
    error = schemas["Error"]["properties"]
    error["review"] = {"allOf": [{"$ref": "#/components/schemas/ViewReview"}], "description": "VIEW_REVIEW_REQUIRED only: what the edit needs"}
    error["position"] = {"type": "integer", "description": "INVALID_SQL and VIEW_NOT_PORTABLE: where in the SQL, counted in characters from 0"}
    error["item"] = {"type": "string", "description": "VIEW_NOT_PORTABLE: what cannot be used in a view"}
    error["replacement"] = {"type": "string", "description": "VIEW_NOT_PORTABLE: SQL with the same result, for a FULL JOIN of two sources or tables"}
    schemas["Receipt"]["properties"].update(
        view_id={**uuid, "description": "View created, changed, deleted or restored by this operation"},
        view_warnings=warnings,
        view_changes={"type": "array", "description": "Views that this edit changed beyond the request", "items": record({
            "id": uuid, "name": text, "change": {"type": "string", "enum": ["updated", "fixed", "deleted", "healed"]}})},
        view_notice={"type": "string", "description": "The same in words, such as: Renamed Region to Area. 2 views updated."},
        query_converted={**uuid, "description": "Saved query that became this view and was deleted"},
        charts_converted={"type": "array", "items": uuid, "description": "Charts that read the converted query and now read the view"})
