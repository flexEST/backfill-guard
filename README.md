# Backfill Guard

Rehearse a batched SQLite data migration before shipping it. Backfill Guard uses
SQLite's backup API to copy your database, rolls back a selected batch on one
copy, and replays the migration from the beginning. It flags row differences
whether they appear on restart or only after a fully completed run is repeated.

A classic bug: a backfill adds tax to stored totals. The first pass looks fine
until a worker restarts and adds tax again to the batches it already committed.

## Try it

Requires Python 3.11+; no dependencies or server.

```sh
python demo.py
python -m unittest discover -s tests -v
```

The demo checks six synthetic invoices with sparse IDs. The safe fill updates five
missing totals. The unsafe increment reports restart drift for IDs 10 and 13
(the committed first batch), and repeat drift for all six IDs.

## Run against your database

Put one trusted UPDATE statement in a file, e.g. `backfill.sql`:

```sql
UPDATE invoices
SET total_cents = subtotal_cents + tax_cents
WHERE id BETWEEN :lo AND :hi AND total_cents IS NULL;
```

```sh
python backfill_guard.py invoices.db backfill.sql \
  --table invoices --key id --batch-size 1000 --interrupt 2
```

The key must be a sole `INTEGER PRIMARY KEY`; `:lo` and `:hi` are inclusive bounds
for each batch of original key values. Every batch has its own transaction.
Keep the original keys stable and use inputs that resemble production data.
Choose an interruption after batch 1 to exercise replay of a committed prefix.
The source is opened read-only, copies are disposable, and no row values
are included in the JSON report (primary keys are included).

- `backfill_changes`: IDs inserted, deleted, or updated on the normal pass.
- `restart_drift`: normal pass versus rollback and replay from batch 1.
- `repeat_drift`: normal pass versus a complete second execution.
- Exit codes: `0` had no observed drift; `1` had drift; `2` indicates an invalid
  request or a database/SQL error.

## Scope

SQLite only. This simulates an uncommitted batch being rolled back and its
connection closed; it does not kill a process or simulate filesystem failure.
It compares the nominated table only, not trigger side effects on other tables.
Use trusted local SQL and databases. The tool does not prove business
correctness, check whether the UPDATE actually uses the supplied parameters
as range bounds, exercise concurrency, or enforce a particular checkpoint
strategy. Row snapshots are held in memory; use a representative SQLite copy for
large datasets. Nothing is applied to production.
