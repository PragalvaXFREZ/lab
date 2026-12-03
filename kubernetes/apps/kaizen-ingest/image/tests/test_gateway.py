"""Behaviour of the HTTP contract, checked against what lands in the database."""

import hashlib
import json

import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import HERMES, PHONE, count, settings_for
from kaizen_ingest.main import create_app


def lines(file="log/notes.jsonl", rows=(("a", 1), ("b", 2)), source="hermes-log"):
    return {"source": source, "file": file, "rows": [{"line_no": n, "raw": r} for r, n in rows]}


def all_raw_counts(conn) -> int:
    return sum(count(conn, t) for t in ("raw.line", "raw.doc_version", "raw.inbox", "raw.manifest", "raw.source_status"))


# --- Auth --------------------------------------------------------------------

REFUSED = [
    ("no token", "post", "/v1/lines", {}, lines(), 401),
    ("wrong token", "post", "/v1/lines", {"Authorization": "Bearer nope"}, lines(), 401),
    ("not bearer", "post", "/v1/lines", {"Authorization": "Basic abc"}, lines(), 401),
    ("phone token on a hermes-log endpoint", "post", "/v1/lines", PHONE, lines(), 403),
    ("phone token on docs", "put", "/v1/docs", PHONE, {"source": "hermes-log", "path": "log/items.json", "raw": "{}"}, 403),
    ("phone token on manifest", "post", "/v1/manifest", PHONE, {"source": "hermes-log", "files": []}, 403),
    ("hermes-log token on the phone endpoint", "post", "/v1/inbox", HERMES, {"entries": []}, 403),
    ("hermes-log token naming another source", "post", "/v1/lines", HERMES, lines(source="phone"), 403),
    ("no token on inbox", "post", "/v1/inbox", {}, {"entries": []}, 401),
]


@pytest.mark.parametrize("name,method,path,headers,body,status", REFUSED, ids=[r[0] for r in REFUSED])
def test_refused_requests_write_nothing(client, admin, name, method, path, headers, body, status):
    resp = client.request(method, path, headers=headers, json=body)
    assert resp.status_code == status
    assert all_raw_counts(admin) == 0


def test_auth_failures_are_counted(client):
    client.post("/v1/lines", json=lines())
    client.post("/v1/lines", headers={"Authorization": "Bearer nope"}, json=lines())
    client.post("/v1/lines", headers=PHONE, json=lines())
    text = client.get("/metrics").text
    assert 'kaizen_ingest_auth_failures_total{reason="missing"} 1' in text
    assert 'kaizen_ingest_auth_failures_total{reason="unknown"} 1' in text
    assert 'kaizen_ingest_auth_failures_total{reason="wrong_source"} 1' in text


# --- /v1/lines ---------------------------------------------------------------


def test_lines_insert_then_replay_is_all_duplicate(client, admin):
    first = client.post("/v1/lines", headers=HERMES, json=lines())
    assert first.json() == {"inserted": 2, "duplicate": 0, "conflict": 0}
    again = client.post("/v1/lines", headers=HERMES, json=lines())
    assert again.json() == {"inserted": 0, "duplicate": 2, "conflict": 0}
    assert count(admin, "raw.line") == 2


def test_lines_store_exact_text_and_hash(client, admin):
    raw = '{"at": "2026-11-16T09:00:00+05:45", "text": "café ✓"}'
    client.post("/v1/lines", headers=HERMES, json=lines(rows=((raw, 1),)))
    stored, digest = admin.execute("select raw, sha256 from raw.line").fetchone()
    assert stored == raw
    assert bytes(digest) == hashlib.sha256(raw.encode()).digest()


def test_conflict_is_counted_and_not_written(client, admin):
    client.post("/v1/lines", headers=HERMES, json=lines())
    resp = client.post("/v1/lines", headers=HERMES, json=lines(rows=(("a", 1), ("B", 2), ("c", 3))))
    assert resp.json() == {"inserted": 1, "duplicate": 1, "conflict": 1}
    assert admin.execute("select raw from raw.line where line_no = 2").fetchone()[0] == "b"
    assert 'kaizen_ingest_conflicts_total{source="hermes-log"} 1' in client.get("/metrics").text


@pytest.mark.parametrize(
    "body,status",
    [
        (lines(rows=(("a", 1), ("b", 1))), 422),  # line_no repeats
        (lines(rows=(("a\nb", 1),)), 422),  # a newline inside a line
        (lines(rows=(("a", 0),)), 422),  # line_no starts at 1
        (lines(file="../etc/passwd"), 422),
        (lines(file="/abs.jsonl"), 422),
        (lines(rows=tuple(("x", n) for n in range(1, 502))), 422),  # more than 500 rows
        (lines(rows=(("nul\u0000", 1),)), 422),
        ({**lines(), "extra": 1}, 422),
    ],
)
def test_bad_line_batches_are_refused_whole(client, admin, body, status):
    assert client.post("/v1/lines", headers=HERMES, json=body).status_code == status
    assert count(admin, "raw.line") == 0


