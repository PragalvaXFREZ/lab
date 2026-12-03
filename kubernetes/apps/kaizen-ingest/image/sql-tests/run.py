# /// script
# requires-python = ">=3.11"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Synthetic-row tests for migrations/002_fact.sql and 003_mart.sql. No real log rows.

Usage: uv run run.py POSTGRES_URL

The URL's role must be able to create databases. Each run creates a throwaway database, applies the raw tables
(migrations/001_raw.sql, or raw_contract.sql while 001 does not exist yet), then 002 and 003 twice, loads
synthetic lines into raw.line, checks the results, and drops the database.
"""
import hashlib
import json
import random
import secrets
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

HERE = Path(__file__).resolve().parent
MIGRATIONS = HERE.parent / "migrations"
NPT = timezone(timedelta(hours=5, minutes=45))
FAILS: list[str] = []


def check(name, got, want):
    if got != want:
        FAILS.append(f"{name}: got {got!r}, want {want!r}")
    print(("ok   " if got == want else "FAIL ") + name)


def ts(day: str, hhmm: str) -> str:
    return f"{day}T{hhmm}:00+05:45"


class Log:
    def __init__(self, cur):
        self.cur, self.n = cur, {}

    def add(self, file: str, row):
        """Append one line. A dict is written as JSON; a str is written as is (a blank or torn line)."""
        n = self.n[file] = self.n.get(file, 0) + 1
        raw = row if isinstance(row, str) else json.dumps(row, ensure_ascii=False)
        self.cur.execute(
            "insert into raw.line (source, file, line_no, raw, sha256) values ('hermes-log', %s, %s, %s, %s)",
            (file, n, raw, hashlib.sha256(raw.encode()).digest()),
        )

    def note(self, day, at, items, **extra):
        self.add("log/notes.jsonl", {"at": at, "day": day, "items": [{"item": i, "status": s, "text": ""} for i, s in items],
                                     "message_ids": [], "by": "hermes", **extra})

    def msg(self, day, at, text="one two three four", voice=False, slot=None):
        row = {"id": secrets.token_hex(6), "at": at, "day": day, "thread_id": None, "thread_day": day, "link": "",
               "text": text, "attachments": []}
        if voice:
            row |= {"source": "voice", "slot": slot or "talk"}
        self.add("log/messages.jsonl", row)

    def checkin(self, day, at, slot="plan"):
        self.add("log/checkins.jsonl", {"at": at, "day": day, "slot": slot, "posted": True, "text": "x"})

    def doc(self, path, raw: str):
        self.cur.execute(
            "insert into raw.doc_version (source, path, raw, sha256) values ('hermes-log', %s, %s, %s)",
            (path, raw, hashlib.sha256(raw.encode()).digest()),
        )


def day_items(cur, as_of=None):
    cur.execute("select day::text, item, planned, unplanned, final_status, first_line, last_line"
                " from fact.day_item(%s::timestamptz) order by day, item", (as_of,))
    return {(r[0], r[1]): r[2:] for r in cur.fetchall()}


def week(cur, monday, as_of=None, cols="*"):
    cur.execute(f"select {cols} from mart.counts(%s::date, %s::date + 6, %s::timestamptz)", (monday, monday, as_of))
    names = [d.name for d in cur.description]
    rows = cur.fetchall()
    return dict(zip(names, rows[0])) if len(rows) == 1 else None


def reference_fold(notes):
    """planlog.day_state, the loop at planlog.py:113-138, on (day, scope, items) tuples in file order."""
    out = {}
    for day in sorted({n[0] for n in notes}):
        state, order = {}, []
        for line_no, (d, scope, items) in enumerate(notes, 1):
            if d != day or scope == "week":
                continue
            for item, status in items:
                if item not in state:
                    order.append(item)
                    state[item] = {"planned": False, "unplanned": False, "status": None, "first": line_no}
                e = state[item]
                if status == "planned":
                    e["planned"] = True
                elif not e["planned"]:
                    e["unplanned"] = True
                e["status"], e["last"] = status, line_no
        for k in order:
            e = state[k]
            if e["status"] != "dropped":
                out[(day, k)] = (e["planned"], e["unplanned"], e["status"], e["first"], e["last"])
    return out


def scenario_rules(cur):
    log = Log(cur)
    mon = "2025-01-06"  # a Monday, ISO week 2025-W02, in the past so every day has elapsed
    tue, wed, thu, fri, sat, sun = (str(date(2025, 1, 6) + timedelta(days=i)) for i in range(1, 7))
    log.note(mon, ts(mon, "06:00"), [("a", "done")])                     # 1 reported first
    log.note(mon, ts(mon, "07:00"), [("a", "planned")])                  # 2 then planned: both flags
    log.note(mon, ts(mon, "08:00"), [("b", "dropped")])                  # 3 dropped first
    log.note(mon, ts(mon, "09:00"), [("b", "done")])                     # 4 then re-reported: kept, unplanned
    log.note(mon, ts(mon, "10:00"), [("c", "planned")])                  # 5
    log.note(mon, ts(mon, "11:00"), [("c", "dropped")])                  # 6 final dropped: removed
    log.note(mon, ts(mon, "12:00"), [("w", "planned")], scope="week")    # 7 week scope: ignored
    log.note(tue, ts(tue, "06:00"), [("d", "planned"), ("d", "done")])   # 8 twice in one note: array order
    log.note(tue, ts(tue, "07:00"), [("e", "planned")])                  # 9
    log.note(tue, ts(tue, "20:00"), [("e", "done")])                     # 10 same at as 11
    log.note(tue, ts(tue, "20:00"), [("e", "not_done")])                 # 11 same at: line order wins
    log.note(wed, ts(wed, "06:00"), [("f", "planned")])                  # 12
    log.note(wed, ts(wed, "21:00"), [("f", "done")])                     # 13 after the cut below
    log.note(thu, ts(thu, "08:00"), [], off="holiday")                   # 14 off day
    log.note(fri, ts(fri, "08:00"), [], off="trip")                      # 15
    log.note(fri, ts(fri, "09:00"), [], off="")                          # 16 latest off is empty: not off
    log.note(sat, ts(fri, "22:00"), [("g", "planned")])                  # 17 planned before Saturday 05:00
    log.note(sat, ts(sat, "21:00"), [("g", "partly")])                   # 18
    log.note(sun, ts(sun, "21:00"), [("s", "planned"), ("s", "partly")]) # 19 study item
    for d in (mon, tue, sat):
        log.msg(d, ts(d, "21:30"))
    log.msg(sun, ts(sun, "21:30"), voice=True, slot="reflection")
    log.msg(sat, ts(sat, "22:00"), voice=True, slot="reflection")
    log.msg(tue, ts(tue, "22:00"), text="ok", voice=True)
    cur.execute("insert into mart.study_item values ('s')")
    cur.execute("insert into mart.standing_item values ('b')")

    rows = day_items(cur)
    check("reported then planned: both flags, final planned", rows[(mon, "a")], (True, True, "planned", 1, 2))
    check("dropped then reported: kept, unplanned", rows[(mon, "b")], (False, True, "done", 3, 4))
    check("final dropped: removed", (mon, "c") in rows, False)
    check("week-scope note ignored", (mon, "w") in rows, False)
    check("same item twice in one note: array order", rows[(tue, "d")], (True, False, "done", 8, 8))
    check("same at: file line order wins", rows[(tue, "e")], (True, False, "not_done", 9, 11))
    cut = ts(wed, "12:00")
    check("as_of cut: later note not read", day_items(cur, cut)[(wed, "f")], (True, False, "planned", 12, 12))
    check("no cut: later note read", rows[(wed, "f")], (True, False, "done", 12, 13))
    check("as_of cut drops rows from later notes", (sat, "g") in day_items(cur, cut), False)

    w = week(cur, mon)
    check("week id is the Hermes id, lower case", w["iso_week"], "2025-w02")
    check("week counts", {k: w[k] for k in ("planned", "done", "partly", "not_done", "no_word", "unplanned_done",
                                            "unplanned_done_only", "unplanned_any", "rows", "done_or_partly_all")},
          {"planned": 6, "done": 2, "partly": 2, "not_done": 1, "no_word": 1, "unplanned_done": 1,
           "unplanned_done_only": 1, "unplanned_any": 2, "rows": 7, "done_or_partly_all": 5})
    check("say_do = done / planned", w["say_do"], round(__import__("decimal").Decimal(2) / 6, 4))
    check("drift = unplanned done or partly / all done or partly", float(w["drift"]), 0.2)
    check("drift without standing items", float(w["drift_without_standing"]), 0.0)
    check("week cut changes counts", (week(cur, mon, cut)["done"], week(cur, mon, cut)["no_word"]), (1, 2))
    check("off days: latest non-null off, empty is not off", w["off_days"], 1)
    check("study cadence from mart.study_item", (w["study_days"], w["study_done_days"], w["study_partly_days"]), (1, 0, 1))
    check("adherence counts", (w["eligible_days"], w["planned_days"], w["message_days"], w["adherence_days"]), (6, 5, 4, 4))
    check("stricter adherence counts", (w["adherence_before_start_days"], w["adherence_voice_reflection_days"]), (1, 2))
    check("typed messages", w["typed_messages"], 3)
    cur.execute("set timezone = 'America/Los_Angeles'")
    la = week(cur, mon)
    cur.execute("set timezone = 'UTC'")
    check("session time zone does not change counts", {k: v for k, v in la.items() if k != "as_of_used"},
          {k: v for k, v in w.items() if k != "as_of_used"})
    cur.execute("select fact.workday('2030-01-08T04:59:00+05:45'), fact.workday('2030-01-08T05:00:00+05:45')")
    check("work day turns at 05:00 Kathmandu", tuple(map(str, cur.fetchone())), ("2030-01-07", "2030-01-08"))


def scenario_unparsed(cur):
    """raw keeps a blank or torn line as sent. The fact layer skips it, lists it, and the counts do not change."""
    log, d = Log(cur), "2025-02-03"
    log.note(d, ts(d, "06:00"), [("a", "planned"), ("b", "planned")])  # 1
    log.add("log/notes.jsonl", "")                                       # 2 blank
    log.add("log/notes.jsonl", '{"at": "2025-02-03T07:00:00+05:45", "day": "2025-02-0')  # 3 torn
    log.note(d, ts(d, "21:00"), [("a", "done"), ("c", "partly")])      # 4
    log.msg(d, ts(d, "21:30"))
    log.add("log/messages.jsonl", "   ")
    log.add("log/messages.jsonl", json.dumps({"id": "x", "at": ts(d, "21:40"), "day": d, "text": "a\u0000b"}))
    log.doc("log/items.json", json.dumps({"a": {"name": "A", "first_seen": d}}))
    log.doc("log/items.json", '{"a": {"name": ')                          # newer version, torn
    cur.execute("select file, line_no from fact.unparsed_line order by file, line_no")
    check("blank, torn and \\u0000 lines are listed in fact.unparsed_line", cur.fetchall(),
          [("log/messages.jsonl", 2), ("log/messages.jsonl", 3), ("log/notes.jsonl", 2), ("log/notes.jsonl", 3)])
    check("fact.note skips them", [r[0] for r in cur.execute("select line_no from fact.note order by 1").fetchall()], [1, 4])
    w = week(cur, d)
    check("counts with a blank and a torn line between two notes",
          {k: w[k] for k in ("planned", "done", "no_word", "unplanned_done", "rows", "typed_messages")},
          {"planned": 2, "done": 1, "no_word": 1, "unplanned_done": 1, "rows": 3, "typed_messages": 1})
    check("the fold equals planlog.day_state on the parsed notes", day_items(cur),
          reference_fold([(d, None, [("a", "planned"), ("b", "planned")]), (d, None, []), (d, None, []),
                          (d, None, [("a", "done"), ("c", "partly")])]))
    check("fact.doc keeps the newest version that parses", cur.execute("select name from fact.item").fetchall(), [("A",)])


def scenario_python_values(cur):
    """off counts by Python truthiness of the latest non-null value; a null status behaves as planlog.day_state."""
    log = Log(cur)
    days = [str(date(2025, 4, 7) + timedelta(days=i)) for i in range(7)]  # Monday to Sunday
    offs = ["trip", False, 0, [], {}, True, 1]
    for d, value in zip(days, offs):
        log.note(d, ts(d, "08:00"), [], off=value)
    log.note(days[0], ts(days[0], "09:00"), [], off=None)                  # null does not replace "trip"
    log.note(days[5], ts(days[5], "09:00"), [], off="")                    # later "" replaces true: not off
    cur.execute("select day::text, is_off from fact.day_off() order by day")
    want = {d: bool(v) for d, v in zip(days, offs)} | {days[5]: False}
    check("off follows Python truthiness, latest non-null value wins", dict(cur.fetchall()), want)
    check("off days in the week", week(cur, days[0])["off_days"], sum(want.values()))
    log.note(days[1], ts(days[1], "10:00"), [("n", None), ("p", "planned")])
    log.note(days[1], ts(days[1], "11:00"), [("p", None)])
    rows = day_items(cur)
    check("null status first: kept, unplanned", rows[(days[1], "n")], (False, True, None, 10, 10))
    check("null status after planned: kept, planned, no unplanned flag", rows[(days[1], "p")], (True, False, None, 10, 11))


def scenario_time_zone(cur):
    """A session zone whose DST change skips midnight (America/Havana, 9 March 2025) keeps every day."""
    log = Log(cur)
    log.note("2025-03-03", ts("2025-03-03", "06:00"), [("a", "planned")])
    log.note("2025-03-16", ts("2025-03-16", "06:00"), [("b", "planned")])
    log.checkin("2025-02-26", ts("2025-02-26", "08:00"))
    as_of = ts("2025-03-16", "12:00")
    cols = "period_start, period_end, iso_week, days, planned, checkins"
    cur.execute("set timezone = 'UTC'")
    utc = cur.execute(f"select {cols} from mart.counts(as_of => %s::timestamptz)", (as_of,)).fetchall()
    cur.execute("set timezone = 'America/Havana'")
    havana = cur.execute(f"select {cols} from mart.counts(as_of => %s::timestamptz)", (as_of,)).fetchall()
    cur.execute("set timezone = 'UTC'")
    check("Havana DST session zone gives the same weeks as UTC", havana, utc)
    check("week with the DST change keeps its last day", [r[:5] for r in utc if r[2] == "2025-w11"],
          [(date(2025, 3, 10), date(2025, 3, 16), "2025-w11", 7, 1)])
    check("a check-in before the first note is counted", [r[5] for r in utc if r[2] == "2025-w09"], [1])


def scenario_work_merge(cur):
    log = Log(cur)
    log.add("log/work.jsonl", {"day": "2030-01-07", "session": "s1", "kind": "thread", "from": "09:00", "to": "09:30", "acts": 3})
    log.add("log/work.jsonl", {"day": "2030-01-07", "session": "s1", "line": "x", "line_at": "2030-01-07T10:00:00+05:45"})
    log.add("log/work.jsonl", {"day": "2030-01-07", "session": "s1", "kind": "voice", "to": "10:15", "acts": 5})
    cur.execute("select kind, from_hm, to_hm, acts, has_sentence, lines from fact.work_session")
    check("work log: lines merged in order, later keys win", cur.fetchall(), [("voice", "09:00", "10:15", 5, True, 3)])


def scenario_random(cur, seed=7, n=400):
    rng = random.Random(seed)
    days = [str(date(2030, 3, 1) + timedelta(days=i)) for i in range(10)]
    statuses = ["planned", "planned", "done", "partly", "not_done", "dropped", None]
    notes, log = [], Log(cur)
    for i in range(n):
        day = rng.choice(days)
        items = [(rng.choice("pqrstu"), rng.choice(statuses)) for _ in range(rng.randint(0, 3))]
        scope = "week" if rng.random() < 0.05 else None
        notes.append((day, scope, items))
        extra = {"scope": scope} if scope else {}
        log.note(day, ts(days[0], "06:00"), items, **extra)
    check(f"random fold equals planlog.day_state ({n} notes, seed {seed})", day_items(cur), reference_fold(notes))


def apply_migrations(conn):
    raw = MIGRATIONS / "001_raw.sql"
    files = [raw if raw.exists() else HERE / "raw_contract.sql", MIGRATIONS / "002_fact.sql", MIGRATIONS / "003_mart.sql"]
    for _ in range(2):
        for f in files:
            conn.execute(f.read_text())
    print(f"applied twice: {', '.join(f.name for f in files)}")


def main() -> int:
    admin = sys.argv[1]
    name = "kaizen_test_" + secrets.token_hex(4)
    with psycopg.connect(admin, autocommit=True) as a:
        a.execute(f"create database {name}")
    try:
        url = make_conninfo(**(conninfo_to_dict(admin) | {"dbname": name}))
        for scenario in (scenario_rules, scenario_unparsed, scenario_python_values, scenario_time_zone,
                         scenario_work_merge, scenario_random):
            with psycopg.connect(url, autocommit=True) as conn:
                conn.execute("drop schema if exists raw, fact, mart cascade")
                apply_migrations(conn)
                with conn.cursor() as cur:
                    scenario(cur)
    finally:
        with psycopg.connect(admin, autocommit=True) as a:
            a.execute(f"drop database if exists {name} with (force)")
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    for f in FAILS:
        print("  " + f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
