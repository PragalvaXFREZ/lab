"""The migrate step applies each file once, in order, and refuses edited history."""

import shutil

import psycopg
import pytest
from psycopg import sql

from conftest import MIGRATIONS
from kaizen_ingest.migrate import READER_VIEWS, migrate


def test_second_run_applies_nothing(database):
    assert migrate(database["owner"], MIGRATIONS, database["app_role"]) == []


def test_new_files_apply_in_order_once(database, tmp_path):
    shutil.copytree(MIGRATIONS, tmp_path, dirs_exist_ok=True)
    (tmp_path / "998_test_b.sql").write_text("create table if not exists public.t_order (step text);"
                                             "insert into public.t_order values ('b');")
    (tmp_path / "997_test_a.sql").write_text("create table public.t_order (step text);"
                                             "insert into public.t_order values ('a');")
    assert migrate(database["owner"], tmp_path, database["app_role"]) == ["997_test_a.sql", "998_test_b.sql"]
    assert migrate(database["owner"], tmp_path, database["app_role"]) == []
    with psycopg.connect(database["owner"]) as conn:
        assert [r[0] for r in conn.execute("select step from public.t_order")] == ["a", "b"]


def test_a_failing_file_leaves_no_trace(database, tmp_path):
    shutil.copytree(MIGRATIONS, tmp_path, dirs_exist_ok=True)
    (tmp_path / "999_test_bad.sql").write_text("create table public.t_bad (x int); select 1/0;")
    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate(database["owner"], tmp_path, database["app_role"])
    with psycopg.connect(database["owner"]) as conn:
        assert conn.execute("select to_regclass('public.t_bad')").fetchone()[0] is None
        names = [r[0] for r in conn.execute("select name from public.kaizen_migrations")]
    assert "999_test_bad.sql" not in names


def test_editing_an_applied_file_stops_the_run(database, tmp_path):
    shutil.copytree(MIGRATIONS, tmp_path, dirs_exist_ok=True)
    (tmp_path / "001_raw.sql").write_text("-- edited\n" + (MIGRATIONS / "001_raw.sql").read_text())
    with pytest.raises(SystemExit, match="changed after it was applied"):
        migrate(database["owner"], tmp_path, database["app_role"])


def test_each_run_resets_the_gateway_role_to_its_grants(database, tmp_path):
    with psycopg.connect(database["owner"], autocommit=True) as conn:
        conn.execute(sql.SQL("grant delete on raw.line to {}").format(sql.Identifier(database["app_role"])))
    shutil.copytree(MIGRATIONS, tmp_path, dirs_exist_ok=True)
    (tmp_path / "996_test_table.sql").write_text("create table raw.t_new (x int);")
    migrate(database["owner"], tmp_path, database["app_role"])
    with psycopg.connect(database["app"], autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("delete from raw.line")
        conn.execute("insert into raw.t_new values (1)")  # a new raw table is append-only for it too
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("delete from raw.t_new")
    with psycopg.connect(database["owner"], autocommit=True) as conn:
        conn.execute("drop table raw.t_new")


def test_the_reader_role_reads_the_run_telemetry_views_and_nothing_else(database):
    with psycopg.connect(database["reader"], autocommit=True) as conn:
        for view in READER_VIEWS:
            conn.execute(sql.SQL("select * from {} limit 1").format(sql.Identifier("fact", view))).fetchall()
        # The planning facts, the raw lines and the marts are not for a dashboard login.
        for other in ("fact.item", "fact.message", "raw.line", "raw.doc_version", "mart.weekly"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(f"select 1 from {other} limit 1")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("create table fact.reader_made_this (x int)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("insert into raw.source_status default values")


def test_each_run_resets_the_reader_role_to_its_views(database):
    reader = sql.Identifier(database["reader_role"])
    with psycopg.connect(database["owner"], autocommit=True) as conn:
        conn.execute(sql.SQL("grant select on fact.item to {}").format(reader))
        conn.execute(sql.SQL("grant usage on schema raw to {}").format(reader))
        conn.execute(sql.SQL("grant select on raw.line to {}").format(reader))
    migrate(database["owner"], MIGRATIONS, database["app_role"], database["reader_role"])
    with psycopg.connect(database["reader"], autocommit=True) as conn:
        conn.execute("select 1 from fact.run_failure limit 1")
        for other in ("fact.item", "raw.line"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(f"select 1 from {other} limit 1")


def test_without_a_reader_role_a_run_grants_nothing_new(database):
    # The pinned job of an older deployment sets no READER_ROLE. Its run must still pass.
    assert migrate(database["owner"], MIGRATIONS, database["app_role"]) == []

