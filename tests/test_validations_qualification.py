# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the qualification harness without the benchmark sizes or timing gates."""
import os
from pathlib import Path
import tempfile
import unittest

from qualify_validations import recovery, streaming, structure


class QualificationTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.work = Path(root.name)

    def test_streaming(self):
        result = streaming(self.work, rows=1994)
        self.assertEqual(result["violations"], 2)
        self.assertLess(max(result["audit_sizes"]), 4 * 1024 * 1024)

    def test_reference_updates(self):
        self.assertEqual(structure(self.work, rows=501)["cells"], 10020)

    @unittest.skipUnless(os.name == "posix", "requires SIGKILL")
    def test_recovery(self):
        self.assertTrue(all(recovery(self.work).values()))
