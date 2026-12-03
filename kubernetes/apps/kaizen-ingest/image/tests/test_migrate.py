"""The migrate step applies each file once, in order, and refuses edited history."""

import shutil

import psycopg
import pytest
from psycopg import sql

from conftest import MIGRATIONS
from kaizen_ingest.migrate import migrate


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
