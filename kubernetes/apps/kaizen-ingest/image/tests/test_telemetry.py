"""The second mirror source, hermes-telemetry, and the fact views over its three files. All rows are synthetic."""

import hashlib
import json

from conftest import HERMES, PHONE, TELEMETRY

SRC = "hermes-telemetry"


def send(client, file, docs, headers=TELEMETRY, source=SRC, first=1):
    raws = [d if isinstance(d, str) else json.dumps(d) for d in docs]
    body = {"source": source, "file": file, "rows": [{"line_no": n, "raw": r} for n, r in enumerate(raws, first)]}
    return client.post("/v1/lines", headers=headers, json=body), raws


def sha(raws):
    return hashlib.sha256("".join(r + "\n" for r in raws).encode()).hexdigest()


def test_the_telemetry_token_writes_and_reconciles_under_its_own_name(client, admin):
    resp, raws = send(client, "log/run-failures.jsonl", [{"id": "r1"}, {"id": "r2"}])
    assert resp.json() == {"inserted": 2, "duplicate": 0, "conflict": 0}
    manifest = {"source": SRC, "files": [{"file": "log/run-failures.jsonl", "lines": 2, "sha256": sha(raws)}]}
    assert client.post("/v1/manifest", headers=TELEMETRY, json=manifest).json()["reconciled"] is True
    assert admin.execute("select source, file, count(*) from raw.line group by 1, 2").fetchall() == [
        (SRC, "log/run-failures.jsonl", 2)]
    assert admin.execute("select source from raw.source_status").fetchall() == [(SRC,)]
    text = client.get("/metrics").text
    assert f'kaizen_ingest_last_manifest_reconciled{{source="{SRC}"}} 1' in text
    assert 'kaizen_ingest_last_manifest_reconciled{source="hermes-log"}' not in text


def test_files_with_no_lines_yet_reconcile_as_the_mirror_reports_them(client, admin):
    # What the mirror sends for an empty file: 0 lines and the hash of nothing. On a quiet first day the
    # failures file is empty, and before the first 15 minutes close all three are.
    empty = hashlib.sha256(b"").hexdigest()
    names = ["log/run-failures.jsonl", "log/run-totals.jsonl", "log/provider-totals.jsonl"]
    manifest = {"source": SRC, "files": [{"file": n, "lines": 0, "sha256": empty} for n in names], "docs": []}
    assert client.post("/v1/manifest", headers=TELEMETRY, json=manifest).json() == {"reconciled": True, "mismatches": []}
    _, raws = send(client, names[1], [{"v": 1, "start": "2026-12-11T10:00:00Z", "runs": 0, "jobs": {}}])
    manifest["files"][1] = {"file": names[1], "lines": 1, "sha256": sha(raws)}
    assert client.post("/v1/manifest", headers=TELEMETRY, json=manifest).json() == {"reconciled": True, "mismatches": []}
    assert admin.execute("select file, count(*) from raw.line group by 1").fetchall() == [(names[1], 1)]
    assert admin.execute("select count(*) from fact.run_failure").fetchone()[0] == 0


def test_neither_mirror_token_can_write_as_the_other_and_the_phone_token_as_neither(client, admin):
    for headers, source in ((TELEMETRY, "hermes-log"), (HERMES, SRC), (PHONE, SRC)):
        resp, _ = send(client, "log/run-failures.jsonl", [{"id": "r1"}], headers=headers, source=source)
        assert resp.status_code == 403
        assert client.post("/v1/manifest", headers=headers, json={"source": source, "files": []}).status_code == 403
    assert admin.execute("select count(*) from raw.line").fetchone()[0] == 0
    assert admin.execute("select count(*) from raw.source_status").fetchone()[0] == 0


def test_one_source_reconciling_says_nothing_about_the_other(client, admin):
    send(client, "log/notes.jsonl", [{"a": 1}], headers=HERMES, source="hermes-log")
    _, raws = send(client, "log/run-totals.jsonl", [{"start": "2026-12-11T16:00:00Z"}])
    # A telemetry manifest need not list, and cannot vouch for, a file that hermes-log holds.
    manifest = {"source": SRC, "files": [{"file": "log/run-totals.jsonl", "lines": 1, "sha256": sha(raws)}]}
    assert client.post("/v1/manifest", headers=TELEMETRY, json=manifest).json() == {"reconciled": True, "mismatches": []}
    assert admin.execute("select source from raw.source_status").fetchall() == [(SRC,)]
    # And the same file name under the other source is another file.
    resp = client.post("/v1/manifest", headers=HERMES, json={**manifest, "source": "hermes-log"}).json()
    assert resp["reconciled"] is False
    assert {m["file"] for m in resp["mismatches"]} == {"log/run-totals.jsonl", "log/notes.jsonl"}


FAILURE = {"v": 1, "id": "run-1", "job": "job-a", "name": "a job", "profile": "default", "status": "failed",
           "source": "schedule", "ended_at": "2026-12-11T10:27:13Z", "duration_ms": 22266, "delivery": "suppressed",
           "class": "network", "owner": "House internet", "hermes_type": "script", "line": "lookup failed"}


def job(n, **more):
    return {"name": "a job", "n": n, "completed": n, "failed": 0, "unknown": 0, "cancelled": 0, "missed": 0,
            "delivered": 0, "queued": 0, "dur_n": n, "dur_ms": n * 1000, "dur_max_ms": 1000, **more}


