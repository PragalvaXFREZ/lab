# 0014 - Run telemetry through kaizen-ingest, one line of an error at most

- Status: accepted
- Date: 2026-12-12
- Amends: [0010](./0010-kaizen-ingest-gateway.md), "what the ProBook token can do", and the scope of [0012](./0012-hermes-telemetry.md)

## Context

[0012](./0012-hermes-telemetry.md) brought Hermes's own health export into Prometheus. A day of it showed what that export cannot carry:

- Hermes 1.0.0 hands each scheduled run to a separate worker process, and only the gateway process has the exporter. The start of a run arrives; `completed`, `failed`, the duration and the delivery outcome never do. Versions 1.0.1, 1.0.2 and the upstream main branch of 11 December 2026 are the same. A search of the source found no setting that runs jobs inside the gateway and no plugin hook that fires when a run ends.
- It carries nothing about model requests: no provider, model, outcome or token count.
- It carries no reason for a failure, by design.

The question the owner wants answered is which runs and which provider calls failed, why, and whose it is to fix. Hermes keeps the answers on the ProBook: a run ledger with every outcome and the redacted error text (the last 1,000 finished runs, about 16 hours at the present rate), and plugin hooks after every model request and every error.

Three ways to get finished runs off the ProBook were compared against the Hermes source and the live ledger:

| Way | Finding |
| --- | --- |
| Change how Hermes dispatches runs so the gateway sees them end | No such setting found. |
| A Hermes plugin that reports when a run ends | No hook found for it. Script-only jobs have no session either. |
| Read the ledger | Has every outcome. Read-only. Works today. |

Three places to keep the reason for a failure were compared:

| Place | Finding |
| --- | --- |
| Prometheus labels | 7 days. Free text as a label value grows without bound. |
| Loki | 72 hours, on a 5 Gi volume. Ninety days needs a larger volume and a retention rule of its own. Nothing checks what arrived against what was sent. |
| PostgreSQL through kaizen-ingest ([0010](./0010-kaizen-ingest-gateway.md)) | Already deployed. Each line is stored once by key, every cycle is reconciled by count and hash, a silent mirror raises an alert, and nothing expires. Its pod and the database primary are not on the node that carries the telemetry collector. |

kaizen-ingest hashes every line of a file at the end of each mirror cycle, and its database role cannot delete. One job runs every minute and accounts for 997 of the last 1,000 runs. Timed on the node that runs the primary, with lines of the real size:

| Shape | Lines | Reconcile query |
| --- | --- | --- |
| One line per run, after 90 days | 130,000 | 0.23 s |
| One line per run, after one year | 525,000 | 0.8 s |
| Totals per period | 6,000 | 0.015 s |

## Decision

- **Finished runs and model requests reach the cluster as files through kaizen-ingest**, as a second mirror source named `hermes-telemetry`. The Prometheus path of 0012 stays for live health.
- **The source has its own token.** The gateway accepts the planning-log endpoints from either mirror source and stores, reconciles and times each under its own name. One source cannot write, vouch or record a success for the other, so a fault in telemetry never stops the planning mirror.
- **Three append-only files.** One line per run that did not complete, and one more if Hermes later changes that run's status. One line per 15 minutes with totals per job. One line per 15 minutes with totals per provider, model and outcome. Fifteen minutes is the finest an alert on this data can be.
- **What may leave the ProBook.** Job ids and job names. Status, times, durations, delivery outcome. A failure class and its owner, decided on the ProBook from the whole error. **One line of the error**, at most 200 characters, picked for meaning from text Hermes has already redacted, with URL logins, query strings and home folders removed. For model requests: provider, host, model, outcome, HTTP status, the class name of the error, retry count, duration and token counts.
- **What may not.** Prompts, replies, run output, session ids, cost. The record of a single model request carries the class name of an error and never its message. The one line of a failed run is the exception: when a model error is what ended the run, that line is the error's own message, as Hermes stored and redacted it.
- **Job names are data, not configuration.** They live in the database and in what reads it inside the cluster. No job name, job id or error line is written into this repository: tests, examples and dashboards here use made-up ones or read the names at query time.
- **The fact layer is views** (`004_telemetry.sql`), as in 0010's design: nothing stored, nothing to rebuild.

## Consequences

- The ProBook holds a third devata credential, after the planning-log token (0010) and the collector token (0012). It can append telemetry lines and nothing else.
- "Keep failures for 90 days" is met by never deleting: the gateway role cannot delete. The three files grow by about 200 lines a day together. Pruning, if ever wanted, is a migration run by the owner role.
- Failures are in the database within about six minutes: the exporter runs every minute, the mirror every five. Totals follow when their 15 minutes close.
- If the exporter is down for longer than the ledger holds (about 16 hours here), runs in between are lost. The periods affected say `complete: false`.
- The files on the ProBook cannot be rebuilt once sent. A rebuilt file holds other lines than the database stored, and the gateway role can neither change nor delete a line. Losing that folder means starting new file names.
- Totals are what was true when their period closed. Hermes can still settle a queued delivery and recover a run it had marked unknown. The first is counted as queued. The second stays counted once, as unknown, in the period that first saw it end: a totals line names the unknown runs it counted, and no later period counts them again. Its final status is its second line in the failures file.
- The totals have been compared only with the ledger they are made from. The independent check, against the run starts Prometheus already counts, is possible once the ProBook side runs.
- A new failure class or a changed rule applies to new failures. Old ones keep the class they were given, and their line, so they can be classified again in SQL.
- Hermes itself pings Discord once per failure incident for jobs that deliver. An alert built on this data has to add something to that ping.
- If a later Hermes exports run outcomes from its workers, the totals here and the series in Prometheus will describe the same runs. The failure lines and the provider totals have no counterpart there and stay.
- Not built by this decision: a Grafana reader role, a dashboard, and the alerts.
