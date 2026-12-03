-- fact: the Hermes planning log as typed rows, computed from raw.* at query time.
--
-- Every object here is a view or a function over raw.line and raw.doc_version. Nothing is stored, so there is
-- nothing to rebuild or to keep in step after an ingest: the facts are always the fold of what raw holds now.
-- Running this file again replaces every object with the same definition. It needs only 001_raw.sql.
-- The migrate job applies each numbered file once and refuses an applied file that changed, so a change after the
-- first deploy goes in a new numbered file (a function that changes its output columns must be dropped there first).
--
-- raw keeps every line exactly as sent, including a blank or torn line. Every reader here goes through fact.line or
-- fact.doc, which keep only text that is valid jsonb. fact.unparsed_line lists the lines they skip. planlog.read_lines
-- skips blank lines the same way; json.loads also reads a \u0000 escape, which jsonb refuses, so such a line is
-- listed in fact.unparsed_line instead of counted.
--
-- Rules copied from the Hermes code (hermes-kaizen, hermes/daily-planning/):
--   * A work day runs 05:00 to 04:59 in Asia/Kathmandu (fixed UTC+05:45, no DST). planlog.py workday().
--   * A note's day is the date Hermes saved with it, not a clock computation.
--   * Line order is data. The latest line wins by file line number, then by position in the items array.
--     Never by the at stamp: stamps tie.
--   * A note with scope "week" is ignored by every count.

create schema if not exists fact;

create or replace function fact.workday(t timestamptz) returns date
language sql immutable parallel safe
return ((t at time zone 'Asia/Kathmandu') - interval '5 hours')::date;

comment on function fact.workday(timestamptz) is
    'The Hermes work day of a moment: the Asia/Kathmandu date of the moment minus 5 hours.';

create or replace function fact.day_start(d date) returns timestamptz
language sql immutable parallel safe
return (d + time '05:00') at time zone 'Asia/Kathmandu';

comment on function fact.day_start(date) is 'The moment a Hermes work day starts: 05:00 Asia/Kathmandu on that date.';

-- The parse. The CASE makes sure the cast never runs on invalid text, whatever order the planner gives the
-- conditions; offset 0 keeps the subquery from being pulled up, so each line is parsed once per query, not once per
-- column.
create or replace view fact.line as
select l.source, l.file, l.line_no, p.j
from raw.line l
cross join lateral (
    select case when pg_input_is_valid(l.raw, 'jsonb') then l.raw::jsonb end as j
    offset 0
) p
where p.j is not null;

comment on view fact.line is 'Every line of raw.line that is valid jsonb, parsed. Blank and torn lines are left out.';

create or replace view fact.unparsed_line as
select l.source, l.file, l.line_no
from raw.line l
where not pg_input_is_valid(l.raw, 'jsonb');

comment on view fact.unparsed_line is
    'Lines of raw.line that are not valid jsonb (blank, torn, or a \u0000 escape). Every fact view skips them.';

