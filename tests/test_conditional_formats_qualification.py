# SPDX-License-Identifier: GPL-3.0-only
import os
from pathlib import Path
import tempfile
import unittest

from qualify_conditional_formats import scales, structure, recovery


class ConditionalQualification(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_cold_and_warm(self):
        run = scales(self.root,1000,transfer=True)
        self.assertEqual(run["cold"],run["warm"])
        self.assertNotEqual(run["cold"],run["after_edit"])

    def test_structure(self):
        self.assertTrue(structure(self.root,501)["cancelled_structure_rolled_back"])

    @unittest.skipUnless(os.name=="posix","SIGKILL")
    def test_recovery(self):
        self.assertTrue(all(recovery(self.root).values()))