def test_lines_that_are_not_jsonb_are_stored_reconciled_and_counted(client, admin):
    # raw is a byte copy of the file, so a blank, torn or non-standard line is
    # kept and the manifest still matches. The gauge makes it visible.
    raws = ("", '{"a":', '{"a": NaN}', '{"a": "x\\u0000y"}', '{"ok": 1}')
    resp = client.post("/v1/lines", headers=HERMES, json=lines(rows=tuple((r, n) for n, r in enumerate(raws, 1))))
    assert resp.json() == {"inserted": 5, "duplicate": 0, "conflict": 0}
    manifest = {"source": "hermes-log", "files": [{"file": "log/notes.jsonl", "lines": 5, "sha256": file_sha(*raws)}]}
    assert client.post("/v1/manifest", headers=HERMES, json=manifest).json()["reconciled"] is True
    text = client.get("/metrics").text
    assert 'kaizen_ingest_unparsed_lines{source="hermes-log"} 4' in text
    assert 'kaizen_ingest_unparsed_lines{source="phone"} 0' in text


def test_body_over_two_megabytes_is_refused(client, admin):
    big = lines(rows=(("x" * (2 * 1024 * 1024), 1),))
    assert client.post("/v1/lines", headers=HERMES, json=big).status_code == 413
    assert count(admin, "raw.line") == 0


@pytest.mark.parametrize("content", [b"{nope", b"[" * 200_000], ids=["not json", "nested too deep"])
def test_not_json_is_refused(client, admin, content):
    resp = client.post("/v1/lines", headers={**HERMES, "Content-Type": "application/json"}, content=content)
    assert resp.status_code == 400


# --- /v1/docs ----------------------------------------------------------------


def test_docs_store_a_version_only_when_the_text_changes(client, admin):
    doc = {"source": "hermes-log", "path": "log/items.json", "raw": '{"a": 1}'}
    first = client.put("/v1/docs", headers=HERMES, json=doc).json()
    assert first == {"result": "stored", "sha256": hashlib.sha256(b'{"a": 1}').hexdigest()}
    assert client.put("/v1/docs", headers=HERMES, json=doc).json()["result"] == "unchanged"
    assert client.put("/v1/docs", headers=HERMES, json={**doc, "raw": '{"a": 2}'}).json()["result"] == "stored"
    # Going back to an older text is a change from the newest version.
    assert client.put("/v1/docs", headers=HERMES, json=doc).json()["result"] == "stored"
    assert count(admin, "raw.doc_version") == 3


# --- /v1/manifest ------------------------------------------------------------


def file_sha(*raws: str) -> str:
    return hashlib.sha256("".join(r + "\n" for r in raws).encode()).hexdigest()


def last_success(conn, source="hermes-log"):
    row = conn.execute("select last_success from raw.source_status where source = %s", (source,)).fetchone()
    return row and row[0]


def test_manifest_that_matches_reconciles_and_sets_last_success(client, admin):
    client.post("/v1/lines", headers=HERMES, json=lines())
    client.put("/v1/docs", headers=HERMES, json={"source": "hermes-log", "path": "log/items.json", "raw": "{}"})
    manifest = {
        "source": "hermes-log",
        "files": [{"file": "log/notes.jsonl", "lines": 2, "sha256": file_sha("a", "b")}],
        "docs": [{"path": "log/items.json", "sha256": hashlib.sha256(b"{}").hexdigest()}],
    }
    resp = client.post("/v1/manifest", headers=HERMES, json=manifest)
    assert resp.json() == {"reconciled": True, "mismatches": []}
    assert last_success(admin) is not None
    assert admin.execute("select reconciled from raw.manifest").fetchone()[0] is True


def test_empty_file_reconciles_with_the_empty_hash(client, admin):
    manifest = {"source": "hermes-log", "files": [{"file": "log/new.jsonl", "lines": 0, "sha256": file_sha()}]}
    assert client.post("/v1/manifest", headers=HERMES, json=manifest).json()["reconciled"] is True


