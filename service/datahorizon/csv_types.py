# SPDX-License-Identifier: GPL-3.0-only
"""Optional hash-bound temporal companion metadata for otherwise untyped CSV."""
import hashlib
import json


def temporal_schema(text, entries):
    return {"version":1,"sha256":hashlib.sha256(text.encode("utf-8")).hexdigest(),"cells":entries}


def companion_digest(schema):
    # Version 1 has only ASCII keys, hex, kind names and small integers.
    data = json.dumps(schema, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(data).hexdigest()


def csv_snapshot(text, entries, rows, columns):
    """Bind the CSV and the optional companion separately, even when ISO text repeats."""
    schema = temporal_schema(text, entries)
    result = dict(csv=text, rows=rows, columns=columns, csv_sha256=schema["sha256"], temporal_sha256=None)
    if entries:
        result.update(temporal_schema=schema, temporal_sha256=companion_digest(schema))
    return result


def valid_csv_snapshot(result, state):
    if not isinstance(result, dict) or result.get("state") != state:
        return False
    text, lines = result.get("csv"), result.get("report")
    rows, columns = result.get("rows"), result.get("columns")
    if (not isinstance(text, str) or not text.endswith("\r\n")
            or not isinstance(lines, list) or not lines or not all(isinstance(line, str) and line for line in lines)
            or type(rows) is not int or type(columns) is not int or min(rows, columns) < 1 or rows*columns > 10_000):
        return False
    try:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        return False
    if result.get("csv_sha256") != digest or "temporal_sha256" not in result:
        return False
    if "temporal_schema" not in result:
        return result["temporal_sha256"] is None
    schema = result["temporal_schema"]
    if (not isinstance(schema, dict) or set(schema) != {"version", "sha256", "cells"}
            or type(schema["version"]) is not int or schema["version"] != 1 or schema["sha256"] != digest
            or not isinstance(schema["cells"], list) or not 1 <= len(schema["cells"]) <= rows*columns):
        return False
    seen = set()
    for entry in schema["cells"]:
        if not isinstance(entry, dict) or set(entry) != {"row", "col", "kind"}:
            return False
        row, col = entry["row"], entry["col"]
        if (type(row) is not int or type(col) is not int or not 1 <= row <= rows or not 1 <= col <= columns
                or entry["kind"] not in ("date", "time", "datetime") or (row, col) in seen):
            return False
        seen.add((row, col))
    return result["temporal_sha256"] == companion_digest(schema)