def test_failures_become_rows_once_each_and_bad_lines_are_skipped(client, admin):
    send(client, "log/run-failures.jsonl", [
        {**FAILURE, "duration_ms": "long"}, {**FAILURE, "id": "run-2", "ended_at": "not a time"},
        '{"id": "run-3", "ended_at"', "", [1, 2], FAILURE])
    rows = admin.execute("select id, job, job_name, status, trigger, ended_at at time zone 'utc', duration_ms, class,"
                         " owner, hermes_type, line from fact.run_failure").fetchall()
    assert len(rows) == 1                                  # the later of the two run-1 lines
    assert [str(x) for x in rows[0]] == ["run-1", "job-a", "a job", "failed", "schedule", "2026-12-11 10:27:13",
                                         "22266", "network", "House internet", "script", "lookup failed"]


def test_a_run_hermes_recovered_later_is_no_longer_a_failure(client, admin):
    unknown = {**FAILURE, "id": "run-9", "status": "unknown", "class": "unknown", "owner": "Unclear"}
    send(client, "log/run-failures.jsonl", [
        unknown, FAILURE,
        {**unknown, "status": "completed", "ended_at": "2026-12-11T11:00:00Z", "class": None, "owner": None, "line": ""}])
    assert admin.execute("select id, status from fact.run_outcome order by id").fetchall() == [
        ("run-1", "failed"), ("run-9", "completed")]
    assert admin.execute("select id from fact.run_failure").fetchall() == [("run-1",)]


def test_period_totals_become_one_row_per_job_and_a_rewritten_period_counts_once(client, admin):
    send(client, "log/run-totals.jsonl", [
        {"v": 1, "start": "2026-12-11T16:00:00Z", "minutes": 15, "complete": True, "runs": 16,
         "jobs": {"job-a": job(15, queued=2), "job-b": job(1, completed=0, failed=1, delivered=1)}},
        {"v": 1, "start": "2026-12-11T16:15:00Z", "minutes": 15, "complete": False, "runs": 3, "jobs": {"job-a": job(3)}},
        '{"v":1,"start":"2026-12-11T16:30:00Z","jo',                                  # torn by a crash
        {"v": 1, "start": "2026-12-11T16:15:00Z", "minutes": 15, "complete": True, "runs": 9, "jobs": {"job-a": job(9)}},
        {"v": 1, "start": "2026-12-11T16:30:00Z", "minutes": 15, "complete": True, "runs": 0, "jobs": {}},
        {"v": 1, "start": "2026-12-11T16:45:00Z", "minutes": 15, "complete": True, "runs": "many", "jobs": [1]},
    ])
    periods = admin.execute("select to_char(period_start at time zone 'utc', 'HH24:MI'),"
                            " to_char(period_end at time zone 'utc', 'HH24:MI'), complete, runs"
                            " from fact.run_period order by 1").fetchall()
    assert periods == [("16:00", "16:15", True, 16), ("16:15", "16:30", True, 9), ("16:30", "16:45", True, 0),
                       ("16:45", "17:00", True, None)]
    totals = admin.execute("select to_char(period_start at time zone 'utc', 'HH24:MI'), job, runs, completed, failed,"
                           " delivered, duration_ms, longest_ms from fact.run_total order by 1, 2").fetchall()
    assert totals == [("16:00", "job-a", 15, 15, 0, 0, 15000, 1000), ("16:00", "job-b", 1, 0, 1, 1, 1000, 1000),
                      ("16:15", "job-a", 9, 9, 0, 0, 9000, 1000)]
    assert admin.execute("select sum(runs) from fact.run_total").fetchone()[0] == 25
    assert admin.execute("select sum(delivery_queued) from fact.run_total").fetchone()[0] == 2


def test_provider_totals_become_one_row_per_provider_model_and_outcome(client, admin):
    ok = {"provider": "p1", "host": "api.p1.example", "model": "m-1", "kind": "main", "job": None, "profile": "default",
          "ok": True, "status": None, "error_type": None, "reason": None, "n": 2, "dur_ms": 2000, "dur_max_ms": 1000,
          "in": 200, "out": 20, "cache_read": 10, "cache_write": 0, "reasoning": 0}
    bad = {**ok, "ok": False, "status": 429, "error_type": "RateLimitError", "reason": "rate_limit", "n": 1,
           "job": "job-a", "in": 0, "out": 0, "cache_read": 0}
    send(client, "log/provider-totals.jsonl", [
        {"v": 1, "start": "2026-12-11T16:15:00Z", "minutes": 15, "recorded": True, "requests": 3, "rows": [ok, bad, "x"]},
        {"v": 1, "start": "2026-12-11T16:30:00Z", "minutes": 15, "recorded": False, "requests": 0, "rows": []},
    ])
    assert admin.execute("select recorded, requests from fact.provider_period order by period_start").fetchall() == [
        (True, 3), (False, 0)]
    rows = admin.execute("select provider, model, kind, job, ok, status, error_type, reason, requests, duration_ms,"
                         " input_tokens, output_tokens, cache_read_tokens from fact.provider_total order by ok desc").fetchall()
    assert rows == [("p1", "m-1", "main", None, True, None, None, None, 2, 2000, 200, 20, 10),
                    ("p1", "m-1", "main", "job-a", False, 429, "RateLimitError", "rate_limit", 1, 2000, 0, 0, 0)]
