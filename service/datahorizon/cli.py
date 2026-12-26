# SPDX-License-Identifier: GPL-3.0-only
"""Managed CLI. Local file mode starts a headless REST service."""

import argparse
import base64
from contextlib import closing, nullcontext
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata
from urllib.parse import quote

from .client import APIError, Client, LocalService, report_scope_lines, write_file
from .conversion_report import place
from .native_paths import conflicts_with_native
from .publication import PublishedFileCleanupError
from .formula import FormulaError, coordinates


def sql_json_value(value):
    if isinstance(value, bytes):
        return {"type": "blob", "base64": base64.b64encode(value).decode("ascii")}
    raise TypeError(f"Unsupported SQL result type: {type(value).__name__}")


def direct_sql_result(db, sql):
    # Python's legacy implicit BEGIN detection does not cover WITH-prefixed
    # writes or DDL. Own one transaction through result serialization/commit.
    blocked = {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT,
               sqlite3.SQLITE_PRAGMA, sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH}
    denied = False

    def authorize(action, *_):
        nonlocal denied
        if action in blocked:
            denied = True
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    with db:
        db.execute("BEGIN")
        db.set_authorizer(authorize)
        try:
            cursor = db.execute(sql)
            output = json.dumps({"mode":"direct", "handlers":False, "rows":cursor.fetchall()},
                                default=sql_json_value, allow_nan=False)
        except sqlite3.DatabaseError as error:
            if denied:
                raise APIError(400, {"code":"UNSUPPORTED_DIRECT_SQL", "outcome":"rejected",
                    "message":"Direct SQL owns its transaction; transaction controls, savepoints, PRAGMA, ATTACH and DETACH are unavailable. Use an independent SQLite tool for these commands."}) from error
            raise
        finally:
            # The CLI's commit/rollback must remain allowed after user SQL.
            db.set_authorizer(None)
    return output


def emit_result(output, result, command, cleanup=None, *, published=None, report_error=None):
    try:
        # Flush here so a buffered pipe failure remains inside outcome handling.
        print(output.replace("\x7f","\\u007f"),flush=True)
    except (OSError,ValueError) as error:
        # Avoid a second failed stdout flush at interpreter shutdown corrupting
        # the structured diagnostic or replacing the exit status with 120.
        try:
            target=sys.stdout.fileno()
            descriptor=os.open(os.devnull,os.O_WRONLY)
            if descriptor!=target:
                try: os.dup2(descriptor,target)
                finally: os.close(descriptor)
        except (OSError,ValueError,AttributeError):
            pass
        diagnostic={"code":"OUTPUT_FAILED","phase":"output","message":str(error)}
        if report_error is not None:
            diagnostic["report_error"] = report_error
        if published is not None:
            diagnostic.update(outcome="committed", path=published["path"], receipt=published)
        elif isinstance(result,dict) and "operation_id" in result and "outcome" in result:
            diagnostic.update(operation_id=result["operation_id"],outcome=result["outcome"],receipt=result)
        elif isinstance(result,dict) and "operation_id" in result:
            diagnostic.update(operation_id=result["operation_id"])
        elif command=="direct-sql":
            diagnostic.update(outcome="committed",mode="direct",handlers=False)
        elif command=="create":
            diagnostic.update(outcome="committed",path=result["path"],workbook_id=result.get("workbook_id"))
        elif command=="snapshot":
            diagnostic.update(outcome=result["outcome"], path=result["path"], receipt=result)
        if cleanup is not None: diagnostic["cleanup_errors"]=[cleanup]
        try: print(json_text(diagnostic),file=sys.stderr,flush=True)
        except OSError: pass  # Neither output channel is available; still fail.
        raise SystemExit(1)
    if report_error is not None:
        diagnostic = dict(report_error, outcome="committed", path=published["path"], receipt=published)
        if cleanup is not None:
            diagnostic.setdefault("cleanup_errors", []).append(cleanup)
        try: print(json_text(diagnostic), file=sys.stderr, flush=True)
        except OSError: pass
        raise SystemExit(1)
    if cleanup is not None:
        try: print(json_text(cleanup),file=sys.stderr,flush=True)
        except OSError: raise SystemExit(1)


SEVERITY_ORDER = ("unevaluable", "omitted", "approximated", "converted")
UNPRINTABLE = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}


def terminal_text(value):
    """Text from a file or the service, safe to print: controls, format characters (including bidi overrides),
    surrogates, private-use, unassigned characters and line/paragraph separators become \\xNN, \\uNNNN or \\UNNNNNNNN."""
    def escape(character):
        point = ord(character)
        if unicodedata.category(character) not in UNPRINTABLE: return character
        return f"\\x{point:02x}" if point < 0x100 else f"\\u{point:04x}" if point < 0x10000 else f"\\U{point:08x}"
    return "".join(escape(character) for character in str(value))


def json_text(value):
    """JSON for a terminal: ensure_ascii escapes everything outside ASCII, and DEL is escaped as well."""
    return json.dumps(value, allow_nan=False).replace("\x7f", "\\u007f")


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def report_text(review):
    """The conversion report grouped for reading: totals by severity, then one line per entry in severity order."""
    entries = review.get("report_entries") or []
    totals = review.get("totals") or {}
    lower_bounds = {entry["severity"] for entry in entries if entry.get("at_least")}
    lines = ["Conversion report: " + ", ".join(
        f"{severity} {'>=' if severity in lower_bounds else ''}{totals.get(severity, 0)}" for severity in SEVERITY_ORDER)]
    # The service's fixed scope statements; one line per entry follows below, in severity order.
    lines += ["  " + line for line in report_scope_lines(review)]
    rank = {severity: index for index, severity in enumerate(SEVERITY_ORDER)}
    for entry in sorted(entries, key=lambda item: rank.get(item["severity"], len(rank))):
        samples = entry.get("samples") or []
        if entry["category"] == "chart.skipped" and samples:
            # Each sample is one chart left out (its name, on its sheet): every one is named, not only the first.
            where = "; " + ", ".join(place(sample) for sample in samples)
            if entry["count"] > len(samples): where += f" and {entry['count'] - len(samples)} more"
        else:
            where = "" if not samples else "; first at " + place(samples[0])
        count = f"{'>=' if entry.get('at_least') else ''}{entry['count']}"
        lines.append(f"  {entry['severity']:<12} {count:>7}  {entry['category']}: {entry['detail']}{where}")
    charts = review.get("charts") or []
    if charts:
        lines.append("Charts:")
        lines += [f"  {chart['name']} on {chart['sheet']} ({chart['type']})" for chart in charts]
    if "sheets" in review:
        lines.append("Sheets:")
        lines += [f"  {sheet['name']}: {plural(sheet['stored_cells'], 'cell')}" for sheet in review["sheets"]]
        lines.append(f"Total: {plural(review['stored_cells'], 'cell')} in {plural(len(review['sheets']), 'sheet')}"
                     + (f", {plural(len(charts), 'chart')}" if charts else ""))
    return "\n".join(terminal_text(line) for line in lines)


def write_report(path, review, keys, overwrite, **protected):
    """Write the report JSON through a temporary sibling; an existing file needs overwrite."""
    data = json.dumps({key: review[key] for key in keys if key in review}, allow_nan=False, indent=2) + "\n"
    write_output("--report-json", path, data.encode("utf-8"), overwrite, **protected)


def same_file(left, right):
    left, right = Path(left).expanduser(), Path(right).expanduser()
    try:
        if os.path.samefile(left, right): return True
    except OSError:
        pass
    try:
        return left.resolve() == right.resolve()
    except OSError:
        return False


def check_output_path(option, path, overwrite, **protected):
    """Refuse an output path that exists (without overwrite) or that names one of the command's own files,
    directly or through a symbolic or hard link."""
    if not path: return
    for label, other in protected.items():
        if not other:
            continue
        if label == "native_workbook" and conflicts_with_native(path, other):
            raise ValueError(f"{option} must not name the native workbook or one of its SQLite recovery files")
        if label != "native_workbook" and same_file(path, other):
            raise ValueError(f"{option} must not name the {label.replace('_', ' ')} ({other})")
    if os.path.lexists(Path(path).expanduser()) and not overwrite:
        raise FileExistsError(f"{option} destination {path} exists; pass --overwrite to replace it")


def check_report_path(path, overwrite, **protected):
    check_output_path("--report-json", path, overwrite, **protected)


def write_output(option, path, data, overwrite, **protected):
    def check():
        check_output_path(option, path, overwrite, **protected)
    check()
    write_file(path, data, overwrite=overwrite, before_publish=check)


def show_progress(label):
    """Progress lines on an interactive stderr only, so redirected error output stays structured."""
    if not sys.stderr.isatty(): return None
    seen = []
    def report(completed, phase):
        if phase and phase not in seen:
            seen.append(phase)
            print(terminal_text(f"{label}: {phase}"), file=sys.stderr, flush=True)
    return report


def structure_progress(book):
    """Print progress on an interactive stderr; stdout still carries the final receipt."""
    if not sys.stderr.isatty():
        return None
    def report(view):
        operation = view["operation_id"]
        phase = view["phase"].replace("_", " ")
        print(terminal_text(f"Operation {operation} (handle {book.info['id']}) {phase}"), file=sys.stderr, flush=True)
    return report


def stop_owned_service_on_termination():
    """An isolated service no longer receives the terminal's signals. Unwind on hangup or
    termination so the owning context stops it, which also cancels a running edit."""
    import signal
    def unwind(number, _frame):
        sys.exit(128 + number)
    for name in ("SIGHUP", "SIGTERM"):
        number = getattr(signal, name, None)
        if number is not None:
            try: signal.signal(number, unwind)
            except (OSError, ValueError): pass


