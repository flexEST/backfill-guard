from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from backfill_guard import main, rehearse
from demo import SAFE, UNSAFE, create


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "source with #.db"
        create(self.path)

    def rehearse(self, sql=SAFE, interrupt=2, key="id"):
        return rehearse(self.path, sql, "invoices", key, 2, interrupt)

    def test_safe_fills_only_missing_values(self):
        result = self.rehearse()
        self.assertTrue(result["passed"])
        self.assertEqual(result["backfill_changes"], {
            "inserted": [], "deleted": [], "updated": [10, 13, 21, 49, 121]
        })
        self.assertEqual(result["committed_before_restart"], 1)

    def test_non_idempotent_backfill_catches_replayed_prefix(self):
        result = self.rehearse(UNSAFE)
        self.assertFalse(result["passed"])
        self.assertEqual(result["restart_drift"]["updated"], [10, 13])
        self.assertEqual(result["repeat_drift"]["updated"], [10, 13, 21, 49, 121, 310])

    def test_first_batch_interruption_does_not_detect_prefix_drift(self):
        result = self.rehearse(UNSAFE, interrupt=1)
        self.assertEqual(result["restart_drift"]["updated"], [])
        self.assertFalse(result["passed"])

    def test_original_database_unchanged(self):
        original = self.path.read_bytes()
        self.rehearse()
        self.assertEqual(self.path.read_bytes(), original)

    def test_missing_batch_rejected(self):
        with self.assertRaisesRegex(ValueError, "existing batch"):
            self.rehearse(interrupt=4)

    def test_wrong_key_rejected(self):
        with self.assertRaisesRegex(ValueError, "sole INTEGER"):
            self.rehearse(key="tax_cents")

    def test_multiple_statements_rejected(self):
        with self.assertRaises(sqlite3.Error):
            self.rehearse(SAFE + "; DELETE FROM invoices;")

    def test_missing_source_not_created(self):
        self.path.unlink()
        with self.assertRaises(sqlite3.Error):
            self.rehearse()
        self.assertFalse(self.path.exists())

    def test_cli_exit_codes(self):
        file = self.path.with_suffix(".sql")
        args = [str(self.path), str(file), "--table", "invoices", "--batch-size", "2"]
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            for sql, code in [(SAFE, 0), (UNSAFE, 1), ("DELETE FROM invoices", 2)]:
                file.write_text(sql, encoding="utf-8")
                self.assertEqual(main(args), code)


if __name__ == "__main__":
    unittest.main()