@pytest.mark.parametrize(
    "files,docs,mismatch",
    [
        ([{"file": "log/notes.jsonl", "lines": 3, "sha256": file_sha("a", "b", "c")}], [],
         {"file": "log/notes.jsonl", "have_lines": 2, "want_lines": 3}),
        ([{"file": "log/notes.jsonl", "lines": 2, "sha256": file_sha("a", "X")}], [],
         {"file": "log/notes.jsonl", "have_lines": 2, "want_lines": 2}),
        ([{"file": "log/notes.jsonl", "lines": 2, "sha256": file_sha("a", "b")}],
         [{"path": "log/items.json", "sha256": "0" * 64}], {"path": "log/items.json", "have_sha256": None}),
        ([], [], {"file": "log/notes.jsonl", "have_lines": 2, "want_lines": None}),
    ],
    ids=["missing line", "same count, other bytes", "doc never sent", "stored file not listed"],
)
def test_manifest_that_differs_does_not_reconcile(client, admin, files, docs, mismatch):
    client.post("/v1/lines", headers=HERMES, json=lines())
    resp = client.post("/v1/manifest", headers=HERMES, json={"source": "hermes-log", "files": files, "docs": docs}).json()
    assert resp["reconciled"] is False
    assert len(resp["mismatches"]) == 1 and mismatch.items() <= resp["mismatches"][0].items()
    assert last_success(admin) is None
    assert admin.execute("select reconciled from raw.manifest").fetchone()[0] is False


def test_stored_doc_not_listed_does_not_reconcile(client, admin):
    client.put("/v1/docs", headers=HERMES, json={"source": "hermes-log", "path": "log/items.json", "raw": "{}"})
    manifest = {"source": "hermes-log", "files": [{"file": "log/new.jsonl", "lines": 0, "sha256": file_sha()}]}
    resp = client.post("/v1/manifest", headers=HERMES, json=manifest).json()
    assert resp == {"reconciled": False, "mismatches": [
        {"path": "log/items.json", "have_sha256": hashlib.sha256(b"{}").hexdigest(), "want_sha256": None}]}
    assert last_success(admin) is None


def test_manifest_that_lists_nothing_never_reconciles(client, admin):
    resp = client.post("/v1/manifest", headers=HERMES, json={"source": "hermes-log"}).json()
    assert resp == {"reconciled": False, "mismatches": []}
    assert last_success(admin) is None
    assert admin.execute("select reconciled from raw.manifest").fetchone()[0] is False


@pytest.mark.parametrize(
    "manifest",
    [
        {"source": "hermes-log", "files": [{"file": "a\u0000b", "lines": 0, "sha256": "0" * 64}]},
        {"source": "hermes-log", "docs": [{"path": "../x.json", "sha256": "0" * 64}]},
    ],
    ids=["NUL in file", "path leaves the folder"],
)
def test_manifest_with_a_bad_path_is_refused(client, admin, manifest):
    assert client.post("/v1/manifest", headers=HERMES, json=manifest).status_code == 422
    assert all_raw_counts(admin) == 0


def test_gap_in_line_numbers_does_not_reconcile(client, admin):
    client.post("/v1/lines", headers=HERMES, json=lines(rows=(("a", 1), ("c", 3))))
    manifest = {"source": "hermes-log", "files": [{"file": "log/notes.jsonl", "lines": 2, "sha256": file_sha("a", "c")}]}
    assert client.post("/v1/manifest", headers=HERMES, json=manifest).json()["reconciled"] is False


# --- /v1/inbox ---------------------------------------------------------------


def entry(id="01JTESTENTRY0001", kind="health", **kw):
    e = {"id": id, "kind": kind, "created_at": "2026-12-01T08:00:00+05:45", "client": "test",
         "body": {"metric": "distance", "unit": "km", "day": "2026-12-01", "value": 1.5}}
    return {**e, **kw}


def test_inbox_acks_appended_duplicate_and_rejected(client, admin):
    body = {"entries": [entry(), entry(id="bad id!"), entry(id="01JTESTENTRY0002", kind="nope"), entry()]}
    acks = client.post("/v1/inbox", headers=PHONE, json=body).json()["acks"]
    assert [a["status"] for a in acks] == ["appended", "rejected", "rejected", "duplicate"]
    assert acks[1]["reason"] == "bad id" and acks[2]["reason"] == "unknown kind"
    assert "received_at" in acks[0]
    again = client.post("/v1/inbox", headers=PHONE, json={"entries": [entry()]}).json()["acks"]
    assert again == [{"id": "01JTESTENTRY0001", "status": "duplicate"}]
    assert count(admin, "raw.inbox") == 1
    assert admin.execute("select source, kind, client from raw.inbox").fetchone() == ("phone", "health", "test")
    assert last_success(admin, "phone") is not None


