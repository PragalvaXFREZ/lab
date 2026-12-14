# Proposal: Grafana pages that answer "is everything OK?"

Status: proposal, 14 December 2026. Nothing here is built. It is written to be read and argued with first.

![Mock of the new home page](grafana-redesign-home-mock.png)

The mock uses only panel features confirmed for Grafana 13.0.1 (see "How it is built"). States for DNS, the phone
feed and Hermes are the real ones from 14 December; the other values are examples.

## Why we have Grafana

One question: **is everything I run working, and if not, what, since when, and whose is it?** Everything on the
pages serves that question or sits behind a click.

Two readers must both be served:

- **Someone with no background** (the test: your grandfather). Reads one sentence and a list of things in words
  they already use. Never needs a metric name, a unit they do not know, or a colour they must guess.
- **A senior SRE reviewing the practice.** Finds the signals behind every word, the queries, the thresholds and
  who chose them, alerts that land on the panel they are about, and dashboards built from code.

They get the same pages. The plain layer is on top; the engineering layer is one click or one open row below. That is
progressive disclosure, not two products.

## What is wrong today

An audit of the three live dashboards (`devata-overview`, `hermes`, `hermes-runs`; 64 panels) found:

- **No click-through anywhere.** No panel has a data link and no dashboard has a variable, so every number is a
  dead end. You asked whether that was intended: it was never built, and Grafana can do it.
- **Colour has no stated meaning.** The home page is red right now because of two practice-namespace alerts that
  never reach Discord, while nothing of yours is down. Red on the home page and "Down" in Discord mean different
  things. Some timelines paint every state green.
- **The home page does not show the things the Discord messages name.** "Down: the home router", "Down: your public
  sites" and "Down: the lab machine X" all link to `devata-overview`, which shows none of them. The ProBook is not on
  `hermes`, which its message links to.
- **The text explains where numbers come from, not what they mean.** "Every value is content-free: states, counts,
  bounded classes and hashed job keys." "Percentage of Prometheus scrape targets currently up." True, and useless
  to a reader who wants to know whether something is wrong.
- **Missing areas:** home network, ProBook, Cloudflare tunnel, apps, storage, database, backups, certificates, and
  the phone feed have no panel anywhere.
- **Time is the browser's.** Hermes's day runs 05:00 to 04:59 Kathmandu time; Grafana's "today" is not that day.
- **A flag that misleads:** "Provider recorder: on/off" reads `recorded`, which is false for any hour with no model
  request, so a quiet hour looks like the recorder is off.

## Rules for every page

Each rule comes from the research (sources in the session record; the main ones are named).

1. **One sentence first.** Each page opens with a verdict in words: "Everything is working." or "Two things need a
   look." Rolled up from the states below it, like a status page's headline (Atlassian Statuspage, GitHub status).
2. **Things, in your words, grouped by where they live.** Home network, the lab, Hermes. Not "scrape targets" or
   "replicas" (GitHub status names components the way users think of them).
3. **Four states, each with a word and a shape, never colour alone** (WCAG 1.4.1):
   - `● Working`, grey. Nothing to do.
   - `▲ Needs a look`, orange `#E69F00`. Look today.
   - `■ Down`, red `#D55E00`. Something of yours does not work now.
   - `○ No news`, hollow. We have no data, so we do not know. It never looks healthy.
   Okabe-Ito colours, which stay distinct for colour-blind readers.
4. **Grey means fine.** Colour appears only when something needs you, so a calm page is a grey page
   ("calm technology"; Stephen Few on too much colour).
5. **The one-line explanation is always visible**, never only in the hover "i" (Nielsen Norman Group: essential
   information must not hide in tooltips). The hover holds the engineering detail.
6. **Panel titles are questions or plain names:** "Is the home internet working?", "Scheduled jobs today".
7. **Every coloured thing is clickable,** one level down, carrying the time range and the thing's id (Grafana data
   links). The last level hands over to the raw query in Explore.
