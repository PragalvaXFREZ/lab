-- mart: weekly counts and the four invariants, computed from fact.* at query time.
--
-- No number is stored. Every function takes an optional as_of: only notes and messages whose own at stamp is at or
-- before as_of count, so a published report can be reproduced later. Every output row of mart.counts carries the as_of it used (as_of_used).
-- Running this file again replaces every function and keeps the operator tables and their rows. After the first
-- deploy a change goes in a new numbered file, as for 002_fact.sql.
--
-- The four invariants have no definition in the Hermes code. Each one below is a named, reversible choice.
-- The counts behind each ratio are returned too, so another definition can be computed without a migration.

create schema if not exists mart;

-- Operator input, not derived from raw. Item slugs are personal: they are loaded as rows, never written here.
create table if not exists mart.study_item (
    item text primary key
);
comment on table mart.study_item is
    'The items that count as study for the study cadence invariant. Loaded by an operator.';

create table if not exists mart.standing_item (
    item text primary key
);
comment on table mart.standing_item is
    'Standing things: named once and done often without a daily plan. The drift invariant reports them apart. Loaded by an operator.';

-- One row per calendar day, from the first day with a note, message or check-in to the later of the last day in the
-- log and the work day of as_of (or now). Weekly and range totals are sums over these rows. Days are built with date
-- arithmetic, so the session time zone does not change them.
create or replace function mart.day(as_of timestamptz default null)
returns table (
    day date,
    monday date,
    iso_week text,
    elapsed boolean,
    off boolean,
    rows int,
    planned int,
    done int,
    partly int,
    not_done int,
    no_word int,
    unplanned_done int,
    unplanned_done_only int,
    unplanned_any int,
    unplanned_standing_done int,
    done_or_partly_all int,
    study_row boolean,
    study_done boolean,
    study_partly boolean,
    has_planned boolean,
    planned_before_start boolean,
    has_message boolean,
    has_voice_reflection boolean,
    typed_messages int,
    checkins int
)
language sql stable
as $$
    with di as (select * from fact.day_item(as_of)),
    msg as (
        select m.day,
               count(*) filter (where m.kind = 'typed')::int as typed_messages,
               bool_or(m.kind = 'voice' and m.slot = 'reflection') as voice_reflection
        from fact.message m
        where as_of is null or m.at <= as_of
        group by m.day
    ),
    early as (
        select distinct n.day
        from fact.note n
        join fact.note_item i using (line_no)
        where i.status = 'planned'
          and n.scope is distinct from 'week'
          and n.at < fact.day_start(n.day)
          and (as_of is null or n.at <= as_of)
    ),
    ck as (
        select c.day, count(*)::int as checkins
        from fact.checkin c
        where c.slot in ('plan', 'morning', 'reflection')
          and (as_of is null or c.at <= as_of)
        group by c.day
    ),
    per_day as (
        select di.day,
               count(*)::int as rows,
               count(*) filter (where di.planned)::int as planned,
               count(*) filter (where di.planned and di.final_status = 'done')::int as done,
               count(*) filter (where di.planned and di.final_status = 'partly')::int as partly,
               count(*) filter (where di.planned and di.final_status = 'not_done')::int as not_done,
               count(*) filter (where di.planned and di.final_status = 'planned')::int as no_word,
               count(*) filter (where di.unplanned and di.final_status in ('done', 'partly'))::int as unplanned_done,
               count(*) filter (where di.unplanned and di.final_status = 'done')::int as unplanned_done_only,
               count(*) filter (where di.unplanned)::int as unplanned_any,
               count(*) filter (where di.unplanned and di.final_status in ('done', 'partly')
                                  and di.item in (select item from mart.standing_item))::int as unplanned_standing_done,
               count(*) filter (where di.final_status in ('done', 'partly'))::int as done_or_partly_all,
               bool_or(di.item in (select item from mart.study_item)) as study_row,
               bool_or(di.item in (select item from mart.study_item) and di.final_status = 'done') as study_done,
               bool_or(di.item in (select item from mart.study_item) and di.final_status = 'partly') as study_partly
        from di
        group by di.day
    ),
    -- materialized: the series reads first_day twice, and an inlined CTE would run its subqueries twice.
    bounds as materialized (
        select least((select min(n.day) from fact.note n
                      where n.scope is distinct from 'week' and (as_of is null or n.at <= as_of)),
                     (select min(m.day) from fact.message m where as_of is null or m.at <= as_of),
                     (select min(day) from ck)) as first_day,
               greatest((select max(day) from di), fact.workday(coalesce(as_of, now()))) as last_day,
               fact.workday(coalesce(as_of, now())) as today
    )
    select d,
           d - (extract(isodow from d)::int - 1),
           to_char(d::timestamp, 'IYYY-"w"IW'),
           d <= b.today,
           coalesce(o.is_off, false),
           coalesce(p.rows, 0), coalesce(p.planned, 0), coalesce(p.done, 0), coalesce(p.partly, 0),
           coalesce(p.not_done, 0), coalesce(p.no_word, 0), coalesce(p.unplanned_done, 0),
           coalesce(p.unplanned_done_only, 0), coalesce(p.unplanned_any, 0), coalesce(p.unplanned_standing_done, 0),
           coalesce(p.done_or_partly_all, 0),
           coalesce(p.study_row, false), coalesce(p.study_done, false), coalesce(p.study_partly, false),
           coalesce(p.planned, 0) > 0,
           e.day is not null,
           m.day is not null,
           coalesce(m.voice_reflection, false),
           coalesce(m.typed_messages, 0),
           coalesce(c.checkins, 0)
    from bounds b
    cross join lateral (select b.first_day + g as d from generate_series(0, b.last_day - b.first_day) as g) s
    left join per_day p on p.day = s.d
    left join fact.day_off(as_of) o on o.day = s.d
    left join msg m on m.day = s.d
    left join early e on e.day = s.d
    left join ck c on c.day = s.d
