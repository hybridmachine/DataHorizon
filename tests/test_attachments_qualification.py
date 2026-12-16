# SPDX-License-Identifier: GPL-3.0-only
"""Automated qualification tests for Excel Fidelity Increment 5 (PR 5E)."""

from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service"))
sys.path.insert(0, str(ROOT / "tests"))

from datahorizon import ods_stream, xlsx_stream  # noqa: E402
from datahorizon.attachments import MAX_ATTACHMENTS_PER_SHEET, MAX_ATTACHMENTS_PER_WORKBOOK  # noqa: E402
from datahorizon.conversion_report import ConversionReport  # noqa: E402
from datahorizon.engine import STAGE_PATH, Workbook  # noqa: E402
from datahorizon.import_stage import ImportStage  # noqa: E402
import qualify_attachments as qa  # noqa: E402


class AttachmentsQualificationTests(unittest.TestCase):
    def test_cli_flags_and_helper_invariants(self):
        parser = qa.build_parser()
        defaults = parser.parse_args([])
        self.assertEqual(defaults.repeats, 3)
        self.assertEqual(defaults.max_sheet1, MAX_ATTACHMENTS_PER_SHEET)
        self.assertEqual(defaults.max_total, MAX_ATTACHMENTS_PER_WORKBOOK)
        self.assertEqual(defaults.stream_cells, 50_000)
        self.assertEqual(defaults.large_rows, 50_000)
        self.assertIsNone(defaults.write_evidence)

        custom = parser.parse_args([
            "--repeats", "2",
            "--max-sheet1", "500",
            "--max-total", "800",
            "--stream-cells", "400",
            "--large-rows", "200",
            "--write-evidence", "out/cap.json",
        ])
        self.assertEqual(custom.repeats, 2)
        self.assertEqual(custom.max_sheet1, 500)
        self.assertEqual(custom.max_total, 800)
        self.assertEqual(custom.stream_cells, 400)
        self.assertEqual(custom.large_rows, 200)
        self.assertEqual(custom.write_evidence, Path("out/cap.json"))

        # Budget constants
        self.assertEqual(qa.OPENING_BUDGET_SECONDS, 5)
        self.assertEqual(qa.VIEWPORT_READ_BUDGET_SECONDS, 0.150)
        self.assertEqual(qa.ROUNDTRIP_BUDGET_SECONDS, 300.0)
        self.assertEqual(qa.SERVICE_MEMORY_TARGET, 256 * 1024 * 1024)

        # RSS and UUID helpers
        self.assertIsNone(qa._mib(None))
        self.assertEqual(qa._mib(256 * 1024 * 1024), 256.0)
        dummy = type("DummySvc", (), {"phases": [{"peak_rss_bytes": 100}, {"peak_rss_bytes": 250}]})()
        self.assertEqual(qa._effective_peak_bytes(200, dummy), 250)
        self.assertEqual(qa._effective_peak_bytes(300, dummy), 300)
        self.assertEqual(qa._effective_peak_bytes(None, dummy), 250)
        qa._assert_rss_budget(128 * 1024 * 1024, "within-budget")
        with self.assertRaises(AssertionError):
            qa._assert_rss_budget(257 * 1024 * 1024, "over-budget")
        u1, u2 = qa._det_uuid(1), qa._det_uuid(2)
        self.assertNotEqual(u1, u2)
        self.assertEqual(u1, str(uuid.UUID(u1)))

    def test_builders_and_xml_verifiers_in_process(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            p_max = work / "max.dhwb"
            b_max = qa._build_max_bounds_attachments(p_max, sheet1_count=60, total_count=90)
            self.assertEqual(b_max["total_attachments"], 90)
            self.assertEqual(b_max["sheet1_attachments"], 60)
            with closing(Workbook(p_max)) as wb:
                self.assertEqual(wb.info()["format_version"], 14)

            p_stream = work / "stream.dhwb"
            x_stream = work / "stream.xlsx"
            b_stream = qa._build_streaming_attached_workbook(p_stream, attached_cells=30)
            with closing(Workbook(p_stream)) as wb:
                rep = ConversionReport()
                with wb.stream_workbook() as sheets:
                    xlsx_stream.write_workbook(x_stream, sheets, rep, lambda *_: None)
                self.assertEqual(rep.entries(), [])
            xml_counts = qa._verify_streaming_xlsx_xml(
                x_stream,
                expected_hl=b_stream["hyperlinks"],
                expected_cm=b_stream["comments"],
                expected_rt=b_stream["rich_text"],
            )
            self.assertEqual(xml_counts["xml_hyperlinks"], 10)
            self.assertEqual(xml_counts["xml_comments"], 10)
            self.assertEqual(xml_counts["xml_rich_runs"], 10)

            src_xlsx = work / "matrix.xlsx"
            out_xlsx = work / "matrix-out.xlsx"
            out_ods = work / "matrix-out.ods"
            qa._build_full_matrix_source_xlsx(src_xlsx)
            stage_path = work / "matrix.stage"
            stage_path.touch(mode=0o600)
            with ImportStage(stage_path) as st:
                rep = xlsx_stream.read_workbook(src_xlsx, {"mode": "formulas"}, st, lambda *_: None)
                summary = st.finish(rep, {"format": "xlsx", "mode": "formulas", "source": {"kind": "upload", "upload_id": "u1"}})
            self.assertEqual(summary["report_entries"], [])
            with closing(Workbook(work / "matrix.dhwb", create=True)) as wb:
                wb.mutate({
                    "action": "workbook_import",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": wb.state(),
                    "target": "replace_empty",
                    "stage_id": summary["stage_id"],
                    "stage_digest": summary["stage_digest"],
                    STAGE_PATH: str(stage_path),
                })
                rep_x = ConversionReport()
                with wb.stream_workbook() as sheets:
                    xlsx_stream.write_workbook(out_xlsx, sheets, rep_x, lambda *_: None)
                self.assertEqual(rep_x.entries(), [])
                rep_o = ConversionReport()
                with wb.stream_workbook() as sheets:
                    ods_stream.write_workbook(out_ods, sheets, rep_o, lambda *_: None)
                self.assertEqual(len(rep_o.entries()), 1)
                self.assertEqual(rep_o.entries()[0]["category"], "sheet.comment")
            qa._verify_full_xlsx_archive(out_xlsx)
            qa._verify_full_ods_archive(out_ods)

    def test_end_to_end_cli_smoke_all_workloads(self):
        with tempfile.TemporaryDirectory() as td:
            evidence_out = Path(td) / "smoke-capacity.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = qa.main([
                    "--repeats", "1",
                    "--max-sheet1", "300",
                    "--max-total", "450",
                    "--stream-cells", "300",
                    "--large-rows", "100",
                    "--skip-timing-budgets",
                    "--write-evidence", str(evidence_out),
                ])
            self.assertEqual(rc, 0)
            self.assertTrue(evidence_out.is_file())
            data = json.loads(evidence_out.read_text(encoding="utf-8"))
            self.assertEqual(data["format_version"], 14)
            self.assertEqual(data["calculation_version"], qa.CALCULATION_VERSION)
            for key in (
                "max_bounds_attachments",
                "streaming_roundtrip_50k",
                "large_structure_1m",
                "direct_sqlite_and_sigkill",
                "xlsx_ods_full_roundtrip_and_xml",
            ):
                self.assertTrue(data[key]["passed"], key)
            self.assertEqual(data["max_bounds_attachments"]["total_attachments"], 450)
            self.assertEqual(data["streaming_roundtrip_50k"]["attached_cells"], 300)
            self.assertEqual(data["streaming_roundtrip_50k"]["reimport_report_entries"], 0)
            self.assertEqual(data["large_structure_1m"]["initial_cells"], 2000)
            self.assertTrue(data["direct_sqlite_and_sigkill"]["zero_calc_invalidation_passed"])
            self.assertTrue(data["direct_sqlite_and_sigkill"]["v13_schema_reject_passed"])
            self.assertTrue(data["direct_sqlite_and_sigkill"]["zero_silent_repair_passed"])
            self.assertEqual(data["xlsx_ods_full_roundtrip_and_xml"]["xlsx_export_report_entries"], 0)
            self.assertEqual(data["xlsx_ods_full_roundtrip_and_xml"]["xlsx_reimport_report_entries"], 0)
            self.assertEqual(data["xlsx_ods_full_roundtrip_and_xml"]["ods_export_report_entries"], 1)
            self.assertEqual(data["xlsx_ods_full_roundtrip_and_xml"]["ods_reimport_report_entries"], 0)

    def test_capacity_evidence_file_meets_all_budgets(self):
        evidence = ROOT / "docs" / "design" / "evidence" / "excel-fidelity-5-capacity.json"
        self.assertTrue(evidence.is_file(), f"Missing capacity evidence file: {evidence}")
        data = json.loads(evidence.read_text(encoding="utf-8"))
        self.assertEqual(data["format_version"], 14)
        self.assertEqual(data["calculation_version"], 10)
        for key in (
            "max_bounds_attachments",
            "streaming_roundtrip_50k",
            "large_structure_1m",
            "direct_sqlite_and_sigkill",
            "xlsx_ods_full_roundtrip_and_xml",
        ):
            self.assertTrue(data[key]["passed"], key)

        # Scale counts
        self.assertEqual(data["max_bounds_attachments"]["sheets"], 3)
        self.assertEqual(data["max_bounds_attachments"]["sheet1_attachments"], MAX_ATTACHMENTS_PER_SHEET)
        self.assertEqual(data["max_bounds_attachments"]["total_attachments"], MAX_ATTACHMENTS_PER_WORKBOOK)
        self.assertEqual(data["streaming_roundtrip_50k"]["attached_cells"], 50_000)
        self.assertEqual(data["streaming_roundtrip_50k"]["reimport_report_entries"], 0)
        self.assertEqual(data["streaming_roundtrip_50k"]["reimported_attachments"], 50_000)
        self.assertEqual(data["large_structure_1m"]["initial_cells"], 1_000_000)

        # Timing budgets
        self.assertLessEqual(data["max_bounds_attachments"]["open_median_s"], 5.0)
        self.assertLessEqual(data["max_bounds_attachments"]["viewport_read_median_s"], 0.150)
        self.assertLessEqual(data["streaming_roundtrip_50k"]["roundtrip_total_s"], 300.0)

        # Direct SQLite, calculation isolation, and round-trip assertions
        ds = data["direct_sqlite_and_sigkill"]
        self.assertTrue(ds["direct_sqlite_clamping_passed"])
        self.assertTrue(ds["zero_silent_repair_passed"])
        self.assertTrue(ds["v13_schema_reject_passed"])
        self.assertTrue(ds["zero_calc_invalidation_passed"])
        rt = data["xlsx_ods_full_roundtrip_and_xml"]
        self.assertEqual(rt["xlsx_export_report_entries"], 0)
        self.assertEqual(rt["xlsx_reimport_report_entries"], 0)
        self.assertEqual(rt["ods_export_report_entries"], 1)
        self.assertEqual(rt["ods_reimport_report_entries"], 0)

        # RSS memory budgets (<= 256 MiB across every qualification phase)
        rss_limit = data["budgets"]["service_rss_mib"]
        self.assertEqual(rss_limit, 256.0)
        rss_samples = [
            ("max_bounds_attachments.peak_rss_mib", data["max_bounds_attachments"]["peak_rss_mib"]),
            ("streaming_roundtrip_50k.peak_rss_mib", data["streaming_roundtrip_50k"]["peak_rss_mib"]),
            ("large_structure_1m.peak_rss_mib", data["large_structure_1m"]["peak_rss_mib"]),
            ("direct_sqlite_and_sigkill.direct_peak_rss_mib", ds["direct_peak_rss_mib"]),
            ("direct_sqlite_and_sigkill.sigkill_victim_rss_mib", ds["sigkill_victim_rss_mib"]),
            ("direct_sqlite_and_sigkill.sigkill_recovery_rss_mib", ds["sigkill_recovery_rss_mib"]),
            ("xlsx_ods_full_roundtrip_and_xml.peak_rss_mib", rt["peak_rss_mib"]),
        ]
        for label, value in rss_samples:
            self.assertIsNotNone(value, label)
            self.assertGreater(value, 0.0, label)
            self.assertLessEqual(value, rss_limit, label)


if __name__ == "__main__":
    unittest.main()
