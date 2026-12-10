"""Offline tests for the 31-term real-DB acceptance preflight.

Run: uv run --offline --no-sync python tests/browser/test_real_data_acceptance.py

These tests inspect real SQLite metadata and local validation logic only; they
do not mock HTTP endpoints or create browser interactions or report artifacts.
"""
import contextlib
import io
import unittest
from pathlib import Path

import real_data_acceptance as acceptance


class RealDatabasePreflightTests(unittest.TestCase):
    def test_requires_exactly_31_published_terms_for_final_run(self):
        thirty_one = [f"{year}{term}" for year in range(100, 116) for term in (1, 2)]
        thirty_one = thirty_one[:31]
        acceptance.require_semester_count(thirty_one, 31)
        with self.assertRaisesRegex(acceptance.DatasetNotReady, "目前有 1 個"):
            acceptance.require_semester_count(["1151"], 31)

    def test_check_only_uses_real_database_and_does_not_emit_report_files(self):
        db = acceptance.DEFAULT_DB
        if not db.is_file():
            self.skipTest(f"real course database unavailable: {db}")
        semesters = acceptance.published_semesters(db)
        self.assertTrue(semesters)
        before = {path for path in (acceptance.ROOT / "artifacts/final-report").glob("*")
                  if path.is_dir()}
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            acceptance.main(["--db", str(db), "--expected-semesters", str(len(semesters)),
                             "--check-only"])
        after = {path for path in (acceptance.ROOT / "artifacts/final-report").glob("*")
                 if path.is_dir()}
        self.assertEqual(before, after)
        self.assertIn('"ready": true', stdout.getvalue())
        self.assertIn('"published_semesters"', stdout.getvalue())

    def test_check_only_rejects_1151_as_a_31_term_deliverable(self):
        db = acceptance.DEFAULT_DB
        if not db.is_file():
            self.skipTest(f"real course database unavailable: {db}")
        semesters = acceptance.published_semesters(db)
        if len(semesters) == 31:
            self.skipTest("the default real DB now contains all 31 terms")
        with self.assertRaisesRegex(acceptance.DatasetNotReady, "拒絕產生正式驗收素材"):
            acceptance.main(["--db", str(db), "--check-only"])


if __name__ == "__main__":
    unittest.main()