$$;

comment on function mart.day(timestamptz) is
    'Per calendar day: plan counts from fact.day_item, study flags, message and check-in facts. elapsed: the day '
    'is at or before the work day of as_of (or now). iso_week is the Hermes week id, for example 2026-w47. '
    'off: the latest non-null off value of the day is truthy as Python reads it. Columns: planned, done, partly, not_done, no_word count planned '
    'rows by final status (monthly.py:86-91). unplanned_done counts unplanned rows that ended done or partly, '
    'which is what Hermes calls unplanned done (weekly.py:254-257, monthly.py:92); unplanned_done_only counts done '
    'only; unplanned_any counts any status.';

-- Totals over days, per ISO week or over the whole range, with the four invariants.
create or replace function mart.counts(
    day_from date default null,
    day_to date default null,
    as_of timestamptz default null,
    by_week boolean default true
)
returns table (
    period_start date,
    period_end date,
    iso_week text,
    as_of_used timestamptz,
    days int,
    elapsed_days int,
    off_days int,
    rows int,
    planned int,
    done int,
    partly int,
    not_done int,
    no_word int,
    unplanned_done int,
    unplanned_done_only int,
    unplanned_any int,
    unplanned_standing_done int,
    done_or_partly_all int,
    say_do numeric,
    drift numeric,
    drift_without_standing numeric,
    study_days int,
    study_done_days int,
    study_partly_days int,
    eligible_days int,
    planned_days int,
    message_days int,
    adherence_days int,
    adherence numeric,
    adherence_before_start_days int,
    adherence_voice_reflection_days int,
    typed_messages int,
    checkins int
)
language sql stable
as $$
    select min(d.day), max(d.day),
           case when by_week then min(d.iso_week) end,
           coalesce(counts.as_of, now()),
           count(*)::int,
           count(*) filter (where d.elapsed)::int,
           count(*) filter (where d.off)::int,
           sum(d.rows)::int, sum(d.planned)::int, sum(d.done)::int, sum(d.partly)::int, sum(d.not_done)::int,
           sum(d.no_word)::int, sum(d.unplanned_done)::int, sum(d.unplanned_done_only)::int,
           sum(d.unplanned_any)::int, sum(d.unplanned_standing_done)::int, sum(d.done_or_partly_all)::int,
           round(sum(d.done)::numeric / nullif(sum(d.planned), 0), 4),
           round(sum(d.unplanned_done)::numeric / nullif(sum(d.done_or_partly_all), 0), 4),
           round((sum(d.unplanned_done) - sum(d.unplanned_standing_done))::numeric
                 / nullif(sum(d.done_or_partly_all) - sum(d.unplanned_standing_done), 0), 4),
           count(*) filter (where d.study_row)::int,
           count(*) filter (where d.study_done)::int,
           count(*) filter (where d.study_partly)::int,
           count(*) filter (where d.elapsed and not d.off)::int,
           count(*) filter (where d.has_planned)::int,
           count(*) filter (where d.has_message)::int,
           count(*) filter (where d.elapsed and not d.off and d.has_planned and d.has_message)::int,
           round((count(*) filter (where d.elapsed and not d.off and d.has_planned and d.has_message))::numeric
                 / nullif(count(*) filter (where d.elapsed and not d.off), 0), 4),
           count(*) filter (where d.elapsed and not d.off and d.planned_before_start and d.has_message)::int,
           count(*) filter (where d.elapsed and not d.off and d.has_planned and d.has_voice_reflection)::int,
           sum(d.typed_messages)::int,
           sum(d.checkins)::int
    from mart.day(counts.as_of) d
    where (day_from is null or d.day >= day_from)
      and (day_to is null or d.day <= day_to)
    group by case when by_week then d.monday end
    order by 1
$$;

comment on function mart.counts(date, date, timestamptz, boolean) is $c$
Totals of mart.day between day_from and day_to (null: no bound), one row per ISO week (by_week) or one row for the
whole range. as_of cuts notes, messages and check-ins by their own at stamp (null: everything, stamped now()).

The four invariants. Each is a reversible default; the counts beside it allow other definitions.
say_do: done / planned. Planned rows that ended done, over planned rows (the meaning monthly.py and weekly.py use).
  partly does not count. A plan finished on a later day does not count for the day it was named for.
drift: unplanned_done / done_or_partly_all. Unplanned rows that ended done or partly, over all rows that ended done
  or partly. unplanned_any keeps the count of any status. drift_without_standing removes rows whose item is in
  mart.standing_item from both sides.
study cadence: study_days, the distinct days in the period with a row for an item in mart.study_item;
  study_done_days and study_partly_days beside it.
adherence: adherence_days / eligible_days. Eligible days are elapsed days that are not off. An adhering day has at
  least one planned row and at least one message by day. Stricter counts beside it:
  adherence_before_start_days (a planned note saved before the day started at 05:00, and a message) and
  adherence_voice_reflection_days (a planned row and a voice turn in the reflection slot).
$c$;

create or replace view mart.weekly as
select * from mart.counts();

comment on view mart.weekly is 'mart.counts per ISO week over the whole log, as of now.';
