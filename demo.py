"""Create a synthetic sparse-ID invoice table and compare two backfills."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from backfill_guard import main

SAFE = """UPDATE invoices SET total_cents = subtotal_cents + tax_cents
WHERE id BETWEEN :lo AND :hi AND total_cents IS NULL"""
UNSAFE = """UPDATE invoices SET total_cents = COALESCE(total_cents, subtotal_cents) + tax_cents
WHERE id BETWEEN :lo AND :hi"""


def create(path):
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE invoices (id INTEGER PRIMARY KEY, subtotal_cents INTEGER NOT NULL,
        tax_cents INTEGER NOT NULL, total_cents INTEGER);
        INSERT INTO invoices VALUES
          (10, 500, 30, NULL), (13, 2000, 120, NULL), (21, 750, 45, NULL),
          (49, 300, 18, NULL), (121, 1100, 66, NULL), (310, 700, 42, 742);
        """)


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        db, script = Path(d) / "invoices.db", Path(d) / "backfill.sql"
        create(db)
        args = [str(db), str(script), "--table", "invoices", "--batch-size", "2", "--interrupt", "2"]
        for label, sql, expected in [("Safe fill", SAFE, 0), ("Unsafe increment", UNSAFE, 1)]:
            print(label)
            script.write_text(sql, encoding="utf-8")
            if main(args) != expected:
                raise SystemExit(f"Unexpected {label} result")
