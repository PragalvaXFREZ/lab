# /// script
# requires-python = ">=3.11"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Compare mart.counts with numbers Hermes produced itself. Exit 1 on any difference, and exit 1 when nothing was
compared, when counts.tsv lacks a column of TSV_MAP, or when an --expect line has no column=value pair.

Usage:
  uv run oracle.py POSTGRES_URL [--counts-tsv PATH] [--expect PATH]

--counts-tsv  The counts.tsv that a weekly.py baseline run writes (one row per ISO week, columns named as weekly.py
              names them). Each week is compared as of now.
--expect      A TSV of extra checks, one per line:
                label <TAB> day_from <TAB> day_to <TAB> as_of or - <TAB> week|range <TAB> column=value ...
              Columns are mart.counts output columns. Lines that start with # are skipped.

Expected numbers come from these files, never from this script: the real ones are personal and stay out of the repo.
Study columns read mart.study_item; load the study set there before you run a check that names them.
"""
import argparse
import csv
import sys
from datetime import date, timedelta

import psycopg

# counts.tsv column -> mart.counts column. The names differ on purpose: weekly.py calls done-or-partly unplanned
# rows "unplanned done", so mart.unplanned_done is counts.tsv unplanned_done_or_partly, and counts.tsv
# unplanned_done (status done only) is mart.unplanned_done_only.
TSV_MAP = {
    "planned": "planned",
    "planned_done": "done",
    "planned_partly": "partly",
    "planned_not_done": "not_done",
    "planned_planned": "no_word",
    "unplanned_done_or_partly": "unplanned_done",
    "unplanned_done": "unplanned_done_only",
    "unplanned_any": "unplanned_any",
    "rows": "rows",
    "off_days": "off_days",
    "checkins": "checkins",
    "typed_msgs": "typed_messages",
}
SHOW = ["planned", "done", "partly", "not_done", "no_word", "unplanned_done", "unplanned_done_only", "unplanned_any",
        "rows", "say_do", "drift", "study_days", "study_done_days", "adherence_days", "eligible_days"]


def counts(cur, day_from, day_to, as_of, by_week):
    cur.execute("select * from mart.counts(%s::date, %s::date, %s::timestamptz, %s)", (day_from, day_to, as_of, by_week))
    names = [d.name for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def compare(label, got, want, out):
    bad = 0
    for col, value in want.items():
        have = got.get(col) if got else None
        same = have is not None and float(have) == float(value)
        bad += not same
        out.append((label, col, value, have, "ok" if same else "DIFF"))
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--counts-tsv")
    ap.add_argument("--expect")
    a = ap.parse_args()
    out, bad, broken = [], 0, []
    with psycopg.connect(a.url) as conn, conn.cursor() as cur:
        study = cur.execute("select count(*) from mart.study_item").fetchone()[0]
        print(f"mart.study_item rows: {study}")
        if a.counts_tsv:
            with open(a.counts_tsv) as f:
                reader = csv.DictReader(f, delimiter="\t")
                weeks = list(reader)
            missing = [t for t in ["monday", *TSV_MAP] if t not in (reader.fieldnames or [])]
            if missing:
                broken.append(f"{a.counts_tsv}: missing columns {', '.join(missing)}")
                weeks = []
            print("\nweekly counts, as of now")
            print("iso_week\t" + "\t".join(SHOW))
            for w in weeks:
                sunday = date.fromisoformat(w["monday"]) + timedelta(days=6)
                rows = counts(cur, w["monday"], sunday, None, True)
                week = rows[0] if len(rows) == 1 else None
                if week:
                    print(f"{week['iso_week']}\t" + "\t".join(str(week[c]) for c in SHOW))
                want = {m: w[t] for t, m in TSV_MAP.items()}
                bad += compare(f"week {w['iso_week']} (counts.tsv)", week, want, out)
        if a.expect:
            with open(a.expect) as f:
                for line in f:
                    if not line.strip() or line.startswith("#"):
                        continue
                    label, day_from, day_to, as_of, grain, *pairs = line.rstrip("\n").split("\t")
                    rows = counts(cur, day_from, day_to, None if as_of == "-" else as_of, grain == "week")
                    got = rows[0] if len(rows) == 1 else None
                    want = dict(p.split("=", 1) for p in pairs)
                    if not want:
                        broken.append(f"{a.expect}: line '{label}' has no column=value pair")
                        continue
                    bad += compare(label, got, want, out)
    print("\ncheck\tcolumn\texpected\tgot\tresult")
    for r in out:
        print("\t".join(map(str, r)))
    print(f"\n{len(out) - bad} of {len(out)} equal, {bad} different")
    if not out:
        broken.append("nothing was compared: no --counts-tsv or --expect, or the files held no checks")
    for b in broken:
        print(f"ERROR {b}")
    return 1 if bad or broken else 0


if __name__ == "__main__":
    sys.exit(main())
