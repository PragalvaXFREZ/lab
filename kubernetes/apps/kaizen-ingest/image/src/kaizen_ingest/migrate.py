"""Apply every migrations/NNN_*.sql file in name order, each at most once.

The ledger table public.kaizen_migrations records each applied file and its
SHA-256. A file already applied is skipped. A file whose bytes changed after it
was applied stops the run: write a new file instead of editing an old one.
An advisory lock keeps two runs from applying the same file.

The run connects as the owner of the database. After the files, it sets the
privileges of the gateway role (APP_ROLE) on schema raw to exactly GRANTS, so
the gateway can append rows but cannot change, delete or re-grant them.

Usage: DATABASE_URL=<owner> APP_ROLE=<gateway role> python -m kaizen_ingest.migrate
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


def migration_files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob("[0-9][0-9][0-9]_*.sql"))


def migrate(database_url: str, directory: Path, app_role: str) -> list[str]:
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
        finally:
            conn.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
    return applied_now


def main() -> None:
    directory = Path(os.environ.get("MIGRATIONS_DIR", "/app/migrations"))
    if not migration_files(directory):
        raise SystemExit(f"no migrations found in {directory}")
    applied = migrate(os.environ["DATABASE_URL"], directory, os.environ["APP_ROLE"])
    print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none'}", file=sys.stderr)


if __name__ == "__main__":
    main()
