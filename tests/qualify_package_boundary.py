# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the packed workbook limit with real cells. Run with PYTHONPATH=service.

Generates temporary, uncompressed XLSX and ODS packages. The ZIP is sized
by varying the final cell's text. No large fixtures or output files remain.
"""
from hashlib import sha256, shake_256
import io
import json
from pathlib import Path
import tempfile
import time
import zipfile

from datahorizon.client import APIError, LocalService
from datahorizon.xlsx_stream import LARGE_PACKAGE
import ods_builder
import xlsx_builder


def package(path, size):
    """Return one digest per cell so every stored input can be checked in bounded reads."""
    marker = b"<!--cells-->"
    sheet = {"Boundary": marker.decode()}
    if path.suffix == ".xlsx":
        template = xlsx_builder.workbook_bytes(sheet)
        start = '<row r="{0}"><c r="A{0}" t="inlineStr"><is><t>'
        end = b"</t></is></c></row>"
    else:
        template = ods_builder.workbook_bytes(sheet, manifest=ods_builder.manifest_document())
        start = '<table:table-row><table:table-cell office:value-type="string"><text:p>'
        end = b"</text:p></table:table-cell></table:table-row>"
    with zipfile.ZipFile(io.BytesIO(template)) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    # ZIP_STORED makes the overhead independent of the generated cell contents.
    base = io.BytesIO()
    with zipfile.ZipFile(base, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data.replace(marker, b""))
    remaining = size - base.tell()
    expected = []
    with zipfile.ZipFile(path, "x") as archive:
        for name, data in parts.items():
            if marker not in data:
                archive.writestr(name, data)
                continue
            prefix, suffix = data.split(marker)
            with archive.open(name, "w") as part:
                part.write(prefix)
                while remaining:
                    row = len(expected) + 1
                    opening = start.format(row).encode()
                    room = remaining - len(opening) - len(end)
                    if room <= 0:
                        raise ValueError("Package too small for a text cell")
                    length = 30_000 if room > 32_000 else room
                    text = shake_256(str(row).encode()).hexdigest((length + 1)//2)[:length].encode()
                    part.write(opening + text + end)
                    expected.append(sha256(text).digest())
                    remaining -= len(opening) + len(text) + len(end)
                part.write(suffix)
    if path.stat().st_size != size or not expected:
        raise AssertionError("Incorrect generated package size")
    return expected


def verify(client, source, expected, native):
    preview = client.prepare_spreadsheet_file(source)
    with client.open(native, create=True) as book:
        receipt = book.import_staged(preview)
        if receipt["imported"]["cells"] != len(expected):
            raise AssertionError(receipt["imported"])
    with client.open(native, readonly=True) as book:
        for offset in range(0, len(expected), 16):
            last = min(offset + 16, len(expected))
            cells = book.read(sheet="Boundary", r1=offset+1, r2=last, c1=1, c2=1)["cells"]
            actual = {cell["row"]: sha256(cell["source"].encode()).digest() for cell in cells}
            if actual != {row: expected[row-1] for row in range(offset+1, last+1)}:
                raise AssertionError(f"Changed input in rows {offset+1} to {last}")


def check(fmt, size):
    with tempfile.TemporaryDirectory() as folder, LocalService() as client:
        root = Path(folder)
        source = root / ("source." + fmt)
        expected = package(source, size)
        result = {"format": fmt, "bytes": size, "cells": len(expected)}
        started = time.monotonic()
        if size <= LARGE_PACKAGE:
            native = root / "first.dhwb"
            verify(client, source, expected, native)
            copy = root / ("copy." + fmt)
            with client.open(native, readonly=True) as book:
                result["export_bytes"] = book.export_spreadsheet_file(copy)["bytes"]
            verify(client, copy, expected, root / "second.dhwb")
            result["outcome"] = "all inputs matched after both imports"
        else:
            try:
                client.upload(source)
            except ValueError as error:
                if "upload limit" not in str(error):
                    raise
            else:
                raise AssertionError("SDK uploaded an oversized package")
            try:
                client.prepare_spreadsheet_file(source, local=True)
            except APIError as error:
                if error.body["code"] != "LIMIT":
                    raise
            else:
                raise AssertionError("Local service accepted an oversized package")
            result["outcome"] = "SDK refused upload and local service returned LIMIT"
        result["seconds"] = round(time.monotonic() - started, 3)
        return result


if __name__ == "__main__":
    for fmt in ("xlsx", "ods"):
        for size in (LARGE_PACKAGE, LARGE_PACKAGE + 1, 64 * 1024 * 1024):
            print(json.dumps(check(fmt, size)), flush=True)
