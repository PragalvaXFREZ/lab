-- fact (run telemetry): finished Hermes job runs and model requests as typed rows, computed from raw.line.
--
-- Source hermes-telemetry. The ProBook writes three append-only files (hermes-kaizen, hermes/telemetry/):
--   log/run-failures.jsonl     one line per job run that did not complete, and one more if Hermes later
--                              changes that run's status (it can recover a run it had marked unknown)
--   log/run-totals.jsonl       one line per closed period (15 minutes): per job, runs ended and how
--   log/provider-totals.jsonl  one line per closed period: per provider, model and outcome, counts and tokens
--
-- Like 002: views and functions only, nothing stored, safe to run again. Needs 001_raw.sql and 002_fact.sql.
-- Every reader goes through fact.line, so a blank or torn line is skipped. A value of the wrong type becomes
-- null instead of failing the query: fact.num and fact.ts check before they cast.
-- A period that was written twice (the ProBook rewrites one after a crash left a torn line) counts once, and a
-- run with two lines has the status of the later one: the later line wins, as everywhere in fact.

create or replace function fact.num(v jsonb) returns bigint
language sql immutable parallel safe
return case when jsonb_typeof(v) = 'number' then round((v #>> '{}')::numeric)::bigint end;

comment on function fact.num(jsonb) is 'A JSON number as bigint; null for anything that is not a number.';

create or replace function fact.ts(v text) returns timestamptz
language sql stable parallel safe
return case when pg_input_is_valid(v, 'timestamptz') then v::timestamptz end;

comment on function fact.ts(text) is 'A timestamp from text; null when the text is not one.';

create or replace view fact.run_outcome as
select distinct on (l.j->>'id')
       l.j->>'id'                      as id,
       l.line_no,
       l.j->>'job'                     as job,
       l.j->>'name'                    as job_name,
       l.j->>'profile'                 as profile,
       l.j->>'status'                  as status,
       l.j->>'source'                  as trigger,
       fact.ts(l.j->>'ended_at')       as ended_at,
       fact.num(l.j->'duration_ms')    as duration_ms,
       l.j->>'delivery'                as delivery,
       l.j->>'class'                   as class,
       l.j->>'owner'                   as owner,
       l.j->>'hermes_type'             as hermes_type,
       l.j->>'line'                    as line
from fact.line l
where l.source = 'hermes-telemetry' and l.file = 'log/run-failures.jsonl'
  and jsonb_typeof(l.j) = 'object' and l.j->>'id' is not null and fact.ts(l.j->>'ended_at') is not null
order by l.j->>'id', l.line_no desc;

comment on view fact.run_outcome is
    'The latest line of every run that at some time had not completed. A run Hermes recovered later has status completed here.';

create or replace view fact.run_failure as
select * from fact.run_outcome where status is distinct from 'completed';

comment on view fact.run_failure is
    'One row per Hermes job run that did not complete: class, owner and the one line of the error that left the ProBook.';

create or replace view fact.run_period as
select distinct on (fact.ts(l.j->>'start'))
       fact.ts(l.j->>'start')                                                              as period_start,
       fact.ts(l.j->>'start') + make_interval(mins => coalesce(fact.num(l.j->'minutes'), 15)::int) as period_end,
       l.j->'complete' = 'true'::jsonb                                                     as complete,
       fact.num(l.j->'runs')                                                               as runs,
       case when jsonb_typeof(l.j->'jobs') = 'object' then l.j->'jobs' else '{}'::jsonb end as jobs,
       l.line_no
from fact.line l
where l.source = 'hermes-telemetry' and l.file = 'log/run-totals.jsonl'
  and jsonb_typeof(l.j) = 'object' and fact.ts(l.j->>'start') is not null
order by fact.ts(l.j->>'start'), l.line_no desc;

comment on view fact.run_period is
    'One row per closed period of job runs. complete is false when the ProBook ledger no longer held the whole period.';

create or replace view fact.run_total as
select p.period_start, p.period_end, p.complete,
       j.key                              as job,
       j.value->>'name'                   as job_name,
       fact.num(j.value->'n')             as runs,
       fact.num(j.value->'completed')     as completed,
       fact.num(j.value->'failed')        as failed,
       fact.num(j.value->'unknown')       as unknown,
       fact.num(j.value->'cancelled')     as cancelled,
       fact.num(j.value->'missed')        as missed,
       fact.num(j.value->'delivered')     as delivered,
       fact.num(j.value->'queued')        as delivery_queued,
       fact.num(j.value->'dur_n')         as timed_runs,
       fact.num(j.value->'dur_ms')        as duration_ms,
       fact.num(j.value->'dur_max_ms')    as longest_ms
from fact.run_period p
cross join lateral jsonb_each(p.jobs) j
where jsonb_typeof(j.value) = 'object';

comment on view fact.run_total is
    'Per job and period: runs that ended, by status, and their total and longest duration, as they stood when the period closed.';

create or replace view fact.provider_period as
select distinct on (fact.ts(l.j->>'start'))
       fact.ts(l.j->>'start')                                                              as period_start,
       fact.ts(l.j->>'start') + make_interval(mins => coalesce(fact.num(l.j->'minutes'), 15)::int) as period_end,
       l.j->'recorded' = 'true'::jsonb                                                     as recorded,
       fact.num(l.j->'requests')                                                           as requests,
       case when jsonb_typeof(l.j->'rows') = 'array' then l.j->'rows' else '[]'::jsonb end as rows,
       l.line_no
from fact.line l
where l.source = 'hermes-telemetry' and l.file = 'log/provider-totals.jsonl'
  and jsonb_typeof(l.j) = 'object' and fact.ts(l.j->>'start') is not null
order by fact.ts(l.j->>'start'), l.line_no desc;

comment on view fact.provider_period is
    'One row per closed period of model requests. recorded is false when the recorder wrote nothing in that hour.';

create or replace view fact.provider_total as
select p.period_start, p.period_end,
       r->>'provider'                   as provider,
       r->>'host'                       as host,
       r->>'model'                      as model,
       r->>'kind'                       as kind,
       r->>'job'                        as job,
       r->>'profile'                    as profile,
       r->'ok' = 'true'::jsonb          as ok,
       fact.num(r->'status')::int       as status,
       r->>'error_type'                 as error_type,
       r->>'reason'                     as reason,
       fact.num(r->'n')                 as requests,
       fact.num(r->'dur_ms')            as duration_ms,
       fact.num(r->'dur_max_ms')        as longest_ms,
       fact.num(r->'in')                as input_tokens,
       fact.num(r->'out')               as output_tokens,
       fact.num(r->'cache_read')        as cache_read_tokens,
       fact.num(r->'cache_write')       as cache_write_tokens,
       fact.num(r->'reasoning')         as reasoning_tokens
from fact.provider_period p
cross join lateral jsonb_array_elements(p.rows) r
where jsonb_typeof(r) = 'object';

comment on view fact.provider_total is
    'Per provider, model, outcome and period: model requests, their duration and token counts. No text and no cost.';
