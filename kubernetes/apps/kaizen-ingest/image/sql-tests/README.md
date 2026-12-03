# sql-tests

Checks for the `fact` and `mart` layers in [`../migrations/002_fact.sql`](../migrations/002_fact.sql) and
[`../migrations/003_mart.sql`](../migrations/003_mart.sql). Every script runs with `uv run`, which installs its one
dependency (`psycopg`) from the inline metadata.

| Script | What it does | Data |
|---|---|---|
| `run.py URL` | Creates a throwaway database, applies the migrations twice, loads synthetic lines, checks the fold rules and the four invariants, compares the fold with a copy of `planlog.day_state` on 400 random notes, and drops the database | Synthetic only |
| `oracle.py URL --counts-tsv F --expect F` | Compares `mart.counts` with numbers Hermes published. Exits 1 on any difference | Reads a database that holds the real log; the expected numbers come from files outside this repo |
| `load_folder.py URL DIR` | Loads a local copy of the daily-planning folder into `raw.*` the way the gateway stores it, then runs the manifest check (row count and sha256 per file) | Real, local only |

`run.py` uses `../migrations/001_raw.sql` when it exists and `raw_contract.sql` (the raw tables as the contract
states them) when it does not.

## How the layers work

- `fact` holds views and functions over `raw.line` and `raw.doc_version`. Nothing is stored, so no job must rebuild
  it after an ingest. `fact.day_item(as_of)` is `planlog.day_state`: one row per day and item, latest by file line
  then array position, week-scope notes skipped, rows that end `dropped` removed.
- `mart.day(as_of)` gives one row per calendar day. `mart.counts(day_from, day_to, as_of, by_week)` sums days per ISO
  week or over a range and returns the counts with the four invariants. `mart.weekly` is `mart.counts()` as of now.
- `as_of` cuts notes, messages and check-ins by their own `at` stamp. It is how a published weekly page is reproduced.
- `mart.study_item` and `mart.standing_item` are operator input. Load the item slugs as rows; they are never in git.

## The four invariants

None is defined in the Hermes code. Each is a default that can change without a data migration, because the counts
behind each ratio are returned too.

| Invariant | Column | Definition |
|---|---|---|
| Say/Do | `say_do` | planned rows that ended `done` / planned rows (`done` / `planned`) |
| Unplanned drift | `drift` | unplanned rows that ended `done` or `partly` / all rows that ended `done` or `partly`. `drift_without_standing` leaves out standing items |
| Study cadence | `study_days` | days with a row for a study item; `study_done_days`, `study_partly_days` beside it |
| Tracking adherence | `adherence` | elapsed days that are not off, with at least one planned row and at least one message, over elapsed days that are not off. Stricter counts: `adherence_before_start_days`, `adherence_voice_reflection_days` |

`unplanned_done` counts done or partly, as Hermes does on the weekly page. `unplanned_done_only` counts done only.