8. **Symptoms on top, causes below.** "Is it working for me" first; CPU, memory, rates and drops in the engineers'
   row (Google SRE book: symptoms versus causes).
9. **History next to the present.** A 7-day strip per thing answers "has this happened before?" (GitHub status's
   daily bars).
10. **Units and sensible precision always:** "66 ms", "Up since 01:15 (15 h)", never "0.06612".
11. **Every threshold says why and who set it,** in the panel's hover: "Turns orange after 3 failed lookups in an
    hour. Chosen by Pragalva, 14 Dec, because one failure is normal noise."
12. **Kathmandu time on every page,** and Hermes pages use Hermes's 05:00 day.
13. **Writing:** under 20 words per line; no metric names, no colon-lists of raw values, no "content-free",
    "bounded", "opaque" or "aggregate" in the plain layer (GOV.UK: specialists need plain English too).

## The pages and what each click opens

```
Home: Is everything OK?  (uid devata-overview, stays the home page)
├── Home network        (new)   router · internet · lookups through the router · outside lookups
├── The lab             (new)   machines · apps · storage · database · backups · certificates · public sites
│   ├── One machine     (new, ?var-node=)
│   └── One app         (new, ?var-app=)
└── Hermes              (uid hermes, rebuilt)   ProBook · gateway · Discord · jobs · model calls · phone feed
    ├── Jobs            (uid hermes-runs, rebuilt)   every job, expected against actual, failures by owner
    │   └── One job     (new, ?var-job=<12-hex id>)  every run, its failures with their line, its model calls
    └── For engineers rows on every page → Explore with the query
```

- **Home.** The verdict, then the three groups exactly as in the mock: each thing with its state, one line, a 7-day
  strip, and a click to its area page with the thing selected. A legend for the four states at the bottom. A closed
  "For engineers" row with the cluster signals that are on the page today.
- **Home network.** The layers in the order they depend on each other, with the sentence "If the router is down,
  nothing below it can work". Each layer: state, since when, answer time, 7-day history.
- **The lab.** One block per kind of thing. Machines and apps are tables whose rows open their own page. Storage,
  database, backups, certificates and public sites each have a state line and a history strip.
- **Hermes.** Is it up, is it connected, did today's jobs run, are model calls failing, is the phone feed arriving.
- **Jobs.** The distinctive part (below). Failures grouped by owner, the one place job names appear.
- **One job, one machine, one app.** Everything about one thing, reached only by clicking it.

## What makes this ours

1. **One set of states behind everything.** A Prometheus recording rule per thing, `devata:thing_state`, with value
   0 working, 1 needs a look, 2 down, 3 no news, and labels `thing="the home router"`, `area`, `page`. The home
   page, the history strips, the area pages and the Discord "Down:/Back:" alerts all read it. The words in Discord
   and on the page are then the same words by construction, not by care. This also fixes a gap in lab #149:
   Prometheus' `ALERTS` series carries labels, not annotations, so the `plain` words are not queryable today.
2. **Expected against actual for scheduled jobs.** One row per job, one cell per hour: ran, failed, missed, or
   *should have run and did not*. Ordinary dashboards graph what happened, so a job that never ran leaves no mark;
   this grid makes absence visible. It needs each job's schedule exported (it lives on the ProBook today).
3. **Every Discord message opens the exact thing.** "Down: the lab machine talos-frez-vm" links to the one-machine
   page with that machine selected, not to the home page.
4. **Every colour carries its reason.** Hover any orange or red: the rule, the threshold, who chose it and when.
   The reader gets a reason; the reviewer gets an audit trail.

## How it is built

Research on Grafana 13.0.1 (the running version), checked against its source:

- **Classic dashboard JSON** in ConfigMaps, as today. The new v2 layouts (tabs, auto grid, show/hide) do provision
  from files, but 13.0.1 throws on a non-grid v2 home page and they have open bugs until 13.0.2. Not used for now.
