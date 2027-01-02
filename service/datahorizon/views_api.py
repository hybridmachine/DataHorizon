# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for saved views, and for the review of an edit that a view cannot follow."""
from .query_jobs import PREVIEW_ROWS
from .saved_views import MAX_NESTING, MAX_VIEWS
from .view_joins import CHECK_SECONDS, MAX_CANDIDATES, SAMPLE, SUGGEST_SECONDS
from .view_steps import KEEPS, SEARCHES, TESTS, TOTALS

ROUTES = {
    "/v1/workbooks/{workbook}/views/preview": ("post", "Check the SQL of a view without saving it, and what it would do to the views that read it"),
    "/v1/workbooks/{workbook}/views/read": ("post", "Read one saved view with its SQL"),
    "/v1/workbooks/{workbook}/views/steps": ("post", "Read the steps of the view wizard from SQL, or write steps as SQL, without saving anything"),
    "/v1/workbooks/{workbook}/views/review": ("post", "Check the fixes for an edit that returned VIEW_REVIEW_REQUIRED, without changing anything"),
}
REQUESTS = {"/views/preview": "ViewPreviewRequest", "/views/read": "ViewReadRequest", "/views/review": "ViewReviewRequest",
            "/views/steps": "ViewStepsRequest"}
RESPONSES = {"/views/preview": "ViewPreview", "/views/read": "ViewDefinition", "/views/review": "ViewReview",
             "/views/steps": "ViewStepsAnswer"}


def _or_null(schema, **extra):
    """OpenAPI 3.0 has no nullable reference: ``nullable`` beside ``allOf`` still refuses null."""
    return {"anyOf": [schema, {"type": "object", "nullable": True, "enum": [None]}], **extra}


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
                  "query": {"type": "string", "description": "Name or ID of a saved query without parameters that becomes the view and is deleted. The view gets its SQL, or sql if that is given too"}}
    definition["definition_digest"] = {"type": "string", "pattern": "^[0-9a-f]{64}$", "description":
                                       "With query: the digest from reading it. If the query has changed since, STALE_DEFINITION refuses the request. Always send it together with sql, "
                                       "so that the view cannot replace a change that nobody saw"}
    example = {"name": "SalesByRegion", "sql": "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region"}
    actions["view_save"] = ([], definition, example)
    actions["view_delete"] = (["view"], {"view": view}, {"view": "SalesByRegion"})
    actions["view_restore"] = ([], {"view": {**view, "description": "View whose SQLite view another program changed"},
                                    "source": {**view, "description": "Source whose SQLite view another program changed"}}, {"view": "SalesByRegion"})
    state = {"type": "string", "description": "State from the reviewed workbook"}

    def record(properties, optional=(), **extra):
        required = [key for key in properties if key not in optional]  # An empty list is not valid in OpenAPI 3.0.
        return {"type": "object", **({"required": required} if required else {}), "properties": properties, **extra}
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
        "review": _or_null({"$ref": "#/components/schemas/ViewReview"}, description="What happens to the views that read this one")})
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
    _install_steps(schemas, state, sql, record, {"type": "array", "items": used}, texts, warnings)


