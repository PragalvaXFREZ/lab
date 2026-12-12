"""Test fixtures. Tests need a real PostgreSQL server.

KAIZEN_TEST_ADMIN_URL points at a superuser on a disposable server. Each test
session creates the production shape: an owner role that owns the database and
runs the migrations, a gateway role that the app logs in as, and a reader role
for a dashboard. None is a superuser, so grant checks are real. All rows are
synthetic.
"""

import hashlib
import os
import secrets
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from kaizen_ingest.main import Settings, create_app
from kaizen_ingest.migrate import migrate

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
HERMES_TOKEN = "test-hermes-" + secrets.token_hex(8)
PHONE_TOKEN = "test-phone-" + secrets.token_hex(8)
TELEMETRY_TOKEN = "test-telemetry-" + secrets.token_hex(8)
RAW_TABLES = "raw.line, raw.doc_version, raw.inbox, raw.manifest, raw.source_status"


@pytest.fixture(scope="session")
def database():
    admin_url = os.environ.get("KAIZEN_TEST_ADMIN_URL")
    if not admin_url:
        pytest.fail("set KAIZEN_TEST_ADMIN_URL to a superuser URL on a disposable PostgreSQL server")
    suffix = secrets.token_hex(4)
    db = f"kaizen_test_{suffix}"
    roles = {
        "owner": f"kaizen_test_{suffix}",
        "app": f"kaizen_test_{suffix}_app",
        "reader": f"kaizen_test_{suffix}_read",
    }
    urls = {}
    with psycopg.connect(admin_url, autocommit=True) as conn:
        for key, role in roles.items():
            password = secrets.token_hex(16)
            conn.execute(sql.SQL("create role {} login password {}").format(sql.Identifier(role), sql.Literal(password)))
            urls[key] = make_conninfo(admin_url, user=role, password=password, dbname=db)
        conn.execute(sql.SQL("create database {} owner {}").format(sql.Identifier(db), sql.Identifier(roles["owner"])))
    migrate(urls["owner"], MIGRATIONS, roles["app"], roles["reader"])
    yield {
        **urls,
        "app_role": roles["app"],
        "reader_role": roles["reader"],
        "admin": make_conninfo(admin_url, dbname=db),
    }
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(db)))
        for role in roles.values():
            conn.execute(sql.SQL("drop role {}").format(sql.Identifier(role)))


@pytest.fixture
def admin(database):
    """A superuser connection to the test database, emptied before each test."""
    with psycopg.connect(database["admin"], autocommit=True) as conn:
        conn.execute(f"truncate {RAW_TABLES}")
        yield conn


def settings_for(database) -> Settings:
    return Settings(
        database_url=database["app"],
        token_hashes={
            "hermes-log": hashlib.sha256(HERMES_TOKEN.encode()).digest(),
            "phone": hashlib.sha256(PHONE_TOKEN.encode()).digest(),
            "hermes-telemetry": hashlib.sha256(TELEMETRY_TOKEN.encode()).digest(),
        },
    )


@pytest.fixture
def client(database, admin):
    with TestClient(create_app(settings_for(database))) as c:
        yield c


HERMES = {"Authorization": f"Bearer {HERMES_TOKEN}"}
PHONE = {"Authorization": f"Bearer {PHONE_TOKEN}"}
TELEMETRY = {"Authorization": f"Bearer {TELEMETRY_TOKEN}"}


def count(conn, table: str) -> int:
    return conn.execute(f"select count(*) from {table}").fetchone()[0]
