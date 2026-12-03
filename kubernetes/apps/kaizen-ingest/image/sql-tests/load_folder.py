# /// script
# requires-python = ">=3.11"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Load a local copy of the Hermes daily-planning folder into raw.* the way the gateway stores it.

Usage: uv run load_folder.py POSTGRES_URL DAILY_PLANNING_DIR

Lines: every complete line of log/*.jsonl becomes raw.line (source hermes-log, file relative to the folder,
line_no from 1, raw without its newline, sha256 of the raw utf-8 bytes). Same key and same hash is a duplicate,
same key and another hash is a conflict; neither writes.
Docs: log/items.json, log/github/*.json and reports/work/*/notes.json become raw.doc_version rows, a new version
only when the newest stored version of that path has another hash.
Then it checks what the gateway's manifest check checks: per file, the stored row count and the sha256 of
(raw + newline, in line_no order) equal the file's own. Prints counts and verdicts only, never row contents.
"""
import hashlib
import sys
from pathlib import Path

import psycopg

SOURCE = "hermes-log"


def complete_lines(data: bytes) -> list[bytes]:
    parts = data.split(b"\n")
    return parts[:-1]


def load_lines(cur, root: Path, rel: str) -> dict:
    data = (root / rel).read_bytes()
    lines = complete_lines(data)
    counts = {"inserted": 0, "duplicate": 0, "conflict": 0}
    for n, line in enumerate(lines, 1):
        digest = hashlib.sha256(line).digest()
        cur.execute(
            "insert into raw.line (source, file, line_no, raw, sha256) values (%s, %s, %s, %s, %s)"
            " on conflict (source, file, line_no) do nothing returning 1",
            (SOURCE, rel, n, line.decode("utf-8"), digest),
        )
        if cur.fetchone():
            counts["inserted"] += 1
            continue
        stored = cur.execute(
            "select sha256 from raw.line where source = %s and file = %s and line_no = %s", (SOURCE, rel, n)
        ).fetchone()[0]
        counts["duplicate" if bytes(stored) == digest else "conflict"] += 1
    sent = b"".join(line + b"\n" for line in lines)
    return {"file": rel, "lines": len(lines), "sha256": hashlib.sha256(sent).hexdigest(), **counts}


def load_doc(cur, root: Path, rel: str) -> str:
    text = (root / rel).read_text(encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    newest = cur.execute(
        "select sha256 from raw.doc_version where source = %s and path = %s order by id desc limit 1", (SOURCE, rel)
    ).fetchone()
    if newest and bytes(newest[0]) == digest:
        return "unchanged"
    cur.execute(
        "insert into raw.doc_version (source, path, raw, sha256) values (%s, %s, %s, %s)", (SOURCE, rel, text, digest)
    )
    return "stored"


def reconcile(cur, want: dict) -> bool:
    have_lines, have_sha = cur.execute(
        "select count(*), encode(sha256(coalesce(string_agg(convert_to(raw || E'\\n', 'UTF8'), ''::bytea"
        " order by line_no), ''::bytea)), 'hex') from raw.line where source = %s and file = %s",
        (SOURCE, want["file"]),
    ).fetchone()
    ok = have_lines == want["lines"] and have_sha == want["sha256"]
    print(f"  {want['file']}: lines {have_lines}/{want['lines']} sha256 {'match' if have_sha == want['sha256'] else 'DIFFERENT'}")
    return ok


def main() -> int:
    url, root = sys.argv[1], Path(sys.argv[2])
    line_files = sorted(str(p.relative_to(root)) for p in (root / "log").glob("*.jsonl"))
    doc_files = ["log/items.json"] if (root / "log/items.json").exists() else []
    doc_files += sorted(str(p.relative_to(root)) for p in (root / "log/github").glob("*.json"))
    doc_files += sorted(str(p.relative_to(root)) for p in (root / "reports/work").glob("*/notes.json"))
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        manifest = []
        for rel in line_files:
            m = load_lines(cur, root, rel)
            manifest.append(m)
            print(f"lines {rel}: {m['lines']} sent, inserted {m['inserted']}, duplicate {m['duplicate']}, conflict {m['conflict']}")
        results = [load_doc(cur, root, rel) for rel in doc_files]
        print(f"docs: {len(doc_files)} sent, stored {results.count('stored')}, unchanged {results.count('unchanged')}")
        print("reconcile:")
        ok = all([reconcile(cur, m) for m in manifest])
    print("reconciled" if ok else "NOT reconciled")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