def _install_steps(schemas, state, sql, record, reads, texts, warnings):
    """Add the steps of the wizard, and its jobs on ``/queries/jobs``."""
    text, flag, count = {"type": "string"}, {"type": "boolean"}, {"type": "integer", "minimum": 0}

    def ref(name):
        return {"$ref": f"#/components/schemas/{name}"}

    def many(item, **extra):
        return {"type": "array", "items": item, **extra}

    def closed(properties, optional=(), **extra):
        return record(properties, optional, additionalProperties=False, **extra)
    schemas["ViewStepColumn"] = closed({"of": {**text, "description": "alias of an entry of data"}, "column": text})
    schemas["ViewStepValue"] = {"description": "A column, a text, a number, a total or any other expression. DataHorizon returns the simplest form that fits", "oneOf": [
        ref("ViewStepColumn"),
        closed({"text": {**text, "description": "Also a date or time, as 2026-12-31"}}),
        closed({"number": {**text, "description": "A number as text, such as -12.50, so that no digit is lost"}}),
        closed({"total": {"type": "string", "enum": list(TOTALS)}, "value": _or_null(ref("ViewStepValue"), description="Null counts rows"),
                "distinct": {**flag, "default": False, "description": "Count or add equal values once"}}, ("value", "distinct")),
        closed({"expression": {**text, "description": "SQL without a SELECT and without window functions, such as s.Qty * s.Price. The answer names every column with its alias"}})]}
    searches = [f"{word}{name}" for name in SEARCHES for word in ("", "not_")]
    test = {"value": ref("ViewStepValue")}
    schemas["ViewStepCondition"] = {"description": "A test, a group of conditions, or an expression that is true or false", "oneOf": [
        closed({**test, "test": {"type": "string", "enum": ["is_null", "is_not_null"]}}),
        closed({**test, "test": {"type": "string", "enum": list(TESTS)}, "to": ref("ViewStepValue")}),
        closed({**test, "test": {"type": "string", "enum": ["between", "not_between", "in", "not_in"]}, "to": many(ref("ViewStepValue"), minItems=1)}),
        closed({**test, "test": {"type": "string", "enum": ["like", "not_like"]}, "to": ref("ViewStepValue"), "escape": {**text, "maxLength": 1}}, ("escape",)),
        closed({**test, "test": {"type": "string", "enum": searches}, "to": closed({"text": {**text, "minLength": 1}})},
               description="Looks for a text without wildcards. A to Z match in any case"),
        *(closed({kind: many(ref("ViewStepCondition"))}) for kind in ("all", "any")), closed({"not": ref("ViewStepCondition")}), closed({"expression": text})]}
    condition = _or_null(ref("ViewStepCondition"))
    key = closed({"left": ref("ViewStepColumn"), "right": ref("ViewStepColumn")}, description="One side is a column of the table that this join adds")
    order = {"direction": {"type": "string", "enum": ["asc", "desc"], "default": "asc"},
             "empty": {"type": "string", "enum": ["first", "last"], "description": "Where empty values go. Without it, first for asc and last for desc"}}
    data = many(closed({"relation": {**text, "description": "Name or ID of a table, source or view"}, "alias": {
        **text, "description": "Short name, unique in the view. Without it, the name of the relation, with a number if it is taken"}}, ("alias",)), minItems=1)
    example = {"data": [{"relation": "Sales", "alias": "s"}, {"relation": "Customers", "alias": "c"}],
               "joins": [{"keep": "matching", "keys": [{"left": {"of": "s", "column": "CustomerId"}, "right": {"of": "c", "column": "Id"}}]}],
               "columns": [{"name": "Region", "value": {"of": "c", "column": "Region"}},
                           {"name": "Total", "value": {"total": "sum", "value": {"of": "s", "column": "Total"}}}],
               "distinct": False, "filters": {"value": {"of": "s", "column": "Total"}, "test": "greater", "to": {"number": "10"}},
               "summarize": {"group": [{"of": "c", "column": "Region"}], "filters": None},
               "sort": [{"column": "Total", "direction": "desc", "empty": "last"}], "limit": None}
    schemas["ViewSteps"] = closed({
        "data": data,
        "joins": many(closed({"keep": {"type": "string", "enum": list(KEEPS), "default": "matching"}, "keys": many(key, minItems=1)}, ("keep",)), description=
                      "joins[n] connects data[n + 1] with the entries before it. all_left keeps their rows without a match"),
        "columns": many(closed({"name": text, "value": ref("ViewStepValue")}, ("name",)), description=
                        "What the view shows. Without any, the answer has every column except _row, _errors and _dh_row_id"),
        "distinct": {**flag, "default": False, "description": "Show equal rows once"}, "filters": {**condition, "description": "Tests single rows"},
        "summarize": closed({"group": many(ref("ViewStepValue")), "filters": {**condition, "description": "Tests groups, so it can use totals"}}, ("group", "filters")),
        "sort": many({"oneOf": [closed({"column": {**text, "description": "Name of a shown column"}, **order}, tuple(order)),
                                closed({"value": ref("ViewStepValue"), **order}, tuple(order))]}),
        "limit": {**count, "nullable": True, "description": "Show only the first rows"}},
        ("joins", "columns", "distinct", "filters", "summarize", "sort", "limit"), example=example, description=
        "The steps of the wizard. Only the SQL is ever stored. The answer to a request always has every field, in the one form that "
        "reading the SQL gives again")
    schemas["ViewStepsRequest"] = {"oneOf": [closed({"expected_state": state, "sql": sql}), closed({"expected_state": state, "steps": ref("ViewSteps")})],
                                   "example": {"expected_state": "copy-from-workbook-info", "steps": example}}
    place = {"position": {**count, "description": "Start in the SQL, in characters from 0"}, "end": count}
    schemas["ViewStepsAnswer"] = record({
        "state": text, "fits": {**flag, "description": "Whether the wizard can show the SQL. The service decides, and only when it means exactly the same"},
        "steps": _or_null(ref("ViewSteps")),
        "sql": {**text, "nullable": True, "description": "The SQL that these steps write. SQL in the request is never changed: use this only after the user changed a step"},
        "loses": {"type": "array", "items": {"type": "string", "enum": ["comments", "star", "layout"]}, "description":
                  "What the SQL in the request has that writing it from steps would lose: comments, a * that becomes a list of columns, or only spaces and spelling"},
        "totals": many(count, description="The columns, counted from 0, that hold a total, also inside a calculation. Empty for SQL that does not fit"),
        "counts_rows": {**flag, "description": "Whether a total changes when a join repeats rows. The smallest and the largest value, and totals of different values, do not"},
        "problems": many(record({"message": text, **place}), description="What the wizard cannot show, in the order of the SQL"),
        "columns": texts, "reads": reads, "warnings": {**warnings, "description": "As in ViewPreview. Also names columns that are neither grouped nor summarized"}})
    run, job = schemas["QueryRunRequest"], schemas["QueryJob"]["properties"]["result"]["properties"]
    run["properties"].update(
        preview={**flag, "description": f"With sql, for the wizard: return at most the first {PREVIEW_ROWS} rows. The next preview ends this one. It does not touch other results"},
        join_check={"allOf": [ref("ViewSteps")], "description": f"Say which rows each join repeats, from the present data without filters, in at most {CHECK_SECONDS} seconds"},
        join_suggestions=closed({"data": data}, description=
                                f"Suggest columns that connect the last entry of data with the ones before it, in at most {SUGGEST_SECONDS} seconds"))
    kinds = ("sql", "query", "view", "join_check", "join_suggestions")
    run["oneOf"] = [{"required": [kind], "not": {"anyOf": [{"required": [other]} for other in kinds if other != kind]}} for kind in kinds]
    run["x-examples"].update(
        preview={"job_id": "preview-1", "expected_state": "copy-from-workbook-info", "sql": "SELECT Region, Total FROM Sales", "preview": True},
        join_check={"job_id": "check-1", "expected_state": "copy-from-workbook-info", "join_check": example},
        join_suggestions={"job_id": "suggest-1", "expected_state": "copy-from-workbook-info", "join_suggestions": {"data": example["data"]}})
    side = {"allOf": [record({
        "rows": count, "without_key": {**count, "description": "Rows whose key is empty or an error. They never match"}, "unmatched": {**count, "description": "Rows that match nothing, with those without a key"},
        "repeated": {**count, "description": "Rows that match more than one row of the other side, so the join repeats them"},
        "repeated_keys": {**count, "description": "How many different values cause that"}})], "nullable": True}
    job.update(
        more={**flag, "description": "Previews only: whether there are more rows"},
        joins=many(record({
            "known": {**flag, "description": "False when the time was up. Then nothing says that the join is safe"}, "left": side, "right": side,
            "warnings": many(record({"kind": {"type": "string", "enum": ["right_repeats", "left_repeats", "types", "no_match", "unknown"]}, "message": text}))}),
            description="join_check only, one entry for each join. left is the data before the join, right the table it adds"),
        suggestions=many(record({
            "keys": many(key), "basis": {"type": "string", "enum": ["relationship", "name", "guess"], "description":
                      "name: both have a column of this name with equal values. Columns such as Id with unique whole numbers in both are left out, because each table then only numbers its own rows. "
                      "guess: one name points to the other table, such as CustomerId to Id of Customers, no value of that key repeats, and at least half of the compared values are in it. A name without a word for a key, such as Customer, "
                      "needs text. A column has at most one guess for each other table, and none when another suggestion connects them. It can be wrong, so show it as a guess"}, "reason": text,
            "matched": {**count, "nullable": True, "description": f"How many of the first {SAMPLE:,} values are on the other side, or null when they were not compared"},
            "sampled": {**count, "nullable": True}}), description="join_suggestions only: relationships, then equal names, then guesses, the best match first. Nothing is applied. "
            f"At most {MAX_CANDIDATES} pairs of columns with the same name and {MAX_CANDIDATES} for guesses are compared, shared among the tables before. Columns that cannot be read are left out"),
        timed_out={**flag, "description": "join_suggestions only: the time was up before all these columns were compared. So there can be others, and a matched of null was not compared. A guess is always compared"})
    error = schemas["Error"]["properties"]
    error["path"] = {**text, "description": "Errors in steps: where, as a JSON pointer into steps, such as /filters/all/1/to"}
    error["sql"] = {**text, "description": "Errors in steps that SQLite found: the SQL of the steps, to which position then belongs. Without it, position belongs to the expression at path"}
    error["position"]["description"] = "Where in the SQL, or in the expression at path, counted in characters from 0"