@pytest.mark.parametrize(
    "bad,reason",
    [
        (entry(created_at="2026-12-01T08:00:00"), "created_at needs an ISO time with an offset"),
        (entry(body="text"), "body is not an object"),
        (entry(body={"t": "x" * 70000}), "too large"),
        (entry(body={"t": "nul\u0000"}), "contains a NUL character or invalid UTF-8"),
        (entry(body={"t": json.loads("[" * 900 + "]" * 900)}), "nested too deep"),
    ],
)
def test_inbox_rejects_bad_entries_without_writing(client, admin, bad, reason):
    acks = client.post("/v1/inbox", headers=PHONE, json={"entries": [bad]}).json()["acks"]
    assert acks[0]["status"] == "rejected" and acks[0]["reason"] == reason
    assert count(admin, "raw.inbox") == 0
    assert last_success(admin, "phone") is None


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_inbox_rejects_a_number_jsonb_cannot_hold_and_keeps_the_rest(client, admin, number):
    good = json.dumps(entry())
    bad = json.dumps(entry(id="01JTESTENTRY0002", body={"v": 0})).replace('"v": 0', f'"v": {number}')
    resp = client.post("/v1/inbox", headers={**PHONE, "Content-Type": "application/json"},
                       content=f'{{"entries": [{bad}, {good}]}}'.encode())
    acks = resp.json()["acks"]
    assert acks[0] == {"id": "01JTESTENTRY0002", "status": "rejected", "reason": "number is not finite"}
    assert acks[1]["status"] == "appended"
    assert count(admin, "raw.inbox") == 1


# --- /metrics, /healthz, /readyz --------------------------------------------


def test_last_success_comes_from_the_database_and_survives_a_restart(database, client, admin):
    assert "kaizen_ingest_last_success_timestamp_seconds{" not in client.get("/metrics").text
    client.post("/v1/manifest", headers=HERMES, json={"source": "hermes-log", "files": [{"file": "log/new.jsonl", "lines": 0, "sha256": file_sha()}]})
    want = admin.execute("select extract(epoch from last_success) from raw.source_status").fetchone()[0]
    line = f'kaizen_ingest_last_success_timestamp_seconds{{source="hermes-log"}} {float(want)}'
    assert line in client.get("/metrics").text
    # A new process has empty counters but reads the same timestamp.
    with TestClient(create_app(settings_for(database))) as fresh:
        text = fresh.get("/metrics").text
    assert line in text
    assert "kaizen_ingest_database_up 1" in text
    assert 'kaizen_ingest_last_manifest_reconciled{source="hermes-log"} 1' in text


def test_probes(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200


def test_readyz_fails_without_the_database(database):
    settings = settings_for(database)
    broken = type(settings)(database_url="postgresql://nobody@127.0.0.1:1/none", token_hashes=settings.token_hashes)
    with TestClient(create_app(broken)) as c:
        assert c.get("/healthz").status_code == 200
        assert c.get("/readyz").status_code == 503
        assert "kaizen_ingest_database_up 0" in c.get("/metrics").text


# --- Grants: the gateway role cannot rewrite raw -----------------------------
# The app logs in as the gateway role, which does not own the tables.


@pytest.mark.parametrize(
    "sql",
    [
        "delete from raw.line",
        "update raw.line set raw = 'x'",
        "truncate raw.line",
        "delete from raw.inbox",
        "update raw.doc_version set raw = 'x'",
        "delete from raw.manifest",
        "delete from raw.source_status",
        "drop table raw.manifest",
        "alter table raw.line add column x int",
        "create table raw.extra (x int)",
    ],
)
def test_gateway_role_cannot_delete_rewrite_or_reshape_raw(database, client, sql):
    client.post("/v1/lines", headers=HERMES, json=lines())
    with psycopg.connect(database["app"]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql)


def test_gateway_role_cannot_grant_itself_delete(database, client, admin):
    client.post("/v1/lines", headers=HERMES, json=lines())
    with psycopg.connect(database["app"], autocommit=True) as conn:
        conn.execute("grant delete, update on raw.line to current_user")  # PostgreSQL only warns
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("delete from raw.line")
    assert count(admin, "raw.line") == 2


def test_gateway_role_can_move_last_success(database, client):
    client.post("/v1/manifest", headers=HERMES, json={"source": "hermes-log", "files": [{"file": "log/new.jsonl", "lines": 0, "sha256": file_sha()}]})
    with psycopg.connect(database["app"]) as conn:
        conn.execute("update raw.source_status set last_success = now()")


def test_wire_body_is_stored_as_sent_in_manifest(client, admin):
    manifest = {"source": "hermes-log", "files": [{"file": "log/a.jsonl", "lines": 0, "sha256": file_sha()}], "docs": []}
    client.post("/v1/manifest", headers=HERMES, json=manifest)
    assert admin.execute("select body from raw.manifest").fetchone()[0] == json.loads(json.dumps(manifest))
