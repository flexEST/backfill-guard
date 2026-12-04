"""Rehearse a restartable SQLite backfill against disposable copies."""
import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing
from tempfile import TemporaryDirectory

IDENT = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*\Z")


def ident(name):
    if not IDENT.fullmatch(name):
        raise ValueError(f"unsupported identifier: {name!r}")
    return '"' + name + '"'


def seed(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as dest:
            src.backup(dest)


def inspect(db, table, key):
    columns = db.execute(f"PRAGMA table_info({ident(table)})").fetchall()
    if not columns:
        raise ValueError(f"missing table: {table}")
    pk = [(row[1], row[2].upper()) for row in columns if row[5]]
    if pk != [(key, "INTEGER")]:
        raise ValueError("key must be the table's sole INTEGER PRIMARY KEY")
    return tuple(row[1] for row in columns)


def snapshot(db, table, columns, key):
    fields = ", ".join(map(ident, columns))
    return {row[columns.index(key)]: tuple(row) for row in db.execute(
        f"SELECT {fields} FROM {ident(table)}"
    )}


def diff(before, after):
    return {
        "inserted": sorted(after.keys() - before.keys()),
        "deleted": sorted(before.keys() - after.keys()),
        "updated": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
    }


def run_batches(path, sql, batches, rollback_at=None):
    """Run trusted SQL with only row writes permitted; own commit boundaries."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.enable_load_extension(False)

        def allowed(action, arg1, arg2, *_):
            if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() == "load_extension":
                return sqlite3.SQLITE_DENY
            return (sqlite3.SQLITE_OK if action in {
                sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_DELETE,
                sqlite3.SQLITE_RECURSIVE,
            } else sqlite3.SQLITE_DENY)

        for number, (low, high) in enumerate(batches, 1):
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.set_authorizer(allowed)
                try:
                    db.execute(sql, {"lo": low, "hi": high})
                finally:
                    db.set_authorizer(None)
                if number == rollback_at:
                    db.rollback()
                    return number - 1
    return len(batches)


def rehearse(source, sql, table, key, batch_size, interrupt):
    if batch_size < 1 or interrupt < 1:
        raise ValueError("batch size and interruption number must be positive")
    if not re.match(r"\s*UPDATE\s", sql, re.I):
        raise ValueError("provide one UPDATE statement")
    if ":lo" not in sql or ":hi" not in sql:
        raise ValueError("UPDATE must use the :lo and :hi batch parameters")
    with TemporaryDirectory(prefix="backfill-guard-") as directory:
        baseline, restarted = (Path(directory) / name for name in ("baseline.db", "restart.db"))
        seed(source, baseline)
        seed(baseline, restarted)
        with closing(sqlite3.connect(baseline)) as db:
            columns = inspect(db, table, key)
            before = snapshot(db, table, columns, key)
        ids = sorted(before)
        batches = [(ids[i], ids[min(i+batch_size, len(ids))-1])
                   for i in range(0, len(ids), batch_size)]
        if not 1 <= interrupt <= len(batches):
            raise ValueError(f"interruption must name an existing batch (found {len(batches)})")

        def read(path):
            with closing(sqlite3.connect(path)) as db:
                return snapshot(db, table, columns, key)

        run_batches(baseline, sql, batches)
        expected = read(baseline)
        committed = run_batches(restarted, sql, batches, rollback_at=interrupt)
        # Deliberately replay *all* batches, including previously committed ones.
        run_batches(restarted, sql, batches)
        received = read(restarted)
        run_batches(baseline, sql, batches)
        repeated = read(baseline)
        restart_diff = diff(expected, received)
        repeat_diff = diff(expected, repeated)
        return {
            "passed": not any(restart_diff.values()) and not any(repeat_diff.values()),
            "batches": len(batches),
            "interrupted_batch": interrupt,
            "committed_before_restart": committed,
            "backfill_changes": diff(before, expected),
            "restart_drift": restart_diff,
            "repeat_drift": repeat_diff,
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("sql", type=Path, help="trusted SQL file containing one UPDATE")
    parser.add_argument("--table", required=True)
    parser.add_argument("--key", default="id")
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--interrupt", type=int, default=1, help="1-based batch to roll back")
    args = parser.parse_args(argv)
    try:
        report = rehearse(args.database, args.sql.read_text(encoding="utf-8"),
                          args.table, args.key, args.batch_size, args.interrupt)
    except (sqlite3.Error, OSError, ValueError) as error:
        print(f"backfill-guard: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
