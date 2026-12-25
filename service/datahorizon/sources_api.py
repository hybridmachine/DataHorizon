# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for live sources: sheet ranges that SQL reads by name."""
from .live_sources import MAX_COLUMNS, MAX_SOURCES


def install(schemas, actions):
    source = {"type": "string", "minLength": 1, "description": "Source name or ID"}
    sql_name = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$",
                "description": f"SQL name, unique among tables, indexes, sources and views. At most {MAX_SOURCES} sources per workbook"}
    properties = {
        "name": {**sql_name, "description": sql_name["description"] + ". Required when creating a source"},
        "source": {**source, "description": "Present to change an existing source instead of creating one"},
        "reference": {"type": "string", "minLength": 1, "description":
                      "Range whose first row holds the column names, such as Sheet1!A1:E100. It gets a defined name equal to the source name, with _ added if that cannot be a defined name. "
                      "For an existing source, the defined name it created moves to the new range. A name that someone else made is never changed"},
        "defined_name": {"type": "string", "minLength": 1, "description": "Existing range name; its first row holds the column names"},
        "sheet_table": {"type": "string", "minLength": 1, "description": "Name or ID of an Excel-style sheet table"},
        "exclude": {"type": "array", "items": {"type": "string"}, "description":
                    f"Column names to leave out. Without it, an existing source keeps its choice for columns with the same name. A source includes at most {MAX_COLUMNS} columns and 65,536 bytes of column names"},
    }
    actions["source_save"] = ([], properties, {"name": "Sales", "reference": "Sheet1!A1:E100"})
    actions["source_delete"] = (["source"], {"source": source}, {"source": "Sales"})
    column = {"type": "object", "required": ["id", "name"],
              "properties": {"id": {"type": "string", "format": "uuid"}, "name": {"type": "string"}}}
    schemas["LiveSource"] = {
        "type": "object",
        "required": ["id", "name", "sheet_id", "target", "columns", "excluded", "external_ready", "external_reason", "attention", "altered"],
        "properties": {
            "id": {"type": "string", "format": "uuid"},
            "name": sql_name,
            "sheet_id": {"type": "string", "nullable": True, "description": "Null while the source has lost its range"},
            "target": {"type": "object", "required": ["kind", "id"], "properties": {
                "kind": {"type": "string", "enum": ["name", "sheet_table"]}, "id": {"type": "string", "format": "uuid"}}},
            "columns": {"type": "array", "items": column, "description":
                        "Included columns. Every source also has _row (the sheet row) and _errors (cells in the row that hold an error and read as NULL)"},
            "excluded": {"type": "array", "items": {"type": "string"}},
            "external_ready": {"type": "boolean", "description": "Whether other SQLite programs can read the source now"},
            "external_reason": {"type": "string", "nullable": True, "description": "Why other programs cannot read it. SQL run through DataHorizon waits for calculation instead"},
            "attention": {"type": "string", "nullable": True, "description": "Why the source needs attention. It cannot be read until that is fixed"},
            "altered": {"type": "boolean", "description": "Another program changed or deleted its SQLite view. view_restore puts the stored definition back"},
        },
        "description": "A sheet range that SQL reads by name. The workbook file holds it as a read-only SQLite view (native format 18)",
    }
    schemas["Receipt"]["properties"].update(
        source_id={"type": "string", "format": "uuid", "description": "Source created, changed or deleted by this operation"},
        source_notices={"type": "array", "items": {"type": "string"}, "description": "What this edit changed in sources beyond the request, such as a column left out of a full source"},
    )