- **Clicks:** data links on stat, table, state timeline and status history panels, built like
  `/d/<page>?var-job=${__data.fields["job"]}&${__url_time_range}`. A stat with one link opens it on click.
- **State words** from value mappings (fixed text and colour per state). Dynamic phrases such as "since 14:05" come
  from the query: PostgreSQL returns them as text; for Prometheus, the "since" comes from a second query.
- **Explanations:** a text panel at the top of each group holds the always-visible line (inline styles are allowed;
  `<style>` and scripts are stripped). Hover descriptions hold the engineering detail.
- **No new plugins, no `disable_sanitize_html`, no ad hoc filters on PostgreSQL** (Grafana does not support them).
- **Generated, not hand-written.** A small generator in this repo writes the dashboard JSON from one list of things,
  so every page uses the same states, colours and links. A check in CI fails a dashboard where a panel has no
  description, no unit, or a colour with no stated reason. (Grafana's maturity model, "high"; GitLab and Wikimedia
  generate theirs.)

### Constraints it keeps

- The uids `devata-overview`, `hermes` and `hermes-runs` stay: alerts, the vault and the home-page setting point at
  them.
- Job names never in this repository, which is public. Links carry the 12-hex job id; names are looked up at query
  time inside the cluster.
- The Grafana PostgreSQL role sees six views. A new view (for example jobs per day, or job schedules) needs a new
  migration and an entry in `READER_VIEWS`.

### To test before relying on it

1. Whether `${__data.fields["job"]}` resolves on a stat panel that reduces its values. The one-job page links rely on
   it; a table is the fallback.
2. Whether a query variable accepts a URL value that is not among its options. If not, the detail pages use a text
   box variable.
3. Seeing a page before merge: UI edits are off and nobody can sign in from automation. Either a local Grafana
   13.0.1 on the Mac that reads this repo's dashboards, or the signed-in Chrome.

## SRE layer

- **Signals:** the four golden signals for the gateway and kaizen-ingest, USE for the machines, in "For engineers"
  rows.
- **Three service levels:** Hermes scheduled jobs (share of runs that completed, leaving out runs missed while Hermes
  was off), home internet reachability, and the cluster API. Each shows the budget left this month. Burn-rate alerts
  later, once there is a month of history.
- **Alerts link to panels:** the `dashboard` annotation becomes a deep link with the thing selected.
- **Runbooks:** none exist; not part of this proposal.

## Order of work

1. **States and home page.** The recording rules for every thing on the home page, the new home page, the Home
   network page. Re-point lab #149's links at the pages that show the thing.
2. **Hermes and jobs.** Rebuilt Hermes page, Jobs page, One job page; a PostgreSQL view per job and day; fix the
   recorder flag so "quiet" and "off" differ; export job schedules for the expected-against-actual grid.
3. **The lab.** The Lab page, One machine, One app; the service levels; the generator and its CI check.

Each step is its own pull request and is checked against the live page in the signed-in Chrome before the next.

## Found while researching, not fixed

- **Outside DNS is blocked from the house** since 13 December: from the ProBook, lookups to 8.8.8.8 and 1.1.1.1 time
  out over UDP and TCP while ping to both works. The router's own DNS drops out at times (Hermes logged
  name-resolution failures at 11:16 and 15:58 on 14 Dec). No alert covers outside DNS, and while it fails,
  `ClusterDNSFailing` cannot fire.
- **The phone feed** into kaizen-ingest last succeeded about 10 days ago. No alert or panel covers it.

## Questions for you

1. Is the home-page list right? Anything you use that is missing, or anything you would never look at?
2. The four state words: Working, Needs a look, Down, No news. Do they read right to you?
3. Grafana's look itself (its font, dark grey) stays; only what we put on it changes. Is that enough, or do you want
   to try one of Grafana 13's built-in themes as well?
4. The order of work: start with the home page and home network?
