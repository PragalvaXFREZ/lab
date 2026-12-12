"""Apply every migrations/NNN_*.sql file in name order, each at most once.

The ledger table public.kaizen_migrations records each applied file and its
SHA-256. A file already applied is skipped. A file whose bytes changed after it
was applied stops the run: write a new file instead of editing an old one.
An advisory lock keeps two runs from applying the same file.

The run connects as the owner of the database. After the files, it sets the
privileges of the gateway role (APP_ROLE) on schema raw to exactly GRANTS, so
the gateway can append rows but cannot change, delete or re-grant them.

If READER_ROLE is set, the run also sets that role's privileges to exactly
SELECT on the run-telemetry views in READER_VIEWS. It is the login a dashboard
uses. It cannot read schema raw or mart, or any other view of schema fact.

Usage: DATABASE_URL=<owner> APP_ROLE=<gateway role> [READER_ROLE=<role>] python -m kaizen_ingest.migrate
"""

import hashlib
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

LOCK_KEY = 0x6B61697A656E  # "kaizen"

LEDGER = """
create table if not exists public.kaizen_migrations (
    name       text        primary key,
    sha256     text        not null,
    applied_at timestamptz not null default now()
)
"""

GRANTS = """
revoke all on all tables in schema raw from {app};
revoke all on all sequences in schema raw from {app};
revoke all on schema raw from {app};
grant usage on schema raw to {app};
grant select, insert on all tables in schema raw to {app};
grant update on raw.source_status to {app};
grant usage on all sequences in schema raw to {app};
"""

# The run-telemetry views of 004_telemetry.sql. A view added later is not
# readable until it is listed here.
READER_VIEWS = ("run_outcome", "run_failure", "run_period", "run_total", "provider_period", "provider_total")

READER_RESET = """
revoke all on all tables in schema raw, fact, mart from {reader};
revoke all on schema raw, fact, mart from {reader};
grant usage on schema fact to {reader};
"""


def migration_files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob("[0-9][0-9][0-9]_*.sql"))


def migrate(database_url: str, directory: Path, app_role: str, reader_role: str | None = None) -> list[str]:
    """Return the names of the files applied by this run."""
    applied_now = []
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            conn.execute(LEDGER)
            done = dict(conn.execute("select name, sha256 from public.kaizen_migrations").fetchall())
            for path in migration_files(directory):
                body = path.read_bytes()
                digest = hashlib.sha256(body).hexdigest()
                if path.name in done:
                    if done[path.name] != digest:
                        raise SystemExit(f"{path.name} changed after it was applied; add a new migration instead")
                    continue
                with conn.transaction():
                    conn.execute(body.decode("utf-8"))
                    conn.execute(
                        "insert into public.kaizen_migrations (name, sha256) values (%s, %s)",
                        (path.name, digest),
                    )
                applied_now.append(path.name)
            with conn.transaction():
                conn.execute(sql.SQL(GRANTS).format(app=sql.Identifier(app_role)))
                if reader_role:
                    reader = sql.Identifier(reader_role)
                    conn.execute(sql.SQL(READER_RESET).format(reader=reader))
                    for view in READER_VIEWS:
                        conn.execute(sql.SQL("grant select on {} to {}").format(sql.Identifier("fact", view), reader))
        finally:
            conn.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
    return applied_now


def main() -> None:
    directory = Path(os.environ.get("MIGRATIONS_DIR", "/app/migrations"))
    if not migration_files(directory):
        raise SystemExit(f"no migrations found in {directory}")
    applied = migrate(
        os.environ["DATABASE_URL"], directory, os.environ["APP_ROLE"], os.environ.get("READER_ROLE") or None
    )
    print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none'}", file=sys.stderr)


if __name__ == "__main__":
    main()