def confirm(question):
    """True on y/yes, False on anything else; None when stdin has nothing to answer with (non-interactive).
    The question goes to stderr, so it is seen when stdout is redirected."""
    print(question + " [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        answer = sys.stdin.readline() if sys.stdin is not None else ""
    except (OSError, ValueError):
        answer = ""
    if not answer:
        print(file=sys.stderr, flush=True)
        return None
    # Echo a piped answer so the transcript reads as asked.
    if not sys.stdin.isatty(): print(terminal_text(answer.strip()), file=sys.stderr, flush=True)
    return answer.strip().lower() in ("y", "yes")


def import_spreadsheet(client, book, args):
    """Prepare, show the report, confirm and apply. The prepared job is cancelled and released unless the import commits."""
    check_report_path(args.report_json, args.overwrite, native_workbook=args.file, import_source=args.source)
    summary = client.prepare_spreadsheet_file(args.source, mode=args.mode, local=args.local, timezone_policy=args.timezone_policy,
                                              date_mode=args.date_mode, progress=show_progress("Preparing"))
    job, receipt = summary["stage_id"], None
    try:
        print(report_text(summary), flush=True)
        if args.report_json:
            write_report(args.report_json, summary, ("format", "mode", "stored_cells", "sheets", "charts", "totals", "report", "scope_lines", "report_entries"),
                         args.overwrite, native_workbook=book.info["path"], import_source=args.source)
        if not args.yes:
            charts = f" with {plural(len(summary['charts']), 'chart')}" if summary.get("charts") else ""
            answer = confirm(f"Import {plural(summary['stored_cells'], 'cell')} into {plural(len(summary['sheets']), 'sheet')}{charts}?")
            if answer is not True:
                body = ({"code": "CONFIRMATION_REQUIRED", "message": "No confirmation on standard input; pass --yes to import without asking. Nothing was imported.", "outcome": "rejected"}
                        if answer is None else {"code": "DECLINED", "message": "Import declined; nothing was imported.", "outcome": "rejected"})
                print(json_text(body), file=sys.stderr, flush=True)
                raise SystemExit(2 if answer is None else 1)
        receipt = book.import_staged(summary, target="add_sheets" if args.add_sheets else "replace_empty")
    finally:
        if receipt is None: client.discard_job(job)  # The service releases the stage only after a successful apply.
    imported = receipt["imported"]
    charts = f" with {plural(imported['charts'], 'chart')}" if imported.get("charts") else ""
    # Charts past the destination's chart limit are not created; the receipt names them.
    left_out = f"; left out at the workbook's chart limit: {', '.join(receipt['charts_left_out'])}" if receipt.get("charts_left_out") else ""
    return terminal_text(f"Imported {plural(imported['cells'], 'cell')} into {plural(imported['sheets'], 'sheet')}{charts}{left_out} "
                         f"(operation {receipt['operation_id']}, state {receipt['state']})"), receipt


def parse_a1_range(text, *, allow_single=False):
    """Parse an A1:B2 range string (or single A1 cell when allow_single=True) into inclusive 1-based (r1, c1, r2, c2)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"Expected an A1:B2 range, got {text!r}")
    if ":" not in text:
        if not allow_single:
            raise ValueError(f"Expected an A1:B2 range, got {text!r}")
        r, c = coordinates(text.strip())
        return r, c, r, c
    left, right = text.split(":", 1)
    r1, c1 = coordinates(left.strip())
    r2, c2 = coordinates(right.strip())
    if r2 < r1 or c2 < c1:
        raise ValueError(f"Range endpoints must be ordered top-left to bottom-right: {text!r}")
    return r1, c1, r2, c2


def _parse_axis_index(token, is_col):
    """Parse a 1-based ASCII row number or 1-based ASCII column number/letters into a 0-based index."""
    import re
    from .formula import MAX_COLS, MAX_ROWS
    token = token.strip()
    if is_col and token and token.isascii() and token.isalpha():
        _, col = coordinates(token.upper() + "1")
        return col - 1
    if not re.fullmatch(r"[1-9][0-9]*", token):
        raise ValueError(f"Invalid {'column' if is_col else 'row'} index: {token!r}")
    value = int(token)
    maximum = MAX_COLS if is_col else MAX_ROWS
    if value > maximum:
        raise ValueError(f"{'Column' if is_col else 'Row'} index must be between 1 and {maximum:,}: {token!r}")
    return value - 1


def _parse_dimension_spec(text, is_col):
    """Parse 'ROW:PX' or 'COL:PX' (1-based) into (index_0based, px)."""
    import re
    if ":" not in text:
        raise ValueError(f"Expected {'COL' if is_col else 'ROW'}:PX, got {text!r}")
    left, right = text.split(":", 1)
    idx = _parse_axis_index(left, is_col)
    right = right.strip()
    if not re.fullmatch(r"[0-9]+", right):
        raise ValueError(f"Pixel size must be an integer: {text!r}")
    return idx, int(right)


def _parse_hide_span(text, is_col):
    """Parse 'N' or 'START:END' (1-based inclusive) into 0-based (start0, end0)."""
    if ":" in text:
        left, right = text.split(":", 1)
        start0 = _parse_axis_index(left, is_col)
        end0 = _parse_axis_index(right, is_col)
    else:
        start0 = end0 = _parse_axis_index(text, is_col)
    if end0 < start0:
        raise ValueError(f"Hidden range endpoints must be ordered: {text!r}")
    return start0, end0


# Managed `sql exec` exit codes (docs/design/managed-sql-plan.md §5.3). Other
# commands keep the historical 0/1 contract.
SQL_EXIT_OK, SQL_EXIT_ERROR, SQL_EXIT_REJECTED, SQL_EXIT_ROLLED_BACK, SQL_EXIT_STALE, SQL_EXIT_UNKNOWN = 0, 1, 2, 3, 4, 5
SQL_PARAMETER_TYPES = ("text", "integer", "number", "boolean", "date", "time", "datetime")
SQL_PARAMETER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
SQL_INTEGER = re.compile(r"[+-]?[0-9]+\Z")
MAX_SQL_BYTES = 1024 * 1024


class SqlInputError(ValueError):
    """Invalid `sql exec` input detected before any request was sent."""


def _sql_parameter_head(text, option):
    name, sep, kind = text.partition(":")
    kind = kind if sep else "text"
    if not SQL_PARAMETER_NAME.match(name):
        raise SqlInputError(f"{option} {text!r}: parameter names use ASCII letters, digits and underscores, start with a letter, and omit the leading colon")
    if kind not in SQL_PARAMETER_TYPES:
        raise SqlInputError(f"{option} {text!r}: type must be one of {', '.join(SQL_PARAMETER_TYPES)}")
    return name, kind


def sql_parameter_value(name, kind, raw):
    """Convert one --param VALUE to its typed JSON value; dates/times stay ISO text for the service to validate."""
    if kind == "integer":
        if not SQL_INTEGER.match(raw.strip()):
            raise SqlInputError(f"--param {name}: integer value {raw!r} is not a whole number")
        return int(raw)
    if kind == "number":
        try:
            number = float(raw)
        except ValueError:
            number = math.nan
        if not math.isfinite(number) or "_" in raw:
            raise SqlInputError(f"--param {name}: number value {raw!r} must be a finite dot-decimal number")
        return number
    if kind == "boolean":
        lowered = raw.strip().lower()
        if lowered not in ("true", "false"):
            raise SqlInputError(f"--param {name}: boolean value must be true or false")
        return lowered == "true"
    if kind in ("date", "time", "datetime") and not raw:
        raise SqlInputError(f"--param {name}: {kind} value must be ISO text; use --null-param {name}:{kind} for NULL")
    return raw


def sql_parameters(params, null_params):
    """Parse repeatable --param NAME[:TYPE]=VALUE and --null-param NAME[:TYPE] into declarations and values."""
    declarations, values = [], {}
    for text in params:
        head, sep, raw = text.partition("=")
        if not sep:
            raise SqlInputError(f"--param {text!r}: expected NAME[:TYPE]=VALUE")
        name, kind = _sql_parameter_head(head, "--param")
        if name in values:
            raise SqlInputError(f"Parameter {name!r} is declared more than once")
        declarations.append({"name": name, "type": kind, "nullable": False})
        values[name] = sql_parameter_value(name, kind, raw)
    for text in null_params:
        if "=" in text:
            raise SqlInputError(f"--null-param {text!r}: expected NAME[:TYPE] without a value")
        name, kind = _sql_parameter_head(text, "--null-param")
        if name in values:
            raise SqlInputError(f"Parameter {name!r} is declared more than once")
        declarations.append({"name": name, "type": kind, "nullable": True})
        values[name] = None
    if len(declarations) > 64:
        raise SqlInputError("At most 64 named parameters")
    return declarations, values


def sql_statement(args):
    if args.sql_file is not None:
        try:
            with open(Path(args.sql_file).expanduser(), "rb") as source:
                data = source.read(MAX_SQL_BYTES + 1)
        except OSError as error:
            raise SqlInputError(f"--file {args.sql_file}: {error.strerror or error}") from error
        try:
            sql = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise SqlInputError(f"--file {args.sql_file}: SQL must be UTF-8 text") from error
    else:
        sql = args.sql
        data = sql.encode("utf-8", "surrogatepass")
    if len(data) > MAX_SQL_BYTES:
        raise SqlInputError("SQL exceeds 1 MiB")
    if not sql.strip():
        raise SqlInputError("SQL is empty")
    return sql


def sql_exit_code(error):
    """Map a failed `sql exec` to its documented outcome code."""
    if isinstance(error, SqlInputError):
        return SQL_EXIT_REJECTED
    body = getattr(error, "body", None)
    if not isinstance(body, dict):
        return SQL_EXIT_ERROR
    code = body.get("code") if isinstance(body.get("code"), str) else ""
    if body.get("outcome") == "unknown" or code == "OUTCOME_UNKNOWN":
        return SQL_EXIT_UNKNOWN
    if code.startswith("STALE") or code == "CONFLICT":
        return SQL_EXIT_STALE
    if body.get("outcome") == "rolled_back":
        return SQL_EXIT_ROLLED_BACK
    if isinstance(error, APIError) or body.get("outcome") == "rejected":
        return SQL_EXIT_REJECTED
    return SQL_EXIT_ERROR


def _sql_table_lines(summary):
    lines = []
    for table in summary.get("tables") or []:
        lines.append(terminal_text(
            f"  {table.get('table_name', table.get('table_id', '?'))}: "
            f"{table.get('inserted', 0)} inserted, {table.get('updated', 0)} updated, "
            f"{table.get('deleted', 0)} deleted ({plural(table.get('net_rows', 0), 'net row')})"))
    return lines


def _sql_returning_lines(returning):
    if not isinstance(returning, dict):
        return []
    columns = [str(column.get("name", column)) if isinstance(column, dict) else str(column) for column in returning.get("columns") or []]
    rows = returning.get("rows") or []
    lines = [terminal_text(f"RETURNING {plural(len(rows), 'row')}" + (" (truncated)" if returning.get("truncated") else "") + ":")]
    # terminal_text escapes tabs, so columns use a visible separator. Strings are
    # JSON-quoted so an empty string stays distinct from SQL NULL.
    if columns:
        lines.append("  " + " | ".join(terminal_text(column) for column in columns))
    for row in rows:
        values = row.get("values", row) if isinstance(row, dict) else row
        lines.append("  " + " | ".join("NULL" if value is None else terminal_text(json.dumps(value, ensure_ascii=False, allow_nan=False)) for value in values))
    return lines


def sql_text(result, dry_run):
    """Human-readable `sql exec` summary; --json prints the complete response instead."""
    summary = (result.get("summary") if dry_run else result.get("sql_summary")) or {}
    net = summary.get("net_rows", 0)
    if dry_run:
        head = ("Preview only (rolled back): " + plural(net, "net row") + " would change. "
                + ("Apply is allowed." if result.get("can_apply") else "Apply is blocked; review the report."))
    else:
        head = f"SQL change {result.get('outcome', 'committed')}: {plural(net, 'net row')} (operation {result.get('operation_id')})"
    lines = [terminal_text(head)]
    if summary:
        lines.append(terminal_text(f"{summary.get('inserted', 0)} inserted, {summary.get('updated', 0)} updated, {summary.get('deleted', 0)} deleted"))
    lines.extend(_sql_table_lines(summary))
    lines.extend(_sql_returning_lines(result.get("returning")))
    for note in result.get("report") or []:
        lines.append(terminal_text(str(note)))
    if dry_run and result.get("review_digest"):
        lines.append(terminal_text(f"review_digest: {result['review_digest']}"))
    return "\n".join(lines)


def query_rows(book, job):
    """Read every page of a completed query or view."""
    rows, columns, offset = [], [column["id"] for column in job["result"]["columns"]], 0
    while offset is not None:
        page = book.query(job["job_id"], "page", offset=offset, columns=columns)
        rows.extend(page["rows"])
        offset = page["next_offset"]
    return rows


def sort_key(text):
    """Return the sort entry of COLUMN, COLUMN:asc or COLUMN:desc."""
    column, _, direction = text.rpartition(":")
    return dict(column=column, direction=direction.lower()) if column and direction.lower() in ("asc", "desc") else dict(column=text, direction="asc")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="Attach to an existing localhost REST service at this base URL instead of starting one; reads the bearer token from the DATAHORIZON_TOKEN environment variable")
    parser.add_argument("--approve-code",action="append",default=[],help="Exact operator-approved workbook UUID:code SHA256 for an owned service (repeatable)")
    parser.add_argument("--handler", help="Explicit trusted hook activation for an owned local service: path to a service-side on_change Python file")
    parser.add_argument("--readonly", action="store_true", help="Open the workbook read-only; with direct-sql, open the SQLite file in read-only mode")
    parser.add_argument("--repair",action="store_true",help="Restricted managed relationship repair handle")
    parser.add_argument("file", help="Native workbook path (for example book.dhwb), given before the command; always required, although format-preview, cancel-operation and operation-status --handle never open it")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create", help="Create a new native workbook at FILE and print its workbook info JSON")
    commands.add_parser("info", help="Open FILE and print its workbook info JSON")
    code=commands.add_parser('code',help='Inspect inert modules; save reads JSON name/source/macros/fingerprint from stdin')
    code.add_argument('code_action',choices=['read','save','delete'],help='read shows workbook code (or one module); save creates or updates a module from stdin JSON; delete removes a module')
    code.add_argument('module',nargs='?',help='Module ID: limits read to one module, makes save update that module, and is required for delete')
    code.add_argument('--fingerprint',help='Current workbook code fingerprint from code read; required for delete')
    sources=commands.add_parser('sources',help='List/manage sheet ranges that SQL reads by name')
    sources.add_argument('sources_action',choices=['read','save','delete'],help='read lists sources with their columns; save creates or changes one; delete removes one and keeps the sheet data')
    sources.add_argument('source',nargs='?',help='Source name or ID: makes save change that source; required for delete')
    sources.add_argument('--name',help='SQL name of the source; required to create one')
    sources.add_argument('--reference',help='Range whose first row holds the column names, such as Sheet1!A1:E100')
    sources.add_argument('--defined-name',help='Existing range name to read')
    sources.add_argument('--sheet-table',help='Excel-style sheet table to read')
    sources.add_argument('--exclude',action='append',metavar='COLUMN',help='Column to leave out; repeat for more')
    views=commands.add_parser('views',help='List/manage saved views: queries that every SQLite program can read')
    views.add_argument('views_action',choices=['list','read','rows','preview','save','delete','restore','review','steps','first-rows','check-joins','suggest-joins'],help='list shows the views; read prints one with its SQL; rows prints or exports its rows, where freshness is current, out_of_date, or checking while arrays are calculated and nobody knows yet; preview checks SQL without saving; steps prints the wizard steps of a view, --sql or --file, or the SQL for a JSON object of steps from stdin; first-rows prints the first 100 rows of a view, --sql or --file; check-joins says which rows the joins of steps from stdin repeat; suggest-joins takes a JSON list of data from stdin and says what could connect the last entry, where timed_out means that there was no time to compare all columns; save creates or changes a view; restore writes a view again that another program changed; review checks a JSON object with digest and fixes from stdin, against the running service that asked for them (--url)')
    views.add_argument('view',nargs='?',help='View name or ID: makes save and preview change that view; required for read, rows, delete and restore')
    views.add_argument('--name',help='SQL name of the view; required to create one')
    view_sql=views.add_mutually_exclusive_group()
    view_sql.add_argument('--sql',help='The SELECT of the view')
    view_sql.add_argument('--file',dest='sql_file',metavar='PATH',help='Read the SELECT from a UTF-8 file')
    view_sql.add_argument('--from-query',metavar='QUERY',help='Convert this saved query, which is deleted afterwards. Charts that read it then read the view')
    views.add_argument('--source',help='restore: a source instead of a view')
    views.add_argument('--sort',action='append',default=[],metavar='COLUMN[:desc]',help='rows: sort by this column; repeat for more. Without it, the rows come in the order of the view')
    views.add_argument('--export',choices=['csv','xlsx','ods'],help='rows: export all rows in this format instead of printing them')
    views.add_argument('--output',help='rows --export: write the exported file to this path instead of printing it as JSON')
    views.add_argument('--overwrite',action='store_true',help='Replace an existing --output file')
    views.add_argument('--view-review',metavar='JSON',help='save and delete: digest and fixes, the answer to VIEW_REVIEW_REQUIRED. Give it as the field view_review in the JSON of the apply command for any other edit')
    names=commands.add_parser('names',help='Inspect/manage defined names (workbook/sheet-scoped, range/expression); save accepts flags or JSON from stdin; delete takes name_id')
    names.add_argument('names_action',choices=['read','save','delete'],help='read lists names; save creates or updates one from flags (or from a JSON object on stdin when no flags are given); delete removes one')
    names.add_argument('name_id',nargs='?',help='Name ID: makes save update that name; required for delete')
    names.add_argument('--name',help='Defined name; read returns only this name, save creates or updates it')
    names.add_argument('--reference',help='Range reference for a range name, such as Sheet1!A1:B10')
    names.add_argument('--formula',help='Formula text for an expression name')
    names.add_argument('--kind',choices=['range','expression'],help='Name kind: range (a cell reference) or expression (a formula)')
    names.add_argument('--scope-sheet',help='Sheet that scopes the name (omit for workbook scope); read lists only names in this scope')
    names.add_argument('--hidden',action=argparse.BooleanOptionalAction,default=None,help='Mark the name hidden (--no-hidden makes it visible)')
    names.add_argument('--comment',help='Comment stored with the name')
    names.add_argument('--base-sheet',help='Sheet that relative references in the name are anchored to')
    names.add_argument('--base-row',type=int,help='1-based row that relative references in the name are anchored to')
    names.add_argument('--base-col',type=int,help='1-based column that relative references in the name are anchored to')
    names.add_argument('--exclude-hidden',action='store_true',help='read: leave out hidden names')
    stables_cmd=commands.add_parser('sheet-tables',help='Inspect native Excel sheet tables and standalone AutoFilters')
    stables_cmd.add_argument('--sheet',help='Only tables and AutoFilters on this sheet')
    stables_cmd.add_argument('--name',help='Only the sheet table with this name')
    stables_cmd.add_argument('--table-id',help='Only the sheet table with this ID')
    stsave_cmd=commands.add_parser('sheet-table-save',help='Create, update, or rename a native Excel sheet table')
    stsave_cmd.add_argument('--table-id',help='ID of an existing sheet table to update or rename; omit to create a table')
    stsave_cmd.add_argument('--sheet',default=None,help='Sheet that holds the table')
    stsave_cmd.add_argument('--name',help='Table name; with --table-id, the new name')
    stsave_cmd.add_argument('--range',help='1-based A1 range such as A1:D10')
    stsave_cmd.add_argument('--header-row',action=argparse.BooleanOptionalAction,default=None,help='Whether the first row of the range is a header row')
    stsave_cmd.add_argument('--no-header',dest='header_row',action='store_false',help='Same as --no-header-row')
    stsave_cmd.add_argument('--totals-row',action=argparse.BooleanOptionalAction,default=None,help='Whether the last row of the range is a totals row')
    stsave_cmd.add_argument('--auto-filter',action=argparse.BooleanOptionalAction,default=None,help='Whether the table shows AutoFilter buttons')
    stsave_cmd.add_argument('--columns-json',help='JSON array of table column definitions (derived from the header cells on create when omitted)')
    stsave_cmd.add_argument('--filters-json',help='JSON array of AutoFilter column criteria')
    stsave_cmd.add_argument('--style-json',help='JSON table style object')
    stsave_cmd.add_argument('--json-stdin',action='store_true',help='Read complete sheet_table_save payload from stdin')
    stdel_cmd=commands.add_parser('sheet-table-delete',help='Delete a native Excel sheet table by --table-id or --name')
    stdel_cmd.add_argument('--table-id',help='ID of the sheet table to delete')
    stdel_cmd.add_argument('--name',help='Name of the sheet table to delete')
    stdel_cmd.add_argument('--sheet',default=None,help='Sheet that holds the table')
    afset_cmd=commands.add_parser('auto-filter-set',help='Set or update a standalone worksheet AutoFilter (A1:D20)')
    afset_cmd.add_argument('range',help='1-based A1 range the AutoFilter covers, such as A1:D20')
    afset_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    afset_cmd.add_argument('--filters-json',help='JSON array of AutoFilter column criteria')
    afclr_cmd=commands.add_parser('auto-filter-clear',help='Clear the standalone worksheet AutoFilter on a sheet')
    afclr_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    att_cmd=commands.add_parser('attachments',help='List cell attachments (hyperlinks, comment threads, rich text) with pagination')
    att_cmd.add_argument('--sheet',default=None,help='Only attachments on this sheet (required with --range)')
    att_cmd.add_argument('--kind',choices=['hyperlink','comment','rich_text'],default=None,help='Only attachments of this kind')
    att_cmd.add_argument('--range',default=None,help='Only attachments inside this 1-based A1 cell or range, such as A1:C5 (requires --sheet)')
    att_res_group=att_cmd.add_mutually_exclusive_group()
    att_res_group.add_argument('--resolved',dest='resolved_only',action='store_true',help='Only resolved comment threads')
    att_res_group.add_argument('--unresolved',dest='unresolved_only',action='store_true',help='Only unresolved comment threads')
    att_cmd.add_argument('--limit',type=int,default=200,help='Maximum attachments per page (1-1000, default 200)')
    att_cmd.add_argument('--after',default=None,help='JSON cursor object copied from a previous page next_cursor')
    hlset_cmd=commands.add_parser('hyperlink-set',help='Set or update a hyperlink on a cell')
    hlset_cmd.add_argument('cell',help='1-based A1 cell address, such as A1')
    hlset_cmd.add_argument('target',help='Hyperlink target (http/https URL, mailto:, internal location, or stored-only file/UNC path)')
    hlset_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    hlset_cmd.add_argument('--target-kind',choices=['url','mailto','location','file'],default=None,help='Explicit target kind (inferred when omitted)')
    hlset_cmd.add_argument('--display',default=None,help='Optional display text metadata')
    hlset_cmd.add_argument('--tooltip',default=None,help='Optional hover tooltip text')
    hlset_cmd.add_argument('--write-display-if-blank',action='store_true',help='Write display (or target) into the cell if it is blank')
    hldel_cmd=commands.add_parser('hyperlink-delete',help='Delete hyperlinks on a cell or range (A1 or A1:C5)')
    hldel_cmd.add_argument('target',help='1-based A1 cell or range, such as A1 or A1:C5')
    hldel_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    cadd_cmd=commands.add_parser('comment-add',help='Add a comment (or append a reply) on a cell')
    cadd_cmd.add_argument('cell',help='1-based A1 cell address, such as A1')
    cadd_cmd.add_argument('text',help='Comment text')
    cadd_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    cadd_cmd.add_argument('--author',default='',help='Author display name')
    cadd_cmd.add_argument('--reply',action='store_true',help='Require an existing thread and append a reply')
    cedit_cmd=commands.add_parser('comment-edit',help='Edit an existing comment entry on a cell')
    cedit_cmd.add_argument('cell',help='1-based A1 cell address, such as A1')
    cedit_cmd.add_argument('entry_id',help='UUID of the comment entry to edit')
    cedit_cmd.add_argument('text',help='Replacement comment text')
    cedit_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    cdel_cmd=commands.add_parser('comment-delete',help='Delete a comment thread or single entry on a cell')
    cdel_cmd.add_argument('cell',help='1-based A1 cell address, such as A1')
    cdel_cmd.add_argument('--entry-id',default=None,help='UUID of one entry to delete (omit to delete the whole thread)')
    cdel_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    cres_cmd=commands.add_parser('comment-resolve',help='Resolve or reopen a comment thread on a cell')
    cres_cmd.add_argument('cell',help='1-based A1 cell address, such as A1')
    cres_group=cres_cmd.add_mutually_exclusive_group()
    cres_group.add_argument('--resolved',dest='resolved',action='store_true',default=True,help='Mark the comment thread resolved (default)')
    cres_group.add_argument('--reopen',dest='resolved',action='store_false',help='Reopen a resolved comment thread')
    cres_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    rtset_cmd=commands.add_parser('rich-text-set',help='Set character-level rich-text runs on a plain text cell')
    rtset_cmd.add_argument('cell',help='1-based A1 cell address, such as A1')
    rtset_cmd.add_argument('--runs',required=True,help='JSON array of runs [{start, end, style}, ...]')
    rtset_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    rtclr_cmd=commands.add_parser('rich-text-clear',help='Clear rich-text runs on a cell or range (A1 or A1:C5)')
    rtclr_cmd.add_argument('target',help='1-based A1 cell or range, such as A1 or A1:C5')
    rtclr_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    for command, description in (("fixed-array-set", "Create or replace a complete fixed array"),
                                 ("fixed-array-delete", "Clear a complete fixed array and retain styles")):
        array_cmd = commands.add_parser(command, help=description)
        array_cmd.add_argument("target", help="Complete range such as C1:C3, or one cell")
        if command == "fixed-array-set":
            array_cmd.add_argument("formula", help="Formula beginning with =")
        array_cmd.add_argument("--sheet", default="Sheet1", help="Sheet name")
    cf=commands.add_parser("conditional-formats",help="List conditional formatting rules in priority order")
    cf.add_argument("--sheet",help="Filter by sheet")
    filters=cf.add_mutually_exclusive_group()
    filters.add_argument("--cell",help="Filter by cell")
    filters.add_argument("--range",help="Filter by range")
    cf_set=commands.add_parser("conditional-format-set",help="Create or replace a conditional format from JSON")
    cf_set.add_argument("--sheet",default="Sheet1",help="Sheet name")
    cf_set.add_argument("--json-stdin",action="store_true",required=True,help="Read rule, deletion target or IDs from stdin")
    cf_delete=commands.add_parser("conditional-format-delete",help="Delete conditional formats by ID or rectangle from JSON")
    cf_delete.add_argument("--sheet",default="Sheet1",help="Sheet name")
    cf_delete.add_argument("--json-stdin",action="store_true",required=True,help="Read rule, deletion target or IDs from stdin")
    cf_reorder=commands.add_parser("conditional-format-reorder",help="Order all conditional formats by ID from JSON")
    cf_reorder.add_argument("--sheet",default="Sheet1",help="Sheet name")
    cf_reorder.add_argument("--json-stdin",action="store_true",required=True,help="Read rule, deletion target or IDs from stdin")
    val_cmd=commands.add_parser('validations',help='List data validation rules, optionally filtered by sheet, cell, or range')
    val_cmd.add_argument('--sheet',default=None,help='Only rules on this sheet')
    val_filter_group=val_cmd.add_mutually_exclusive_group()
    val_filter_group.add_argument('--cell',default=None,help='Only rules covering this 1-based A1 cell, such as A2')
    val_filter_group.add_argument('--range',default=None,help='Only rules intersecting this 1-based A1 cell or range, such as A2:C10')
    vch_cmd=commands.add_parser('validation-choices',help='Resolve dropdown choices for a single validated cell')
    vch_cmd.add_argument('cell',help='1-based A1 cell address, such as A2')
    vch_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    vch_cmd.add_argument('--limit',type=int,default=256,help='Maximum choices to return (1-1000, default 256)')
    vaud_cmd=commands.add_parser('validation-audit',help='Audit cells against data validation rules with bounded pagination')
    vaud_cmd.add_argument('--sheet',default=None,help='Only audit cells on this sheet')
    vaud_cmd.add_argument('--range',default=None,help='Only audit cells inside this 1-based A1 cell or range, such as A2:C10')
    vaud_cmd.add_argument('--rule-id',default=None,help='Only audit cells governed by this rule UUID')
    vaud_cmd.add_argument('--limit',type=int,default=200,help='Maximum violations per page (1-1000, default 200)')
    vaud_cmd.add_argument('--after',default=None,help='JSON cursor object copied from a previous page next_cursor')
    vset_cmd=commands.add_parser('validation-set',help='Create or update a data validation rule from flags or --json-stdin')
    vset_cmd.add_argument('--sheet',default=None,help='Sheet name (default Sheet1)')
    vset_cmd.add_argument('--range',action='append',default=[],help='1-based A1 cell or range, such as A2:A10 (repeatable)')
    vset_cmd.add_argument('--type',dest='rule_type',choices=['any','whole','decimal','list','date','time','text_length','custom'],default=None,help='Validation rule type')
    vset_cmd.add_argument('--operator',choices=['between','not_between','equal','not_equal','greater_than','less_than','greater_than_or_equal','less_than_or_equal'],default=None,help='Comparison operator (for whole, decimal, date, time, text_length)')
    vset_cmd.add_argument('--formula1',default=None,help='First bound literal, inline list, or formula starting with =')
    vset_cmd.add_argument('--formula2',default=None,help='Second bound literal or formula (required for between and not_between)')
    vset_cmd.add_argument('--anchor',default=None,help='Optional 1-based A1 base cell for relative formulas, such as A2')
    vset_cmd.add_argument('--allow-blank',action=argparse.BooleanOptionalAction,default=None,help='Allow blank cells (default --allow-blank)')
    vset_cmd.add_argument('--show-dropdown',action=argparse.BooleanOptionalAction,default=None,help='Show in-cell dropdown for list rules (default --show-dropdown)')
    vset_cmd.add_argument('--show-input-message',action=argparse.BooleanOptionalAction,default=None,help='Show input prompt message on cell selection (default --no-show-input-message)')
    vset_cmd.add_argument('--prompt-title',default=None,help='Optional input prompt title (at most 64 characters)')
    vset_cmd.add_argument('--prompt',default=None,help='Optional input prompt body (at most 1,024 characters)')
    vset_cmd.add_argument('--show-error-message',action=argparse.BooleanOptionalAction,default=None,help='Show error alert on invalid input (default --show-error-message)')
    vset_cmd.add_argument('--error-style',choices=['stop','warning','information'],default=None,help='Error alert style: stop (default), warning, or information')
    vset_cmd.add_argument('--error-title',default=None,help='Optional error alert title (at most 64 characters)')
    vset_cmd.add_argument('--error',default=None,help='Optional error alert message (at most 1,024 characters)')
    vset_cmd.add_argument('--rule-id',default=None,help='Optional canonical UUID to create with an explicit ID or update an existing rule in place')
    vset_cmd.add_argument('--json-stdin',action='store_true',help='Read complete validation_set payload from stdin')
    vdel_cmd=commands.add_parser('validation-delete',help='Delete a data validation rule by --rule-id or clear rules over --range')
    vdel_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    vdel_target=vdel_cmd.add_mutually_exclusive_group()
    vdel_target.add_argument('--rule-id',default=None,help='UUID of the specific validation rule to delete')
    vdel_target.add_argument('--range',default=None,help='1-based A1 cell or range to clear validation from, such as A2 or A2:A10')
    charts=commands.add_parser('charts',help='Charts: list, create/update read JSON from stdin, delete, suggest, resolve, render')
    charts.add_argument('charts_action',choices=['list','create','update','delete','suggest','resolve','render'],help='list charts; create or update from stdin JSON; delete; suggest a chart for a range or table; resolve chart data; render to SVG')
    charts.add_argument('chart_id',nargs='?',help='Chart ID; required for update, delete, resolve and render; filters list')
    charts.add_argument('--sheet',help='Sheet to list, create on (default Sheet1) or suggest from')
    charts.add_argument('--r1',type=int,help='suggest: 1-based first row of the source range')
    charts.add_argument('--c1',type=int,help='suggest: 1-based first column of the source range')
    charts.add_argument('--r2',type=int,help='suggest: 1-based last row of the source range')
    charts.add_argument('--c2',type=int,help='suggest: 1-based last column of the source range')
    charts.add_argument('--type',default='column',help='suggest: chart type to suggest (default column)')
    charts.add_argument('--table',help='suggest: structured table to chart instead of a cell range')
    charts.add_argument('--view',help='suggest: view to chart instead of a cell range')
    charts.add_argument('--width',type=int,help='render: width in pixels (required for render)')
    charts.add_argument('--height',type=int,help='render: height in pixels (required for render)')
    charts.add_argument('--svg-out',help='render: write the SVG to this file instead of including it in the JSON output')
    charts.add_argument('--overwrite',action='store_true',help='Replace an existing --svg-out file')
    bindings=commands.add_parser('bindings',help='Inspect event bindings; save reads JSON event/scope/module/function/fingerprint/required?/binding_id? from stdin; delete takes the binding id and --fingerprint')
    bindings.add_argument('bindings_action',choices=['read','save','delete'],help='read lists event bindings; save creates or updates one from stdin JSON; delete removes one')
    bindings.add_argument('binding_id',nargs='?',help='Binding ID; required for delete')
    bindings.add_argument('--fingerprint',help='Current workbook code fingerprint from code read; required for delete')
    merge_cmd=commands.add_parser('merge',help='Merge a range (A1:C2) on a sheet')
    merge_cmd.add_argument('range',help='1-based A1 range such as A1:C2 (a single cell is rejected)')
    merge_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    merge_cmd.add_argument('--confirm-discard',action='store_true',help='Discard populated non-anchor cells inside the merged range')
    merge_cmd.add_argument('--center',action='store_true',help='Center-align the anchor cell atomically')
    unmerge_cmd=commands.add_parser('unmerge',help='Unmerge any merged ranges intersecting a range (A1:C2)')
    unmerge_cmd.add_argument('range',help='1-based A1 cell or range, such as B2 or A1:C2')
    unmerge_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    merges_cmd=commands.add_parser('merges',help='List merged ranges on a sheet (optionally intersecting --range A1:Z50)')
    merges_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    merges_cmd.add_argument('--range',help='Only merged ranges intersecting this 1-based A1 cell or range')
    shide_cmd=commands.add_parser('sheet-hide',help='Hide a worksheet (rejects hiding the last visible sheet)')
    shide_cmd.add_argument('sheet',help='Name of the sheet to hide')
    sunhide_cmd=commands.add_parser('sheet-unhide',help='Unhide a hidden worksheet')
    sunhide_cmd.add_argument('sheet',help='Name of the sheet to show')
    scolor_cmd=commands.add_parser('sheet-tab-color',help='Set a worksheet tab color (#RRGGBB) or clear/none to remove')
    scolor_cmd.add_argument('sheet',help='Sheet name')
    scolor_cmd.add_argument('color',help='Tab color as #RRGGBB, or clear or none to remove it')
    sfreeze_cmd=commands.add_parser('sheet-freeze',help='Set frozen rows and/or columns on a sheet (0 to unfreeze)')
    sfreeze_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    sfreeze_cmd.add_argument('--rows',type=int,help='Number of top rows to freeze (0 unfreezes rows)')
    sfreeze_cmd.add_argument('--columns',type=int,help='Number of left columns to freeze (0 unfreezes columns)')
    sdim_cmd=commands.add_parser('sheet-dimensions',help='Update sheet default sizes, row heights, column widths, or hidden rows/columns (1-based coordinates)')
    sdim_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    sdim_cmd.add_argument('--default-row-height',type=int,help='Default row height in pixels')
    sdim_cmd.add_argument('--default-column-width',type=int,help='Default column width in pixels')
    sdim_cmd.add_argument('--row-height',action='append',default=[],help='1-based ROW:PX (repeatable)')
    sdim_cmd.add_argument('--column-width',action='append',default=[],help='1-based COL:PX, e.g. B:160 or 2:160 (repeatable)')
    sdim_cmd.add_argument('--hide-rows',action='append',default=[],help='1-based ROW or START:END to hide (repeatable)')
    sdim_cmd.add_argument('--unhide-rows',action='store_true',help='Clear all hidden rows on the sheet')
    sdim_cmd.add_argument('--hide-columns',action='append',default=[],help='1-based COL or START:END to hide (repeatable)')
    sdim_cmd.add_argument('--unhide-columns',action='store_true',help='Clear all hidden columns on the sheet')
    sdim_cmd.add_argument('--json-stdin',action='store_true',help='Read a complete presentation JSON payload from stdin')
    sstyles_cmd=commands.add_parser('sheet-styles',help='Read RLE row and column default styles for a sheet')
    sstyles_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    set_sstyles_cmd=commands.add_parser('set-sheet-styles',help='Set or replace row/column default styles (style JSON on stdin or --style-json)')
    set_sstyles_cmd.add_argument('axis',choices=['row','column'],help='Apply default styles to whole rows or whole columns')
    set_sstyles_cmd.add_argument('ranges',nargs='+',help='1-based START or START:END (or column letters like B:D)')
    set_sstyles_cmd.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    set_sstyles_cmd.add_argument('--style-json',help='JSON style object (reads stdin when omitted)')
    set_sstyles_cmd.add_argument('--replace',action='store_true',help='Replace existing default styles on target ranges instead of patching')
    fpreview_cmd=commands.add_parser('format-preview',help='Validate and preview an Excel custom number format code on a sample value (no workbook opened)')
    fpreview_cmd.add_argument('--code',required=True,help='Excel number format code')
    fpreview_cmd.add_argument('--value',default=None,help='Sample value (parsed as number/bool/text unless --kind is given)')
    fpreview_cmd.add_argument('--kind',choices=['number','text','boolean','date','time','datetime','blank'],help='Explicit value kind')
    macro=commands.add_parser('macro',help='Invoke one approved atomic macro; JSON scalar arguments on stdin')
    macro.add_argument('module',help='Module that defines the macro')
    macro.add_argument('name',help='Macro name')
    macro.add_argument('--fingerprint',required=True,help='Current workbook code fingerprint from code read')
    macro.add_argument('--operation-id',help='Caller-chosen operation ID, for checking the outcome after an interrupted call (generated when omitted)')
    query=commands.add_parser('query',help='Read-only SQL jobs; run reads JSON stdin and returns the complete frozen result. Later actions require a workbook kept open on --url.')
    query.add_argument('query_action',choices=['run','status','page','cancel','release'],help='run a query to completion; or status, page, cancel or release an existing job (requires --job-id)')
    query.add_argument('--job-id',help='Query job ID: optional for run (generated when omitted), required for other actions')
    query.add_argument('--offset',type=int,default=0,help='page: first result row to return (default 0)')
    query.add_argument('--limit',type=int,default=64,help='page: maximum rows to return (default 64)')
    query.add_argument('--saved',help='run: name of a saved query to run; stdin then holds a JSON object of parameter values')
    query.add_argument('--export',choices=['csv','xlsx','ods'],help='run: export the completed result in this format')
    query.add_argument('--output',help='run --export: write the exported file to this path instead of printing it as JSON')
    query.add_argument('--overwrite',action='store_true',help='Replace an existing --output file')
    sql_cmd=commands.add_parser('sql',help='Managed SQL changes (INSERT/UPDATE/DELETE/UPSERT/RETURNING) on registered tables; Python rules and bindings run on apply')
    sql_actions=sql_cmd.add_subparsers(dest='sql_action',required=True)
    sql_exec=sql_actions.add_parser('exec',help='Preview (--dry-run) or apply one managed SQL statement as an atomic, undoable operation',
        description='Exit codes: 0 committed or dry-run allowed, 1 client/service error, 2 invalid input or rejected (including a dry-run whose Apply is blocked), 3 rolled back by a rule/constraint/hook, 4 stale state or review digest, 5 unknown outcome (inspect --operation-id with the outcome command).')
    sql_source=sql_exec.add_mutually_exclusive_group(required=True)
    sql_source.add_argument('--sql',help='One SQL statement using :name parameters')
    sql_source.add_argument('--file',dest='sql_file',metavar='PATH',help='Read one UTF-8 SQL statement from PATH')
    sql_exec.add_argument('--param',action='append',default=[],metavar='NAME[:TYPE]=VALUE',help='Bind :NAME (repeatable). TYPE is text (default), integer, number, boolean, date, time or datetime')
    sql_exec.add_argument('--null-param',action='append',default=[],metavar='NAME[:TYPE]',help='Bind :NAME to SQL NULL as a nullable parameter (repeatable)')
    sql_exec.add_argument('--dry-run',action='store_true',help='Preview inside a rolled-back savepoint; never commits and never runs Python rules or bindings')
    sql_exec.add_argument('--sample-limit',type=int,default=20,help='--dry-run: maximum before/after sample rows (default 20, at most 100)')
    sql_exec.add_argument('--operation-id',help='Caller-chosen operation ID, for checking the outcome after an interrupted call (generated when omitted)')
    sql_exec.add_argument('--review-digest',help='review_digest from a --dry-run; apply fails as stale if the statement or stored state changed')
    sql_exec.add_argument('--label',help='Custom Undo label')
    sql_exec.add_argument('--json',action='store_true',help='Print the complete preview or receipt JSON instead of a summary')
    view=commands.add_parser('view',help='Native saved definitions; opening does not execute SQL')
    view.add_argument('view_action',choices=['list','read','preview','save','rename','delete'],help='list saved queries; read one; preview or save a definition from stdin JSON; rename; delete')
    view.add_argument('name',nargs='?',help='Saved query name (all actions except list)')
    view.add_argument('--new-name',help='rename: the new saved query name')
    table_export=commands.add_parser('table-export',help='Complete bounded table/filter values export')
    table_export.add_argument('table',help='Structured table name or ID')
    table_export.add_argument('format',choices=['csv','xlsx','ods'],help='Export file format')
    table_export.add_argument('--scope-json',default='{}',help='JSON object of export scope options, such as filters and sort (default {})')
    table_export.add_argument('--output',help='Write the exported file to this path instead of printing it as JSON')
    table_export.add_argument('--overwrite',action='store_true',help='Replace an existing --output file')
    commands.add_parser('tables',help='Inspect native structured table definitions')
    table_create=commands.add_parser('table-create',help='Create a table; read a column-definition array from JSON stdin')
    table_create.add_argument('name',help='New table name')
    table_drop=commands.add_parser('table-drop',help='Drop a table through managed execution; populated tables require --allow-data-loss')
    table_drop.add_argument('table',help='Table name or ID')
    table_drop.add_argument('--allow-data-loss',action='store_true',help='Allow dropping a table that still contains records')
    table_schema=commands.add_parser('table-schema',help='Preview column changes from JSON stdin; --apply performs the reviewed atomic rebuild')
    table_schema.add_argument('table',help='Table name or ID')
    table_schema.add_argument('--apply',action='store_true',help='Apply the previewed schema change instead of only printing the preview')
    record=commands.add_parser('table-records',help='Read or atomically insert/update/delete table records; mutations read JSON stdin')
    record.add_argument('table',help='Table name or ID')
    record.add_argument('record_action',choices=['read','insert','update','delete'],help='read a page of records; insert rows, update edits, or delete record IDs given as a JSON array on stdin')
    record.add_argument('--limit',type=int,default=256,help='read: maximum records per page (default 256; the service lowers the cap for wide tables)')
    record.add_argument('--after',help='read: return records after this record ID')
    record.add_argument('--preview',action='store_true',help='Print the reviewed preview of the change without applying it')
    record.add_argument('--convert-inputs',action='store_true',help='Convert text inputs to the column types through a reviewed preview, then apply')
    relation=commands.add_parser('relationship',help='Create from JSON stdin, drop by name/ID, inspect, or preview/apply orphan repair JSON')
    relation.add_argument('relation_action',choices=['create','drop','inspect','repair'],help='create from stdin JSON; drop; inspect all relationships; repair orphans from stdin JSON (preview unless --apply)')
    relation.add_argument('name',nargs='?',help='Relationship name (create), or name or ID (drop, repair)')
    relation.add_argument('--apply',action='store_true',help='repair: apply the previewed orphan repair')
    browse=commands.add_parser('table-browse',help='Read a full-table sorted/filtered/projected page from JSON stdin')
    browse.add_argument('table',help='Table name or ID')
    index=commands.add_parser('table-index',help='Create an index from JSON stdin, or drop by name/ID')
    index.add_argument('index_action',choices=['create','drop'],help='create from stdin JSON (table, columns, optional unique), or drop')
    index.add_argument('name',help='Index name (create), or name or ID (drop)')
    table_from=commands.add_parser('table-from-range',help='Preview a source selection from JSON stdin; --apply creates the reviewed value snapshot in this session')
    table_from.add_argument('name',help='New table name')
    table_from.add_argument('--apply',action='store_true',help='Create the table from the previewed snapshot instead of only printing the preview')
    commands.add_parser("inspect",help="Inspect a native file read-only without code activation or repair")
    snapshot = commands.add_parser("snapshot", help="Save a native workbook copy using SQLite backup")
    snapshot.add_argument("destination", help="New path on the service host. Existing files are never replaced.")
    read = commands.add_parser("read", help="Read one cell and print the range JSON")
    read.add_argument("address", help="A1-style cell address, such as B2")
    read.add_argument("--sheet", default="Sheet1", help="Sheet name (default Sheet1)")
    read.add_argument("--calculation", default="fresh", choices=["fresh", "cached"], help="fresh (default) waits up to 2 seconds for pending formula results; cached returns stored results immediately")
    write = commands.add_parser("set", help="Write one cell's input: a value, or a formula starting with =")
    write.add_argument("address", help="A1-style cell address, such as B2")
    write.add_argument("source", help="Cell input as typed; a leading = makes a formula")
    write.add_argument("--kind", default="auto", choices=["auto", "text", "number", "boolean", "null", "date", "time", "datetime", "error"], help="How to interpret SOURCE (default auto: detect from the text)")
    write.add_argument("--sheet", default="Sheet1", help="Sheet name (default Sheet1)")
    write.add_argument("--locale",choices=["invariant","en_US","de_DE","fr_FR"], help="Parse SOURCE with this locale's number and date conventions")
    write.add_argument("--timezone-policy",choices=["reject","utc"],default="reject", help="Timestamps with a UTC offset: reject them (default) or normalize them to UTC")
    apply = commands.add_parser("apply", help="Read a complete managed operation JSON object from stdin")
    apply.add_argument("--sheet", default="Sheet1", help="Sheet used when the operation JSON has no sheet (default Sheet1)")
    apply.add_argument("--confirm-large-structure", action="store_true",
                       help="Approve background execution of this structural edit and clearing Undo and Redo")
    outcome = commands.add_parser("outcome", help="Print the durable outcome receipt of an earlier operation")
    outcome.add_argument("operation_id", help="Operation ID from an earlier receipt or --operation-id")
    status = commands.add_parser("operation-status", help="Check large structural edit progress or its final outcome")
    status.add_argument("operation_id", help="Operation ID to check")
    status.add_argument("--handle", help="Check a running job using an existing handle on the --url service")
    cancel=commands.add_parser('cancel-operation',help='Request cancellation; inspect outcome before deciding whether data committed')
    cancel.add_argument('operation_id',help='Operation ID to cancel')
    cancel.add_argument('--handle',help='An existing handle in --url service; cancellation must not wait for a new open')
    calc_cmd = commands.add_parser("calculation", help="Inspect stored calculation status or wait for calculation to finish")
    calc_cmd.add_argument("calculation_action", choices=["status", "wait"], help="status reports calculation state; wait blocks until the target is calculated or --timeout passes")
    calc_cmd.add_argument("--timeout", type=float, default=None, help="Wait timeout in seconds (0-30; default 2.0)")
    calc_cmd.add_argument("--sheet", help="Optional target sheet for calculation wait")
    calc_cmd.add_argument("--r1", type=int, help="wait: 1-based first row of the target range")
    calc_cmd.add_argument("--c1", type=int, help="wait: 1-based first column of the target range")
    calc_cmd.add_argument("--r2", type=int, help="wait: 1-based last row of the target range")
    calc_cmd.add_argument("--c2", type=int, help="wait: 1-based last column of the target range")
    calc_cmd.add_argument("--expected-state", help="wait: workbook state token from an earlier response; the wait is rejected if the workbook has changed since")
    calc_cmd.add_argument("--recalculate", action="store_true", help="Advance the session UTC clock and recheck volatile formulas")
    calculate=commands.add_parser('calculate',help='Calculate one bounded range as a background job and wait for its snapshot')
    calculate.add_argument('--sheet',default='Sheet1',help='Sheet name (default Sheet1)')
    calculate.add_argument('--r1',type=int,default=1,help='1-based first row (default 1)')
    calculate.add_argument('--c1',type=int,default=1,help='1-based first column (default 1)')
    calculate.add_argument('--r2',type=int,default=32,help='1-based last row (default 32)')
    calculate.add_argument('--c2',type=int,default=16,help='1-based last column (default 16)')
    job=commands.add_parser('job',help='Durable reviewed operation jobs; create/append/start/resume read JSON stdin; execution waits for a terminal outcome')
    job.add_argument('job_action',choices=['create','append','seal','status','start','resume','cancel','release'],help='Job step; create, append, start and resume read a JSON object from stdin')
    job.add_argument('--job-id',help='Job ID: optional for create (generated when omitted), required for other actions')
    job.add_argument('--offset',type=int,default=0,help='status: first job item to list (default 0)')
    job.add_argument('--limit',type=int,default=100,help='status: maximum job items to list (default 100)')
    spreadsheet_import=commands.add_parser('import-spreadsheet',help='Prepare a whole .xlsx/.ods workbook, print its conversion report, and import it after confirmation')
    spreadsheet_import.add_argument('source',help='The .xlsx or .ods file to import')
    spreadsheet_import.add_argument('--mode',choices=['formulas','mixed','values'],default='mixed',
        help='mixed (the default, as the desktop preselects): formulas DataHorizon can evaluate stay formulas, the rest take their cached values; '
             'formulas keeps every formula (the REST default); values keeps cached values only')
    spreadsheet_import.add_argument('--add-sheets',action='store_true',help='Add the sheets after the existing ones instead of filling an empty workbook')
    spreadsheet_import.add_argument('--local',action='store_true',help='Let a service on this machine read SOURCE by path instead of uploading it')
    spreadsheet_import.add_argument('--report-json',help='Also write the full conversion report as JSON to this path')
    spreadsheet_import.add_argument('--yes',action='store_true',help='Import without asking for confirmation')
    spreadsheet_import.add_argument('--timezone-policy',choices=['reject','utc'],default='reject',help='Timestamps with a UTC offset: reject them (default) or normalize them to UTC')
    spreadsheet_import.add_argument('--date-mode',choices=['native','serial'],default=None,help='XLSX serial date import mode: native (default) or serial')
    spreadsheet_import.add_argument('--overwrite',action='store_true',help='Replace an existing --report-json file')
    spreadsheet_export=commands.add_parser('export-spreadsheet',help='Export the whole workbook (formulas) as .xlsx/.ods, streamed to DESTINATION')
    spreadsheet_export.add_argument('destination',help='Output .xlsx or .ods path; the extension selects the format')
    spreadsheet_export.add_argument('--overwrite',action='store_true',help='Replace an existing destination and --report-json file')
    spreadsheet_export.add_argument('--report-json',help='Also write the export conversion report as JSON to this path')
    direct = commands.add_parser("direct-sql", help="Explicit independent SQLite access; bypasses application behavior")
    direct.add_argument("sql", help="SQL to run directly on FILE in one transaction; result rows print as JSON")
    for choice in commands._choices_actions:
        # Help-only: repeat each command's summary as the description of its own --help.
        subparser = commands.choices[choice.dest]
        subparser.description = subparser.description or choice.help
    args = parser.parse_args()
    releasing = False
    result = None
    published = report_error = None
    sql_exit = SQL_EXIT_OK
    try:
        if args.approve_code and (args.url or args.command=="direct-sql"):raise ValueError("--approve-code configures an owned managed service; configure remote service approval at its operator startup")
        if args.command=='cancel-operation' and (not args.url or not args.handle):raise ValueError('cancel-operation requires --url and --handle for the existing service execution')
        if args.command == "operation-status" and args.handle and not args.url:
            raise ValueError("operation-status with --handle requires --url for the existing service execution")
        if args.command=='views' and (args.sort or args.export or args.output) and (args.views_action!='rows' or args.output and not args.export):raise ValueError('--sort, --export and --output belong to views rows, and --output needs --export')
        if args.command=='query' and ((args.output and not args.export) or (args.export and args.query_action!='run')):raise ValueError('Query file output requires query run --export FORMAT')
        if args.command=='sql':
            # Validate locally so invalid input never starts a service or sends a request.
            if args.dry_run and (args.operation_id is not None or args.review_digest is not None or args.label is not None):
                raise SqlInputError('--dry-run never commits; --operation-id, --review-digest and --label apply only without --dry-run')
            if not args.dry_run and args.sample_limit!=20:raise SqlInputError('--sample-limit applies only with --dry-run')
            if not 0<=args.sample_limit<=100:raise SqlInputError('--sample-limit must be between 0 and 100')
            sql_source_text=sql_statement(args)
            sql_declarations,sql_values=sql_parameters(args.param,args.null_param)
        if args.command in ("read", "set"):
            row, col = coordinates(args.address)
        if args.command == "merge":
            merge_range = parse_a1_range(args.range, allow_single=False)
        elif args.command == "unmerge":
            unmerge_range = parse_a1_range(args.range, allow_single=True)
        elif args.command == "merges" and args.range:
            merges_filter_range = parse_a1_range(args.range, allow_single=True)
        elif args.command == "sheet-table-save" and args.range:
            st_range = parse_a1_range(args.range, allow_single=True)
        elif args.command == "auto-filter-set":
            af_range = parse_a1_range(args.range, allow_single=True)
        elif args.command in ("hyperlink-set", "comment-add", "comment-edit", "comment-delete", "comment-resolve", "rich-text-set"):
            row, col = coordinates(args.cell)
            if args.command == "rich-text-set":
                rt_runs = json.loads(args.runs, parse_constant=lambda tok: (_ for _ in ()).throw(ValueError(f"Non-finite JSON constant: {tok}")))
                if not isinstance(rt_runs, list):
                    raise ValueError("--runs must be a JSON array")
        elif args.command in ("hyperlink-delete", "rich-text-clear"):
            att_target_range = parse_a1_range(args.target, allow_single=True)
        elif args.command == "attachments":
            if (args.resolved_only or args.unresolved_only) and args.kind not in (None, "comment"):
                raise ValueError("--resolved/--unresolved applies only to comments")
            if args.range is not None:
                if args.sheet is None:
                    raise ValueError("attachments --range requires --sheet")
                att_filter_range = parse_a1_range(args.range, allow_single=True)
            else:
                att_filter_range = None
            att_after = (
                json.loads(args.after, parse_constant=lambda tok: (_ for _ in ()).throw(ValueError(f"Non-finite JSON constant: {tok}")))
                if args.after is not None else None
            )
            if att_after is not None and not isinstance(att_after, dict):
                raise ValueError("--after must be a JSON object")
        elif args.command in ("fixed-array-set", "fixed-array-delete"):
            array_bounds = parse_a1_range(args.target, allow_single=True)
        elif args.command.startswith("conditional-format-"):
            raw=sys.stdin.read(4194305)
            if len(raw.encode())>4194304:
                raise ValueError("Conditional format exceeds 4 MiB")
            cf_args=json.loads(raw)
            if not isinstance(cf_args,dict) or set(cf_args)&{"sheet","expected_state","action","operation_id","progress","request_timeout","cancel_on_interrupt"}:
                raise ValueError("Expected a conditional format JSON object without operation fields")
        elif args.command in ("validations","conditional-formats"):
            val_filter_cell = coordinates(args.cell) if args.cell is not None else None
            val_filter_range = parse_a1_range(args.range, allow_single=True) if args.range is not None else None
        elif args.command == "validation-choices":
            row, col = coordinates(args.cell)
        elif args.command == "validation-audit":
            vaud_filter_range = parse_a1_range(args.range, allow_single=True) if args.range is not None else None
            vaud_after = (
                json.loads(args.after, parse_constant=lambda tok: (_ for _ in ()).throw(ValueError(f"Non-finite JSON constant: {tok}")))
                if args.after is not None else None
            )
            if vaud_after is not None and not isinstance(vaud_after, dict):
                raise ValueError("--after must be a JSON object")
        elif args.command == "validation-set":
            vset_flags = (
                args.sheet, args.rule_type, args.operator, args.formula1, args.formula2,
                args.anchor, args.allow_blank, args.show_dropdown, args.show_input_message,
                args.prompt_title, args.prompt, args.show_error_message, args.error_style,
                args.error_title, args.error, args.rule_id,
            )
            if args.json_stdin:
                if args.range or any(v is not None for v in vset_flags):
                    raise ValueError("--json-stdin cannot be combined with other validation-set flags")
                raw_stdin = sys.stdin.read(4 * 1024 * 1024 + 1)
                if len(raw_stdin.encode("utf-8")) > 4 * 1024 * 1024:
                    raise ValueError("validation-set --json-stdin payload exceeds 4 MiB")
                options = json.loads(
                    raw_stdin,
                    parse_constant=lambda tok: (_ for _ in ()).throw(ValueError(f"Non-finite JSON constant: {tok}")),
                )
                if not isinstance(options, dict):
                    raise ValueError("validation-set --json-stdin payload must be a JSON object")
                if "action" in options:
                    if options["action"] != "validation_set":
                        raise ValueError("validation-set --json-stdin action must be 'validation_set'")
                    options.pop("action")
                allowed_stdin = {
                    "sheet", "ranges", "type", "rule_type", "operator", "formula1", "formula2",
                    "anchor", "allow_blank", "show_dropdown", "show_input_message",
                    "prompt_title", "prompt", "show_error_message", "error_style",
                    "error_title", "error", "id", "rule_id", "operation_id",
                }
                unknown = sorted(set(options) - allowed_stdin)
                if unknown:
                    raise ValueError(f"Unsupported validation-set --json-stdin field(s): {', '.join(unknown)}")
                if "sheet" in options and (not isinstance(options["sheet"], str) or not options["sheet"]):
                    raise ValueError("validation-set --json-stdin 'sheet' must be a non-empty string")
                if "ranges" not in options or ("type" not in options and "rule_type" not in options):
                    raise ValueError("validation-set --json-stdin payload requires ranges and type")
                if "type" in options:
                    if "rule_type" in options:
                        raise ValueError("validation-set --json-stdin accepts type or rule_type, not both")
                    options["rule_type"] = options.pop("type")
                if "id" in options:
                    if "rule_id" in options:
                        raise ValueError("validation-set --json-stdin accepts id or rule_id, not both")
                    options["rule_id"] = options.pop("id")
                vset_stdin_payload = options
            else:
                if not args.range:
                    raise ValueError("validation-set requires at least one --range (or --json-stdin)")
                if args.rule_type is None:
                    raise ValueError("validation-set requires --type (or --json-stdin)")
                vset_ranges = [list(parse_a1_range(spec, allow_single=True)) for spec in args.range]
                vset_anchor = list(coordinates(args.anchor)) if args.anchor is not None else None
        elif args.command == "validation-delete":
            if args.rule_id is None and args.range is None:
                raise ValueError("validation-delete requires --rule-id or --range")
            vdel_range = parse_a1_range(args.range, allow_single=True) if args.range is not None else None
        elif args.command == "sheet-freeze":
            if args.rows is None and args.columns is None:
                raise ValueError("sheet-freeze requires --rows and/or --columns")
        elif args.command == "sheet-dimensions":
            has_dim_flags = any((
                args.default_row_height is not None,
                args.default_column_width is not None,
                bool(args.row_height),
                bool(args.column_width),
                bool(args.hide_rows),
                bool(args.unhide_rows),
                bool(args.hide_columns),
                bool(args.unhide_columns),
            ))
            if args.json_stdin and has_dim_flags:
                raise ValueError("sheet-dimensions --json-stdin cannot be combined with dimension or hidden flags")
            if not args.json_stdin and not has_dim_flags:
                raise ValueError("sheet-dimensions requires at least one dimension/hidden flag or --json-stdin")
            parsed_row_heights = [_parse_dimension_spec(spec, False) for spec in args.row_height]
            parsed_col_widths = [_parse_dimension_spec(spec, True) for spec in args.column_width]
            parsed_hide_rows = [_parse_hide_span(spec, False) for spec in args.hide_rows]
            parsed_hide_cols = [_parse_hide_span(spec, True) for spec in args.hide_columns]
        if args.command == "charts" and args.charts_action == "render" and args.svg_out:
            check_output_path("--svg-out", args.svg_out, args.overwrite, native_workbook=args.file)
        if args.command == "import-spreadsheet":
            check_report_path(args.report_json, args.overwrite, native_workbook=args.file, import_source=args.source)
        if args.command == "export-spreadsheet":
            check_report_path(args.report_json, args.overwrite, native_workbook=args.file, export_destination=args.destination)
        if args.command == "direct-sql":
            if args.repair:raise ValueError('--repair is a restricted managed mode; use relationship repair commands')
            path = Path(args.file).expanduser().resolve()
            target = path.as_uri()+"?mode=ro" if args.readonly else str(path)
            with closing(sqlite3.connect(target, uri=args.readonly)) as db:
                output=direct_sql_result(db,args.sql)
                releasing=True
            releasing=False
            emit_result(output,result,args.command)
            return
        isolated = not args.url and args.command == "apply"
        if isolated:
            stop_owned_service_on_termination()
        context = (nullcontext(Client(args.url, os.environ["DATAHORIZON_TOKEN"])) if args.url else
                   LocalService(args.handler, approved_code=args.approve_code, isolate_interrupts=isolated))
        with context as client:
            if args.command=='cancel-operation':
                result=client.request('/v1/workbooks/'+quote(args.handle,safe='')+'/operations/'+quote(args.operation_id,safe='')+'/cancel',{})
                output=json.dumps(result,allow_nan=False);releasing=True
            elif args.command == "operation-status" and args.handle:
                result = client.request("/v1/workbooks/" + quote(args.handle, safe="") +
                                        "/operations/" + quote(args.operation_id, safe="") + "/status")
                output = json.dumps(result, allow_nan=False)
                releasing = True
            elif args.command == "inspect":
                result=client.inspect_native(args.file)
                output=json.dumps(result,allow_nan=False)
                releasing=True
            elif args.command == "format-preview":
                raw = args.value
                kind = args.kind
                if kind == "blank":
                    if raw not in (None, ""):
                        raise ValueError("blank --kind requires omitted or empty --value")
                    val = None
                elif raw is None:
                    val = None
                elif kind == "boolean":
                    low = raw.strip().lower()
                    if low not in ("true", "false"):
                        raise ValueError("boolean --value must be true or false")
                    val = low == "true"
                elif kind in ("text", "date", "time", "datetime"):
                    val = raw
                elif kind == "number":
                    val = float(raw)
                    if not math.isfinite(val):
                        raise ValueError("number --value must be a finite numeric value")
                else:
                    low = raw.strip().lower()
                    if low in ("true", "false"):
                        val = low == "true"
                    else:
                        val = raw
                        if "_" not in raw:
                            try:
                                parsed_num = float(raw)
                                if math.isfinite(parsed_num):
                                    val = parsed_num
                            except ValueError:
                                pass
                result = client.preview_number_format(args.code, val, value_kind=kind)
                output = json.dumps(result, allow_nan=False)
                releasing = True
            else:
                ro = args.readonly or (not args.url and args.command in ("snapshot", "merges", "sheet-styles", "sheet-tables", "attachments", "conditional-formats", "validations", "validation-choices", "validation-audit")) or (args.command == "charts" and args.charts_action in ("list", "suggest", "resolve", "render"))
                with client.open(args.file, create=args.command == "create", readonly=ro,repair=args.repair) as book:
                    if args.command in ("create", "info"):
                        result = book.info
                    elif args.command == "snapshot":
                        result = book.snapshot(args.destination)
                    elif args.command=='code':
                        if args.code_action=='read':result=book.code(args.module)
                        elif args.code_action=='save':
                            options=json.load(sys.stdin)
                            if args.module:options['module']=args.module
                            result=book.save_module(**options)
                        else:
                            if not args.module or not args.fingerprint:raise ValueError('code delete requires module and --fingerprint')
                            result=book.delete_module(args.module,fingerprint=args.fingerprint)
                    elif args.command=='sources':
                        if args.sources_action=='read':result=dict(state=book.state,sources=book.sources())
                        elif args.sources_action=='save':
                            result=book.save_source(args.name,args.reference,defined_name=args.defined_name,sheet_table=args.sheet_table,exclude=args.exclude,source=args.source)
                        else:
                            if not args.source:raise ValueError('sources delete requires the source name or ID')
                            result=book.delete_source(args.source)
                    elif args.command=='views':
                        action=args.views_action
                        if action in ('read','rows','delete') and not args.view:raise ValueError(f'views {action} requires the view name or ID')
                        extra={} if args.view_review is None else {'view_review':json.loads(args.view_review)}
                        if action=='list':result=dict(state=book.state,views=book.views())
                        elif action=='read':result=book.view_definition(args.view)
                        elif action=='rows':
                            with book.open_view(args.view,sort=[sort_key(entry) for entry in args.sort]) as job:
                                result=dict(job)
                                if args.export:
                                    exported=book.export_query(job['job_id'],args.export)
                                    if args.output:published=book.publish_export(exported,args.output,overwrite=args.overwrite)
                                    result['export']=published if args.output else exported
                                else:result['rows']=query_rows(book,job)
                        elif action=='delete':result=book.delete_view(args.view,**extra)
                        elif action=='restore':
                            if (args.view is None)==(args.source is None):raise ValueError('views restore requires a view name or ID, or --source')
                            result=book.restore_view(args.view,source=args.source)
                        elif action=='review':
                            answer=json.load(sys.stdin);result=book.review_views(answer['digest'],answer.get('fixes',()))
                        elif action in ('steps','first-rows'):
                            written=args.sql is not None or args.sql_file is not None
                            if written and args.view or action=='first-rows' and not written and not args.view:raise ValueError(f'views {action} takes one of a view, --sql or --file')
                            text=sql_statement(args) if written else book.view_definition(args.view)['sql'] if args.view else None
                            result=book.preview_rows(text) if action=='first-rows' else book.view_steps(text) if text is not None else book.view_steps(steps=json.load(sys.stdin))
                        elif action=='check-joins':
                            steps=json.load(sys.stdin);result=dict(joins=book.check_joins(steps.get('steps',steps)))
                        elif action=='suggest-joins':result=book.suggest_joins(json.load(sys.stdin),details=True)
                        else:
                            text=sql_statement(args) if args.sql is not None or args.sql_file is not None else None
                            given=dict(name=args.name,sql=text,view=args.view,query=args.from_query)
                            result=book.preview_view(**given) if action=='preview' else book.save_view(**given,**extra)
                    elif args.command=='names':
                        if args.names_action=='read':
                            read_kw={'include_hidden':not args.exclude_hidden}
                            if args.scope_sheet is not None:read_kw['scope_sheet']=args.scope_sheet
                            result=book.names(args.name,**read_kw)
                        elif args.names_action=='save':
                            flag_values=(args.name,args.reference,args.formula,args.kind,args.scope_sheet,args.hidden,args.comment,args.base_sheet,args.base_row,args.base_col)
                            if any(v is not None for v in flag_values):
                                save_kw={}
                                if args.name_id is not None:save_kw['name_id']=args.name_id
                                if args.kind is not None:save_kw['kind']=args.kind
                                if args.formula is not None:save_kw['formula']=args.formula
                                if args.scope_sheet is not None:save_kw['scope_sheet']=args.scope_sheet
                                if args.hidden is not None:save_kw['hidden']=args.hidden
                                if args.comment is not None:save_kw['comment']=args.comment
                                if args.base_sheet is not None:save_kw['base_sheet']=args.base_sheet
                                if args.base_row is not None:save_kw['base_row']=args.base_row
                                if args.base_col is not None:save_kw['base_col']=args.base_col
                                result=book.save_name(args.name,args.reference,**save_kw)
                            else:
                                options=json.load(sys.stdin)
                                if not isinstance(options,dict):raise ValueError('names save stdin payload must be a JSON object')
                                options.pop('action',None)
                                if args.name_id:options['name_id']=args.name_id
                                result=book.save_name(**options)
                        else:
                            if not args.name_id:raise ValueError('names delete requires the name id')
                            result=book.delete_name(args.name_id)
                    elif args.command=='sheet-tables':
                        result=book.sheet_tables(args.sheet,table_id=args.table_id,name=args.name)
                    elif args.command=='sheet-table-save':
                        if args.json_stdin:
                            other_flags=(args.table_id,args.sheet,args.name,args.range,args.header_row,args.totals_row,args.auto_filter,args.columns_json,args.filters_json,args.style_json)
                            if any(v is not None for v in other_flags):raise ValueError('--json-stdin cannot be combined with other sheet-table-save flags')
                            options=json.load(sys.stdin)
                            if not isinstance(options,dict):raise ValueError('sheet-table-save --json-stdin payload must be a JSON object')
                            options.pop('action',None)
                            result=book.save_sheet_table(**options)
                        else:
                            opts={}
                            if args.range:
                                opts['r1'],opts['c1'],opts['r2'],opts['c2']=st_range
                            if args.header_row is not None:opts['header_row']=args.header_row
                            if args.totals_row is not None:opts['totals_row']=args.totals_row
                            if args.auto_filter is not None:opts['auto_filter']=args.auto_filter
                            if args.columns_json is not None:opts['columns']=json.loads(args.columns_json)
                            if args.filters_json is not None:opts['filters']=json.loads(args.filters_json)
                            if args.style_json is not None:opts['style']=json.loads(args.style_json)
                            result=book.save_sheet_table(args.name,table_id=args.table_id,sheet=args.sheet,**opts)
                    elif args.command=='sheet-table-delete':
                        if not args.table_id and not args.name:raise ValueError('sheet-table-delete requires --table-id or --name')
                        result=book.delete_sheet_table(table_id=args.table_id,name=args.name,sheet=args.sheet)
                    elif args.command=='auto-filter-set':
                        r1,c1,r2,c2=af_range
                        filters=json.loads(args.filters_json) if args.filters_json is not None else None
                        result=book.set_auto_filter(r1,c1,r2,c2,sheet=args.sheet,filters=filters)
                    elif args.command=='auto-filter-clear':
                        result=book.clear_auto_filter(args.sheet)
                    elif args.command=='attachments':
                        att_kw=dict(kind=args.kind,limit=args.limit,after=att_after)
                        if att_filter_range is not None:
                            att_kw['r1'],att_kw['c1'],att_kw['r2'],att_kw['c2']=att_filter_range
                        if args.resolved_only:att_kw['resolved']=True
                        elif args.unresolved_only:att_kw['resolved']=False
                        result=book.attachments(args.sheet,**att_kw)
                    elif args.command=='hyperlink-set':
                        result=book.set_hyperlink(row,col,args.target,sheet=args.sheet,target_kind=args.target_kind,display=args.display,tooltip=args.tooltip,write_display_if_blank=args.write_display_if_blank)
                    elif args.command=='hyperlink-delete':
                        r1,c1,r2,c2=att_target_range
                        result=book.delete_hyperlink(r1,c1,sheet=args.sheet,r2=r2,c2=c2) if ':' in args.target else book.delete_hyperlink(r1,c1,sheet=args.sheet)
                    elif args.command=='comment-add':
                        result=book.add_comment(row,col,args.text,sheet=args.sheet,author=args.author,reply=args.reply)
                    elif args.command=='comment-edit':
                        result=book.edit_comment(row,col,args.entry_id,args.text,sheet=args.sheet)
                    elif args.command=='comment-delete':
                        result=book.delete_comment(row,col,entry_id=args.entry_id,sheet=args.sheet)
                    elif args.command=='comment-resolve':
                        result=book.resolve_comment(row,col,resolved=args.resolved,sheet=args.sheet)
                    elif args.command=='rich-text-set':
                        result=book.set_rich_text(row,col,rt_runs,sheet=args.sheet)
                    elif args.command=='rich-text-clear':
                        r1,c1,r2,c2=att_target_range
                        result=book.clear_rich_text(r1,c1,sheet=args.sheet,r2=r2,c2=c2) if ':' in args.target else book.clear_rich_text(r1,c1,sheet=args.sheet)
                    elif args.command == "fixed-array-set":
                        result = book.set_fixed_array(*array_bounds, args.formula, sheet=args.sheet)
                    elif args.command == "fixed-array-delete":
                        result = book.delete_fixed_array(*array_bounds, sheet=args.sheet)
                    elif args.command.startswith("conditional-format-"):
                        result=book.apply(args.command.replace("-","_"),args.sheet,**cf_args)
                    elif args.command in ("validations","conditional-formats"):
                        val_kw={}
                        if val_filter_cell is not None:
                            val_kw['row'],val_kw['col']=val_filter_cell
                        elif val_filter_range is not None:
                            val_kw['r1'],val_kw['c1'],val_kw['r2'],val_kw['c2']=val_filter_range
                        result=(book.validations if args.command=="validations" else book.conditional_formats)(args.sheet,**val_kw)
                    elif args.command=='validation-choices':
                        result=book.validation_choices(row,col,sheet=args.sheet,limit=args.limit)
                    elif args.command=='validation-audit':
                        vaud_kw=dict(rule_id=args.rule_id,after=vaud_after,limit=args.limit)
                        if vaud_filter_range is not None:
                            vaud_kw['r1'],vaud_kw['c1'],vaud_kw['r2'],vaud_kw['c2']=vaud_filter_range
                        result=book.audit_validations(args.sheet,**vaud_kw)
                    elif args.command=='validation-set':
                        if args.json_stdin:
                            result=book.set_validation(**vset_stdin_payload)
                        else:
                            result=book.set_validation(
                                vset_ranges,
                                args.rule_type,
                                sheet=args.sheet or 'Sheet1',
                                operator=args.operator,
                                formula1=args.formula1,
                                formula2=args.formula2,
                                anchor=vset_anchor,
                                allow_blank=True if args.allow_blank is None else args.allow_blank,
                                show_dropdown=True if args.show_dropdown is None else args.show_dropdown,
                                show_input_message=False if args.show_input_message is None else args.show_input_message,
                                prompt_title=args.prompt_title,
                                prompt=args.prompt,
                                show_error_message=True if args.show_error_message is None else args.show_error_message,
                                error_style=args.error_style or 'stop',
                                error_title=args.error_title,
                                error=args.error,
                                rule_id=args.rule_id,
                            )
                    elif args.command=='validation-delete':
                        if args.rule_id is not None:
                            result=book.delete_validation(sheet=args.sheet,rule_id=args.rule_id)
                        else:
                            r1,c1,r2,c2=vdel_range
                            result=book.delete_validation(sheet=args.sheet,r1=r1,c1=c1,r2=r2,c2=c2)
                    elif args.command=='charts':
                        action=args.charts_action
                        if action=='list':result=dict(state=book.state,charts=book.charts(args.sheet,args.chart_id))
                        elif action=='create':result=book.create_chart(**json.load(sys.stdin),sheet=args.sheet or 'Sheet1')
                        elif action=='suggest':
                            rectangle=(args.r1,args.c1,args.r2,args.c2)
                            given=[args.table is not None,args.view is not None,args.sheet is not None or any(value is not None for value in rectangle)]
                            if sum(given)>1:raise ValueError('charts suggest takes one of --table, --view, or --sheet --r1 --c1 --r2 --c2')
                            if args.view is not None:result=book.suggest_chart(view=args.view,type=args.type)
                            elif args.table is not None:result=book.suggest_chart(table=args.table,type=args.type)
                            else:
                                if None in rectangle:raise ValueError('charts suggest requires --table, --view, or --r1 --c1 --r2 --c2')
                                result=book.suggest_chart(args.sheet or 'Sheet1',r1=args.r1,c1=args.c1,r2=args.r2,c2=args.c2,type=args.type)
                        else:
                            if not args.chart_id:raise ValueError('charts '+action+' requires the chart id')
                            if action=='update':result=book.update_chart(args.chart_id,**json.load(sys.stdin))
                            elif action=='delete':result=book.delete_chart(args.chart_id)
                            elif action=='resolve':result=book.resolve_chart(args.chart_id)
                            else:
                                if args.width is None or args.height is None:raise ValueError('charts render requires --width and --height')
                                # Checked before rendering, then written through a temporary sibling: the SVG can
                                # never land on the workbook or replace another file unasked.
                                check_output_path('--svg-out',args.svg_out,args.overwrite,native_workbook=args.file)
                                result=book.render_chart(args.chart_id,args.width,args.height)
                                if args.svg_out:
                                    svg = result.pop("svg").encode("utf-8")
                                    write_output("--svg-out", args.svg_out, svg, args.overwrite, native_workbook=book.info["path"])
                                    published = dict(path=str(Path(args.svg_out).expanduser().absolute()),
                                                     bytes=len(svg), outcome="committed")
                                    result['svg_path']=args.svg_out
                    elif args.command=='bindings':
                        if args.bindings_action=='read':result=book.code()['bindings']
                        elif args.bindings_action=='save':result=book.save_binding(**json.load(sys.stdin))
                        else:
                            if not args.binding_id or not args.fingerprint:raise ValueError('bindings delete requires the binding id and --fingerprint')
                            result=book.delete_binding(args.binding_id,fingerprint=args.fingerprint)
                    elif args.command=='merge':
                        r1,c1,r2,c2=merge_range
                        result=book.merge_cells(r1,c1,r2,c2,args.sheet,confirm_discard=args.confirm_discard,center=args.center)
                    elif args.command=='unmerge':
                        r1,c1,r2,c2=unmerge_range
                        result=book.unmerge_cells(r1,c1,r2,c2,args.sheet)
                    elif args.command=='merges':
                        if args.range:
                            r1,c1,r2,c2=merges_filter_range
                            result=book.merges(args.sheet,r1=r1,c1=c1,r2=r2,c2=c2)
                        else:
                            result=book.merges(args.sheet)
                    elif args.command=='sheet-styles':
                        result=book.sheet_styles(args.sheet)
                    elif args.command=='set-sheet-styles':
                        raw_style=json.loads(args.style_json) if args.style_json is not None else json.load(sys.stdin)
                        if not isinstance(raw_style,dict):raise ValueError('Style JSON must be an object')
                        parsed_ranges=[]
                        for spec in args.ranges:
                            parts=spec.split(':')
                            if len(parts)>2:raise ValueError(f'Invalid range {spec!r}')
                            def _axis_idx(tok):
                                if args.axis=='column' and tok.isascii() and tok.isalpha():
                                    val=0
                                    for ch in tok.upper(): val=val*26+(ord(ch)-ord('A')+1)
                                    return val
                                return int(tok)
                            s=_axis_idx(parts[0]); e=_axis_idx(parts[-1])
                            parsed_ranges.append([s,e])
                        result=book.set_sheet_styles(args.axis,parsed_ranges,raw_style,args.sheet,replace_style=args.replace)
                    elif args.command=='sheet-hide':
                        result=book.set_sheet_properties(args.sheet,visibility='hidden')
                    elif args.command=='sheet-unhide':
                        result=book.set_sheet_properties(args.sheet,visibility='visible')
                    elif args.command=='sheet-tab-color':
                        raw_color=args.color.strip()
                        color=None if raw_color.lower() in ('clear','none') else raw_color
                        result=book.set_sheet_properties(args.sheet,tab_color=color)
                    elif args.command=='sheet-freeze':
                        pres=book.get_presentation(args.sheet)
                        if args.rows is not None:
                            pres['frozen_rows']=args.rows
                            pres['freeze_top_row']=args.rows>0
                        if args.columns is not None:
                            pres['frozen_columns']=args.columns
                            pres['freeze_first_column']=args.columns>0
                        result=book.set_presentation(pres,args.sheet)
                    elif args.command=='sheet-dimensions':
                        from .metadata import compress_hidden_intervals, compress_size_intervals, hidden_intervals, size_intervals
                        if args.json_stdin:
                            pres=json.load(sys.stdin)
                            if not isinstance(pres,dict):raise ValueError('Presentation JSON must be an object')
                        else:
                            pres=book.get_presentation(args.sheet)
                            if args.default_row_height is not None:pres['default_row_height']=args.default_row_height
                            if args.default_column_width is not None:pres['default_column_width']=args.default_column_width
                            if parsed_row_heights:
                                entries=size_intervals(pres,'row')
                                overrides={idx:px for idx,px in parsed_row_heights}
                                merged=[]
                                for s,e,px in entries:
                                    cur_s=s
                                    for idx in sorted(i for i in overrides if s<=i<=e):
                                        if idx>cur_s:merged.append((cur_s,idx-1,px))
                                        cur_s=idx+1
                                    if cur_s<=e:merged.append((cur_s,e,px))
                                for idx,px in overrides.items():merged.append((idx,idx,px))
                                pres.pop('rows',None)
                                pres['row_ranges']=compress_size_intervals(merged)
                            if parsed_col_widths:
                                entries=size_intervals(pres,'col')
                                overrides={idx:px for idx,px in parsed_col_widths}
                                merged=[]
                                for s,e,px in entries:
                                    cur_s=s
                                    for idx in sorted(i for i in overrides if s<=i<=e):
                                        if idx>cur_s:merged.append((cur_s,idx-1,px))
                                        cur_s=idx+1
                                    if cur_s<=e:merged.append((cur_s,e,px))
                                for idx,px in overrides.items():merged.append((idx,idx,px))
                                pres.pop('columns',None)
                                pres['column_ranges']=compress_size_intervals(merged)
                            if args.unhide_rows:
                                pres.pop('hidden_rows',None);pres.pop('hidden_row_ranges',None)
                            if parsed_hide_rows:
                                existing_h=list(hidden_intervals(pres,'row'))
                                existing_h.extend(parsed_hide_rows)
                                pres.pop('hidden_rows',None)
                                pres['hidden_row_ranges']=compress_hidden_intervals(existing_h)
                            if args.unhide_columns:
                                pres.pop('hidden_columns',None);pres.pop('hidden_column_ranges',None)
                            if parsed_hide_cols:
                                existing_h=list(hidden_intervals(pres,'col'))
                                existing_h.extend(parsed_hide_cols)
                                pres.pop('hidden_columns',None)
                                pres['hidden_column_ranges']=compress_hidden_intervals(existing_h)
                        result=book.set_presentation(pres,args.sheet)
                    elif args.command=='macro':result=book.run_macro(args.module,args.name,fingerprint=args.fingerprint,arguments=json.load(sys.stdin),operation_id=args.operation_id)
                    elif args.command=='tables':result=book.tables()
                    elif args.command=='sql':
                        if args.dry_run:
                            result=book.sql_preview(sql_source_text,parameters=sql_declarations,values=sql_values,sample_limit=args.sample_limit)
                            if result.get('can_apply') is not True:sql_exit=SQL_EXIT_REJECTED
                        else:
                            result=book.sql_execute(sql_source_text,parameters=sql_declarations,values=sql_values,review_digest=args.review_digest,operation_id=args.operation_id,label=args.label)
                        output=json.dumps(result,allow_nan=False) if args.json else sql_text(result,args.dry_run)
                    elif args.command=='query':
                        import time
                        if args.query_action=='run':
                            options=json.load(sys.stdin)
                            result=book.run_saved_query(args.saved,values=options,job_id=args.job_id) if args.saved else book.run_query(**options,**({'job_id':args.job_id} if args.job_id else {}))
                            while result['status']=='running':time.sleep(.05);result=book.query(result['job_id'])
                            if result['status']=='completed' and args.export:
                                exported=book.export_query(result['job_id'],args.export)
                                if args.output:
                                    published = book.publish_export(exported,args.output,overwrite=args.overwrite)
                                result["export"] = published if args.output else exported
                            elif result['status']=='completed':
                                result['rows']=query_rows(book,result)
                            book.query(result['job_id'],'release')
                        else:
                            if not args.job_id:raise ValueError('--job-id is required')
                            result=book.query(args.job_id,None if args.query_action=='status' else args.query_action,**(dict(offset=args.offset,limit=args.limit) if args.query_action=='page' else {}))
                    elif args.command=='view':
                        if args.view_action=='list':result=book.tables()['queries']
                        elif args.view_action=='read':result=book.query_definition(args.name)
                        elif args.view_action=='rename':result=book.rename_query(args.name,args.new_name)
                        elif args.view_action=='delete':result=book.delete_query(args.name)
                        else:
                            review=book.preview_query(args.name,**json.load(sys.stdin));result=book.save_query(review) if args.view_action=='save' else review
                    elif args.command=='table-export':
                        result=book.export_table(args.table,args.format,**json.loads(args.scope_json))
                        if args.output:
                            published = book.publish_export(result,args.output,overwrite=args.overwrite)
                            result = published
                    elif args.command=='table-create':result=book.create_table(args.name,json.load(sys.stdin))
                    elif args.command=='table-drop':result=book.drop_table(args.table,allow_data_loss=args.allow_data_loss)
                    elif args.command=='table-schema':
                        options=json.load(sys.stdin);review=book.preview_table_schema(args.table,**options)
                        result=book.alter_table(review) if args.apply else review
                    elif args.command=='table-records':
                        if args.record_action=='read':result=book.read_table(args.table,limit=args.limit,**({'after':args.after} if args.after else {}))
                        else:
                            payload=json.load(sys.stdin);key={'insert':'rows','update':'edits','delete':'record_ids'}[args.record_action]
                            if args.preview or args.convert_inputs:
                                review=book.preview_record_edits(args.table,'table_'+args.record_action,**{key:payload})
                                result=review if args.preview else book.apply_record_preview(review)
                            else:result=getattr(book,{'insert':'insert_records','update':'update_records','delete':'delete_records'}[args.record_action])(args.table,payload)
                    elif args.command=='relationship':
                        if args.relation_action=='inspect':result=book.inspect_relationships()
                        elif args.relation_action=='create':result=book.create_relationship(args.name,**json.load(sys.stdin))
                        elif args.relation_action=='drop':result=book.drop_relationship(args.name)
                        else:
                            review=book.preview_orphan_repair(args.name,**json.load(sys.stdin));result=book.apply_orphan_repair(review) if args.apply else review
                    elif args.command=='table-browse':result=book.read_table(args.table,**json.load(sys.stdin))
                    elif args.command=='table-index':result=book.drop_index(args.name) if args.index_action=='drop' else book.create_index(name=args.name,**json.load(sys.stdin))
                    elif args.command=='table-from-range':
                        options=json.load(sys.stdin);review=book.preview_table(args.name,**options)
                        result=book.promote_table(review) if args.apply else review
                    elif args.command == "read":
                        result = book.read(args.sheet, row, col, row, col, calculation=args.calculation)
                    elif args.command == "set":
                        if args.locale or args.timezone_policy=="utc":
                            converted=client.convert_value(args.source,args.kind,args.locale or "invariant",args.timezone_policy);result=book.set(row,col,converted['cell']['source'],args.sheet,converted['cell']['kind']);result={**result,'conversion':converted}
                        else:result = book.set(row, col, args.source, args.sheet, args.kind)
                    elif args.command == "apply":
                        request = json.load(sys.stdin)
                        if not isinstance(request, dict):
                            raise ValueError("Operation JSON must be an object")
                        if args.confirm_large_structure:
                            request["confirm_large_structure"] = True
                        result = book.apply(request.pop("action"), request.pop("sheet", args.sheet),
                                            progress=structure_progress(book), cancel_on_interrupt=True, **request)
                    elif args.command=='job':
                        import time
                        arguments=json.load(sys.stdin) if args.job_action in ('create','append','start','resume') else {}
                        if args.job_action=='create':result=book.create_job(job_id=args.job_id,**arguments)
                        else:
                            if not args.job_id:raise ValueError('--job-id is required')
                            if args.job_action=='status':arguments.update(offset=args.offset,limit=args.limit)
                            if args.job_action in ('start','resume'):arguments.setdefault('expected_state',book.state)
                            result=book.operation_job(args.job_id,args.job_action,**arguments)
                        while result.get('status') in ('running',) or (args.job_action=='create' and 'source_path' in arguments and result.get('status')=='staging'):
                            time.sleep(.05);result=book.operation_job(result['job_id'])
                    elif args.command=='import-spreadsheet':output,result=import_spreadsheet(client,book,args)
                    elif args.command=='export-spreadsheet':
                        check_report_path(args.report_json,args.overwrite,native_workbook=args.file,export_destination=args.destination)
                        written=book.export_spreadsheet_file(args.destination,overwrite=args.overwrite,progress=show_progress('Exporting'))
                        # Publication has completed. Keep the receipt small and independent
                        # of both the optional report file and the stdout consumer.
                        published = {key: written[key] for key in ("path", "bytes", "sha256", "state")}
                        published["outcome"] = "committed"
                        if args.report_json:
                            try:
                                write_report(args.report_json,written,('path','bytes','sha256','state','report','scope_lines','report_entries','totals'),
                                             args.overwrite, native_workbook=book.info["path"], export_destination=args.destination)
                            except PublishedFileCleanupError as error:
                                published["report_path"] = error.body["path"]
                                report_error = dict(code="CLEANUP_FAILED", phase="cleanup", message=str(error),
                                                    report_path=error.body["path"], cause=error.body)
                            except (OSError, ValueError, RuntimeError) as error:
                                report_error = dict(code="EXPORT_REPORT_FAILED", phase="report",
                                                    report_path=args.report_json, message=str(error))
                                if getattr(error, "cleanup_errors", None):
                                    report_error["cleanup_errors"] = error.cleanup_errors
                            else:
                                published["report_path"] = str(Path(args.report_json).expanduser().absolute())
                        output = report_text(written) + "\n" + terminal_text(f"Wrote {written['path']} ({written['bytes']} bytes)")
                    elif args.command == "calculation":
                        if args.calculation_action == "status":
                            wait_only = [
                                flag
                                for flag, val in (
                                    ("--timeout", args.timeout),
                                    ("--sheet", args.sheet),
                                    ("--r1", args.r1),
                                    ("--c1", args.c1),
                                    ("--r2", args.r2),
                                    ("--c2", args.c2),
                                    ("--expected-state", args.expected_state),
                                    ("--recalculate", args.recalculate or None),
                                )
                                if val is not None
                            ]
                            if wait_only:
                                raise ValueError(f"calculation status does not accept {', '.join(wait_only)}")
                            result = book.calculation_status()
                        else:
                            result = book.wait_for_calculation(
                                timeout=2.0 if args.timeout is None else args.timeout,
                                sheet=args.sheet,
                                r1=args.r1,
                                c1=args.c1,
                                r2=args.r2,
                                c2=args.c2,
                                expected_state=args.expected_state,
                                recalculate=args.recalculate,
                            )
                    elif args.command=='calculate':
                        import time
                        result=book.calculate(args.sheet,r1=args.r1,c1=args.c1,r2=args.r2,c2=args.c2)
                        while result['status']=='running':time.sleep(.05);result=book.calculation(result['job_id'])
                        book.calculation(result['job_id'],'release')
                    elif args.command == "operation-status":
                        result = book.operation_status(args.operation_id)
                    else:
                        result = book.outcome(args.operation_id)
                    if args.command not in ('import-spreadsheet','export-spreadsheet','sql'):output=json.dumps(result, allow_nan=False)
                    releasing=True
        releasing=False
        emit_result(output,result,args.command,published=published,report_error=report_error)
        if sql_exit:sys.exit(sql_exit)
    except (APIError, OSError, HTTPException, ValueError, TypeError, KeyError, RuntimeError, FormulaError, sqlite3.Error) as error:
        if releasing:
            # Cleanup cannot replace a completed command's result or invite a
            # retry of an acknowledged mutation. Keep diagnostics separate.
            diagnostic={"code":"CLEANUP_FAILED","phase":"cleanup","message":str(error)}
            if isinstance(result,dict) and "operation_id" in result:
                diagnostic.update(operation_id=result["operation_id"],operation_outcome=result.get("outcome"))
            if published is not None:
                diagnostic["receipt"] = published
            emit_result(output,result,args.command,cleanup=diagnostic,published=published,report_error=report_error)
            if sql_exit:sys.exit(sql_exit)
            return
        code = "INVALID_ADDRESS" if isinstance(error, FormulaError) else "INVALID_ARGUMENT" if isinstance(error, SqlInputError) else "READ_ONLY" if getattr(error,"sqlite_errorcode",None)==sqlite3.SQLITE_READONLY else "CLIENT_ERROR"
        fallback = {"code": code, "message": str(error), "outcome": "rejected"}
        body=dict(getattr(error, "body", fallback))
        if isinstance(error, PublishedFileCleanupError) and args.command == "import-spreadsheet":
            # Only the preview report reached disk. Apply was never called.
            body = dict(code="CLEANUP_FAILED", phase="cleanup", outcome="rejected",
                        message="Import stopped before Apply. " + str(error), report=body)
        elif published is not None:
            # A later failure, e.g. releasing a query job, cannot undo the file.
            body = dict(code="EXPORT_FOLLOWUP_FAILED", phase="after_export", message=str(error),
                        outcome="committed", path=published["path"], receipt=published, cause=body)
        if getattr(error,"cleanup_errors",None): body["cleanup_errors"]=error.cleanup_errors
        print(json_text(body), file=sys.stderr)
        sys.exit(sql_exit_code(error) if args.command=='sql' else 1)


if __name__ == "__main__":
    main()
