"""kaizen-ingest: an authenticated, append-only writer into the kaizen database.

Each source has one bearer token. The server holds only sha256(token). Every
write endpoint belongs to one source; see README.md for the wire contract.
"""

import hashlib
import hmac
import json
import math
import os
import re
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

MAX_BODY = 2 * 1024 * 1024
MAX_ROWS = 500
MAX_ENTRY = 64 * 1024
INBOX_KINDS = {"note", "bet", "probe", "health", "place"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
TOKEN_ENV_PREFIX = "TOKEN_SHA256_"


# --- Wire models -------------------------------------------------------------


def _check_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("contains a NUL character")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as e:
        raise ValueError("is not valid UTF-8") from e
    return value


def _check_relative_path(value: str) -> str:
    _check_text(value)
    parts = value.split("/")
    if not value or len(value) > 512 or value.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise ValueError("must be a relative path without empty, '.' or '..' parts")
    return value


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Line(Strict):
    line_no: int = Field(ge=1, le=2**31 - 1)
    raw: str

    @field_validator("raw")
    @classmethod
    def one_line(cls, v: str) -> str:
        if "\n" in v:
            raise ValueError("must not contain a newline")
        return _check_text(v)


class LinesBody(Strict):
    source: str
    file: str
    rows: list[Line] = Field(min_length=1, max_length=MAX_ROWS)

    @field_validator("file")
    @classmethod
    def relative_file(cls, v: str) -> str:
        return _check_relative_path(v)

    @model_validator(mode="after")
    def unique_line_numbers(self):
        if len({r.line_no for r in self.rows}) != len(self.rows):
            raise ValueError("line_no repeats inside the batch")
        return self


class DocBody(Strict):
    source: str
    path: str
    raw: str

    @field_validator("path")
    @classmethod
    def relative_path(cls, v: str) -> str:
        return _check_relative_path(v)

    @field_validator("raw")
    @classmethod
    def text(cls, v: str) -> str:
        return _check_text(v)


SHA256_HEX = r"^[0-9a-f]{64}$"


class ManifestFile(Strict):
    file: str
    lines: int = Field(ge=0)
    sha256: str = Field(pattern=SHA256_HEX)

    @field_validator("file")
    @classmethod
    def relative_file(cls, v: str) -> str:
        return _check_relative_path(v)


class ManifestDoc(Strict):
    path: str
    sha256: str = Field(pattern=SHA256_HEX)

    @field_validator("path")
    @classmethod
    def relative_path(cls, v: str) -> str:
        return _check_relative_path(v)


class ManifestBody(Strict):
    source: str
    files: list[ManifestFile] = []
    docs: list[ManifestDoc] = []


class InboxBody(BaseModel):
    # Entries are checked one by one so that one bad entry does not refuse the rest.
    entries: list = Field(max_length=5000)
    client: str | None = None


# --- Auth --------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    database_url: str
    token_hashes: dict[str, bytes]  # source -> sha256(token)

    @classmethod
    def from_env(cls) -> "Settings":
        hashes = {
            name.removeprefix(TOKEN_ENV_PREFIX).lower().replace("_", "-"): bytes.fromhex(value.strip())
            for name, value in os.environ.items()
            if name.startswith(TOKEN_ENV_PREFIX) and value.strip()
        }
        return cls(database_url=os.environ["DATABASE_URL"], token_hashes=hashes)


class Metrics:
    def __init__(self) -> None:
        self.requests: Counter[tuple[str, int]] = Counter()
        self.rows: Counter[tuple[str, str]] = Counter()
        self.auth_failures: Counter[str] = Counter()


def source_of(request: Request) -> str:
    """Return the source whose token is in the request, or refuse with 401."""
    settings: Settings = request.app.state.settings
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        request.app.state.metrics.auth_failures["missing"] += 1
        raise HTTPException(401, "bearer token required")
    digest = hashlib.sha256(token.encode()).digest()
    found = None
    for source, want in settings.token_hashes.items():
        if hmac.compare_digest(digest, want):
            found = source
    if found is None:
        request.app.state.metrics.auth_failures["unknown"] += 1
        raise HTTPException(401, "unknown token")
    return found


# Sources that send files through /v1/lines, /v1/docs and /v1/manifest. Each has its own token and is
# stored, reconciled and timed under its own name, so one can never write or mark a success for another.
MIRROR_SOURCES = ("hermes-log", "hermes-telemetry")


def require(*sources: str):
    """Dependency: the token must belong to one of `sources`, else 403. Returns the token's own source."""

    def check(request: Request, token_source: str = Depends(source_of)) -> str:
        if token_source not in sources:
            request.app.state.metrics.auth_failures["wrong_source"] += 1
            raise HTTPException(403, "this token does not belong to this endpoint's source")
        return token_source

    return check


async def read_body(request: Request, source: str, model: type[BaseModel]):
    """Read at most MAX_BODY bytes, parse, and refuse a body that names another source."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY:
        raise HTTPException(413, "body larger than 2 MB")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise HTTPException(413, "body larger than 2 MB")
        chunks.append(chunk)
    raw = b"".join(chunks)
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError) as e:
        raise HTTPException(400, "body is not JSON") from e
    if isinstance(parsed, dict) and "source" in parsed and parsed["source"] != source:
        request.app.state.metrics.auth_failures["wrong_source"] += 1
        raise HTTPException(403, "body names another source")
    try:
        return model.model_validate(parsed)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_input=False, include_context=False)) from e


# --- SQL ---------------------------------------------------------------------

INSERT_LINES = """
insert into raw.line (source, file, line_no, raw, sha256)
select %(source)s, %(file)s, n, r, sha256(convert_to(r, 'UTF8'))
from unnest(%(nums)s::int[], %(raws)s::text[]) as t(n, r)
on conflict do nothing
returning line_no
"""

# Runs after the insert in the same transaction, so it sees every row that is
# now stored, including rows a concurrent request committed first.
COUNT_CONFLICTS = """
select count(*)
from unnest(%(nums)s::int[], %(raws)s::text[]) as t(n, r)
join raw.line l on l.source = %(source)s and l.file = %(file)s and l.line_no = t.n
where t.n <> all(%(inserted)s::int[]) and l.sha256 <> sha256(convert_to(t.r, 'UTF8'))
"""

NEWEST_DOC = """
select sha256 from raw.doc_version where source = %s and path = %s order by id desc limit 1
"""

FILE_STATE = """
select count(*), coalesce(max(line_no), 0),
       sha256(convert_to(coalesce(string_agg(raw || E'\\n', '' order by line_no), ''), 'UTF8'))
from raw.line where source = %s and file = %s
"""

# Stored files and docs that a manifest must list. A file or doc the server
# holds but the manifest leaves out is a mismatch.
STORED_FILES = """
select file, count(*) from raw.line where source = %s and file <> all(%s::text[]) group by file order by file
"""

STORED_DOCS = """
select distinct on (path) path, sha256 from raw.doc_version
where source = %s and path <> all(%s::text[]) order by path, id desc
"""

# Lines that PostgreSQL cannot read as jsonb (blank, torn, NaN). They stay
# stored, because raw is a byte copy, and the fact layer skips them.
UNPARSED_LINES = """
select source, count(*) from raw.line where not pg_input_is_valid(raw, 'jsonb') group by source
"""

MARK_SUCCESS = """
insert into raw.source_status (source, last_success) values (%s, now())
on conflict (source) do update set last_success = excluded.last_success
"""

INSERT_INBOX = """
insert into raw.inbox (id, source, kind, created_at, client, body)
select e.id, %(source)s, e.kind, e.created_at, e.client, e.body
from jsonb_to_recordset(%(entries)s) as e(id text, kind text, created_at timestamptz, client text, body jsonb)
on conflict (id) do nothing
returning id, received_at
"""


# --- App ---------------------------------------------------------------------


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    pool = AsyncConnectionPool(
        settings.database_url, min_size=1, max_size=4, open=False, kwargs={"connect_timeout": 5}
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await pool.open(wait=False)
        yield
        await pool.close()

    app = FastAPI(title="kaizen-ingest", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.metrics = Metrics()
    metrics: Metrics = app.state.metrics

    @app.middleware("http")
    async def count_requests(request: Request, call_next):
        response = await call_next(request)
        route = request.scope.get("route")
        metrics.requests[(getattr(route, "path", "other"), response.status_code)] += 1
        return response

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/readyz")
    async def readyz():
        try:
            async with pool.connection(timeout=3) as conn:
                await conn.execute("select 1")
        except Exception:
            return JSONResponse({"ok": False}, status_code=503)
        return {"ok": True}

    @app.post("/v1/lines")
    async def post_lines(request: Request, source: str = Depends(require(*MIRROR_SOURCES))):
        body = await read_body(request, source, LinesBody)
        params = {
            "source": source,
            "file": body.file,
            "nums": [r.line_no for r in body.rows],
            "raws": [r.raw for r in body.rows],
        }
        async with pool.connection() as conn, conn.transaction():
            inserted = [r[0] for r in await (await conn.execute(INSERT_LINES, params)).fetchall()]
            conflict = 0
            if len(inserted) < len(body.rows):
                params["inserted"] = inserted
                conflict = (await (await conn.execute(COUNT_CONFLICTS, params)).fetchone())[0]
        duplicate = len(body.rows) - len(inserted) - conflict
        for result, n in (("inserted", len(inserted)), ("duplicate", duplicate), ("conflict", conflict)):
            metrics.rows[(source, result)] += n
        return {"inserted": len(inserted), "duplicate": duplicate, "conflict": conflict}

    @app.put("/v1/docs")
    async def put_doc(request: Request, source: str = Depends(require(*MIRROR_SOURCES))):
        body = await read_body(request, source, DocBody)
        digest = hashlib.sha256(body.raw.encode("utf-8")).digest()
        async with pool.connection() as conn, conn.transaction():
            # One writer per path at a time, so two equal uploads store one version.
            await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{source}/{body.path}",))
            newest = await (await conn.execute(NEWEST_DOC, (source, body.path))).fetchone()
            result = "unchanged" if newest and bytes(newest[0]) == digest else "stored"
            if result == "stored":
                await conn.execute(
                    "insert into raw.doc_version (source, path, raw, sha256) values (%s, %s, %s, %s)",
                    (source, body.path, body.raw, digest),
                )
        metrics.rows[(source, result)] += 1
        return {"result": result, "sha256": digest.hex()}

    @app.post("/v1/manifest")
    async def post_manifest(request: Request, source: str = Depends(require(*MIRROR_SOURCES))):
        body = await read_body(request, source, ManifestBody)
        mismatches = []
        async with pool.connection() as conn, conn.transaction():
            for f in body.files:
                count, top, digest = await (await conn.execute(FILE_STATE, (source, f.file))).fetchone()
                have = bytes(digest).hex()
                if count != f.lines or top != count or have != f.sha256:
                    mismatches.append(
                        {"file": f.file, "have_lines": count, "want_lines": f.lines,
                         "have_sha256": have, "want_sha256": f.sha256}
                    )
            for d in body.docs:
                newest = await (await conn.execute(NEWEST_DOC, (source, d.path))).fetchone()
                have = bytes(newest[0]).hex() if newest else None
                if have != d.sha256:
                    mismatches.append({"path": d.path, "have_sha256": have, "want_sha256": d.sha256})
            listed_files = [f.file for f in body.files]
            for file, count in await (await conn.execute(STORED_FILES, (source, listed_files))).fetchall():
                mismatches.append({"file": file, "have_lines": count, "want_lines": None})
            listed_docs = [d.path for d in body.docs]
            for path, digest in await (await conn.execute(STORED_DOCS, (source, listed_docs))).fetchall():
                mismatches.append({"path": path, "have_sha256": bytes(digest).hex(), "want_sha256": None})
            # A manifest that lists nothing proves nothing, so it never reconciles.
            reconciled = bool(body.files or body.docs) and not mismatches
            await conn.execute(
                "insert into raw.manifest (source, body, reconciled) values (%s, %s, %s)",
                (source, Jsonb(body.model_dump()), reconciled),
            )
            if reconciled:
                await conn.execute(MARK_SUCCESS, (source,))
        return {"reconciled": reconciled, "mismatches": mismatches}

    @app.post("/v1/inbox")
    async def post_inbox(request: Request, source: str = Depends(require("phone"))):
        body = await read_body(request, source, InboxBody)
        acks: list[dict] = [{} for _ in body.entries]
        valid: list[tuple[int, dict]] = []
        for i, entry in enumerate(body.entries):
            reason = inbox_reject_reason(entry)
            if reason:
                acks[i] = {"id": entry.get("id") if isinstance(entry, dict) else None, "status": "rejected", "reason": reason}
            else:
                valid.append((i, entry))
        rows = [
            {"id": e["id"], "kind": e["kind"], "created_at": datetime.fromisoformat(e["created_at"]).isoformat(),
             "client": e.get("client", body.client), "body": e["body"]}
            for _, e in valid
        ]
        async with pool.connection() as conn, conn.transaction():
            appended = {}
            if rows:
                result = await conn.execute(INSERT_INBOX, {"source": source, "entries": Jsonb(rows)})
                appended = {r[0]: r[1] for r in await result.fetchall()}
            seen = set()
            for i, e in valid:
                first = e["id"] not in seen
                seen.add(e["id"])
                status = "appended" if first and e["id"] in appended else "duplicate"
                acks[i] = {"id": e["id"], "status": status}
                if status == "appended":
                    acks[i]["received_at"] = appended[e["id"]].isoformat()
            # A reachable phone is a success, even when every entry was a duplicate.
            if valid or not body.entries:
                await conn.execute(MARK_SUCCESS, (source,))
        for a in acks:
            metrics.rows[(source, a["status"])] += 1
        return {"acks": acks}

    @app.get("/metrics")
    async def metrics_endpoint():
        lines = []
        up = 1
        status, verdicts, unparsed = [], [], {}
        try:
            async with pool.connection(timeout=3) as conn:
                status = await (await conn.execute(
                    "select source, extract(epoch from last_success) from raw.source_status order by source"
                )).fetchall()
                verdicts = await (await conn.execute(
                    "select distinct on (source) source, reconciled from raw.manifest order by source, id desc"
                )).fetchall()
                unparsed = dict(await (await conn.execute(UNPARSED_LINES)).fetchall())
        except Exception:
            up = 0
        lines += [
            "# HELP kaizen_ingest_database_up 1 when the last scrape could read the database.",
            "# TYPE kaizen_ingest_database_up gauge",
            f"kaizen_ingest_database_up {up}",
            "# HELP kaizen_ingest_last_success_timestamp_seconds Last reconciled mirror cycle (hermes-log, hermes-telemetry) or accepted inbox call (phone), read from the database.",
            "# TYPE kaizen_ingest_last_success_timestamp_seconds gauge",
        ]
        lines += [f'kaizen_ingest_last_success_timestamp_seconds{{source="{s}"}} {float(t)}' for s, t in status]
        lines += [
            "# HELP kaizen_ingest_last_manifest_reconciled 1 when the newest manifest matched the stored rows.",
            "# TYPE kaizen_ingest_last_manifest_reconciled gauge",
        ]
        lines += [f'kaizen_ingest_last_manifest_reconciled{{source="{s}"}} {int(r)}' for s, r in verdicts]
        lines += [
            "# HELP kaizen_ingest_unparsed_lines Stored lines that are not valid jsonb, read from the database.",
            "# TYPE kaizen_ingest_unparsed_lines gauge",
        ]
        if up:
            lines += [f'kaizen_ingest_unparsed_lines{{source="{s}"}} {unparsed.get(s, 0)}'
                      for s in sorted(set(settings.token_hashes) | set(unparsed))]
        lines += ["# HELP kaizen_ingest_requests_total HTTP requests by route and status code.",
                  "# TYPE kaizen_ingest_requests_total counter"]
        lines += [f'kaizen_ingest_requests_total{{route="{p}",code="{c}"}} {n}' for (p, c), n in sorted(metrics.requests.items())]
        lines += ["# HELP kaizen_ingest_rows_total Rows and entries by source and result.",
                  "# TYPE kaizen_ingest_rows_total counter"]
        lines += [f'kaizen_ingest_rows_total{{source="{s}",result="{r}"}} {n}' for (s, r), n in sorted(metrics.rows.items())]
        lines += ["# HELP kaizen_ingest_conflicts_total Lines refused because a stored line with the same key has another hash.",
                  "# TYPE kaizen_ingest_conflicts_total counter"]
        lines += [f'kaizen_ingest_conflicts_total{{source="{s}"}} {metrics.rows[(s, "conflict")]}'
                  for s in sorted(settings.token_hashes)]
        lines += ["# HELP kaizen_ingest_auth_failures_total Refused requests by reason.",
                  "# TYPE kaizen_ingest_auth_failures_total counter"]
        lines += [f'kaizen_ingest_auth_failures_total{{reason="{r}"}} {metrics.auth_failures[r]}'
                  for r in ("missing", "unknown", "wrong_source")]
        return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")

    return app


def _jsonb_problem(value) -> str | None:
    """Why value cannot be stored in jsonb, or None.

    json.loads accepts NaN, Infinity and numbers too large for a float (1e400
    becomes inf); jsonb refuses them, as it refuses NUL and lone surrogates.
    """
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return "contains a NUL character or invalid UTF-8"
        return "contains a NUL character or invalid UTF-8" if "\x00" in value else None
    if isinstance(value, float):
        return None if math.isfinite(value) else "number is not finite"
    if isinstance(value, dict):
        items = [x for kv in value.items() for x in kv]
    elif isinstance(value, list):
        items = value
    else:
        return None
    return next((p for p in map(_jsonb_problem, items) if p), None)


def inbox_reject_reason(entry) -> str | None:
    if not isinstance(entry, dict):
        return "entry is not an object"
    try:
        problem = _jsonb_problem(entry)
    except RecursionError:
        return "nested too deep"
    if problem:
        return problem
    if len(json.dumps(entry, ensure_ascii=False).encode()) > MAX_ENTRY:
        return "too large"
    if not isinstance(entry.get("id"), str) or not ID_RE.match(entry["id"]):
        return "bad id"
    if entry.get("kind") not in INBOX_KINDS:
        return "unknown kind"
    created = entry.get("created_at")
    try:
        if not isinstance(created, str) or datetime.fromisoformat(created).tzinfo is None:
            return "created_at needs an ISO time with an offset"
    except ValueError:
        return "created_at needs an ISO time with an offset"
    if not isinstance(entry.get("body"), dict):
        return "body is not an object"
    client = entry.get("client")
    if client is not None and not isinstance(client, str):
        return "client is not a string"
    return None