-- Python truthiness of a JSON value: false for null, false, 0, "", [] and {}; true for anything else.
create or replace function fact.truthy(v jsonb) returns boolean
language sql immutable parallel safe
return case jsonb_typeof(v)
    when 'string' then v #>> '{}' <> ''
    when 'boolean' then v = 'true'::jsonb
    when 'number' then (v #>> '{}')::numeric <> 0
    when 'array' then v <> '[]'::jsonb
    when 'object' then v <> '{}'::jsonb
    else false
end;

-- log/notes.jsonl: Hermes's readings of the plan. One row per parsed file line.
create or replace view fact.note as
select l.line_no,
       (j ->> 'at')::timestamptz as at,
       (j ->> 'day')::date as day,
       j ->> 'scope' as scope,
       j ->> 'off' as off,
       fact.truthy(j -> 'off') as is_off,
       j ->> 'by' as by
from fact.line l
where l.source = 'hermes-log' and l.file = 'log/notes.jsonl';

comment on view fact.note is
    'One row per parsed line of log/notes.jsonl. off is null when the key is absent or null. is_off: the off value '
    'is truthy as Python reads it (weekly.py and monthly.py test "if off").';

-- One row per element of notes.items[], with its position in the array.
create or replace view fact.note_item as
select l.line_no,
       e.ord::int as ord,
       e.v ->> 'item' as item,
       e.v ->> 'status' as status
from fact.line l
cross join lateral jsonb_array_elements(l.j -> 'items') with ordinality as e(v, ord)
where l.source = 'hermes-log' and l.file = 'log/notes.jsonl';

comment on view fact.note_item is
    'One row per element of items[] in log/notes.jsonl. (line_no, ord) is the fold order. status is one of planned, done, partly, not_done, dropped.';

-- The plan row: one per (day, item). This is planlog.day_state (planlog.py:113-138) as a query.
create or replace function fact.day_item(as_of timestamptz default null)
returns table (
    day date,
    item text,
    planned boolean,
    unplanned boolean,
    final_status text,
    first_line int,
    last_line int,
    first_at timestamptz,
    last_at timestamptz
)
language sql stable
as $$
    with ev as (
        select n.day, i.item, i.status, n.line_no, i.ord, n.at,
               coalesce(bool_or(i.status = 'planned') over (
                   partition by n.day, i.item order by n.line_no, i.ord
                   rows between unbounded preceding and 1 preceding), false) as planned_before
        from fact.note n
        join fact.note_item i using (line_no)
        where n.scope is distinct from 'week'
          and (as_of is null or n.at <= as_of)
    )
    select day, item,
           coalesce(bool_or(status = 'planned'), false),
           coalesce(bool_or(status is distinct from 'planned' and not planned_before), false),
           (array_agg(status order by line_no desc, ord desc))[1],
           min(line_no),
           max(line_no),
           (array_agg(at order by line_no, ord))[1],
           (array_agg(at order by line_no desc, ord desc))[1]
    from ev
    group by day, item
    having (array_agg(status order by line_no desc, ord desc))[1] is distinct from 'dropped'
$$;

comment on function fact.day_item(timestamptz) is
    'One row per (day, item), as planlog.day_state builds it. Reads only notes whose at is at or before as_of '
    '(null: all). planned: some element said planned. unplanned: an element with another status came before the '
    'first planned one, a null status included, as in Python. final_status: the last element by line, then array '
    'position. Rows whose final status is dropped are removed; a null final status is kept.';

-- The day's off reason: the latest non-null off on that day's notes. Counts take is_off, its Python truthiness.
create or replace function fact.day_off(as_of timestamptz default null)
returns table (day date, off text, is_off boolean)
language sql stable
as $$
    select distinct on (n.day) n.day, n.off, n.is_off
    from fact.note n
    where n.off is not null
      and n.scope is distinct from 'week'
      and (as_of is null or n.at <= as_of)
    order by n.day, n.line_no desc
$$;

comment on function fact.day_off(timestamptz) is
    'The latest non-null off value per day among notes at or before as_of (planlog.py:121-122).';

-- log/messages.jsonl: what the person wrote or said. Typed messages and voice turns.
create or replace view fact.message as
select l.line_no,
       j ->> 'id' as id,
       (j ->> 'at')::timestamptz as at,
       (j ->> 'day')::date as day,
       (j ->> 'thread_day')::date as thread_day,
       case when j ->> 'source' = 'voice' then 'voice' else 'typed' end as kind,
       j ->> 'slot' as slot,
       cardinality(regexp_split_to_array(btrim(j ->> 'text'), '\s+')) as words
from fact.line l
where l.source = 'hermes-log' and l.file = 'log/messages.jsonl';

comment on view fact.message is
    'One row per line of log/messages.jsonl. day is the work day Hermes saved at capture. kind: typed or voice. '
    'words: whitespace-separated word count; planlog.worth_quoting keeps typed always and voice when words >= 4.';

-- log/checkins.jsonl: what Hermes posted, or asked facts for.
create or replace view fact.checkin as
select l.line_no,
       (j ->> 'at')::timestamptz as at,
       (j ->> 'day')::date as day,
       j ->> 'slot' as slot,
       (j ->> 'posted')::boolean as posted,
       coalesce(ltrim(j ->> 'text') like '⚠️%', false) as notice
from fact.line l
where l.source = 'hermes-log' and l.file = 'log/checkins.jsonl';

comment on view fact.checkin is
    'One row per line of log/checkins.jsonl. notice: a gateway status line that readers hide (planlog.is_notice).';

-- Merge jsonb objects in order; later keys win. Used for the work log fold.
create or replace aggregate fact.jsonb_merge(jsonb) (sfunc = jsonb_concat, stype = jsonb, initcond = '{}');

-- log/work.jsonl: sessions with Hermes. One row per (session, day), every line merged in file order
-- (worklog.rows, worklog.py:185-190).
create or replace view fact.work_session as
select day, session,
       m ->> 'kind' as kind,
       m ->> 'area' as area,
       m ->> 'from' as from_hm,
       m ->> 'to' as to_hm,
       (m ->> 'acts')::int as acts,
       (m ->> 'last_at')::timestamptz as last_at,
       m ? 'line' as has_sentence,
       lines
from (
    select (l.j ->> 'day')::date as day,
           l.j ->> 'session' as session,
           fact.jsonb_merge(l.j order by l.line_no) as m,
           count(*)::int as lines
    from fact.line l
    where l.source = 'hermes-log' and l.file = 'log/work.jsonl'
    group by 1, 2
) s;

comment on view fact.work_session is 'One row per (session, day) of log/work.jsonl, all lines merged, later keys win.';

-- Newest stored version of each whole-file document that is valid jsonb. The filter runs before distinct on, so a
-- newer version that does not parse leaves the last good one in place.
create or replace view fact.doc as
select distinct on (d.path) d.path, p.body, d.sha256, d.received_at
from raw.doc_version d
cross join lateral (
    select case when pg_input_is_valid(d.raw, 'jsonb') then d.raw::jsonb end as body
    offset 0
) p
where d.source = 'hermes-log' and p.body is not null
order by d.path, d.id desc;

comment on view fact.doc is 'The newest version of each document in raw.doc_version that is valid jsonb, parsed.';

-- log/items.json: slug to name and first-seen day.
create or replace view fact.item as
select k.key as item, k.value ->> 'name' as name, (k.value ->> 'first_seen')::date as first_seen
from fact.doc d
cross join lateral jsonb_each(d.body) as k
where d.path = 'log/items.json';

-- reports/work/<week>/notes.json: Hermes's verdicts on plans that got no word (gh_done, gh_started, nosign).
-- Documents carry no stamp of their own, so these follow the newest version and take no as_of.
create or replace view fact.github_verdict as
select split_part(d.path, '/', 3) as week,
       (v ->> 'day')::date as day,
       v ->> 'item' as item,
       v ->> 'outcome' as outcome
from fact.doc d
cross join lateral jsonb_array_elements(coalesce(d.body -> 'verdicts', '[]')) as v
where d.path like 'reports/work/%/notes.json';

comment on view fact.github_verdict is
    'Verdicts from the newest reports/work/<week>/notes.json. A planned row with no word takes its verdict here; the default is nosign (weekly.py:236-243).';
