#!/usr/bin/env python3
"""Writes the Grafana home page and the Home network page from one list of things.

Each thing has one state expression with four values: 0 working, 1 needs a look, 2 down, 3 no news.
Prometheus records it every minute as devata:thing_state{thing, area}, and the state word, the 7-day strip
and the top line all read that series, so they cannot disagree and a page load costs one cheap query per panel.

    python3 tools/grafana/generate.py           write the ConfigMaps
    python3 tools/grafana/generate.py --check   fail if they are not what this script writes
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "kubernetes/infra/observability/kps/resources"

PROM = {"type": "prometheus", "uid": "prometheus"}
PG = {"type": "grafana-postgresql-datasource", "uid": "kaizen-postgres"}

WORKING, LOOK, DOWN, NO_NEWS = "#8FCB9B", "#E69F00", "#F07B3F", "#8E8E9E"
STATES = [
    (0, "● Working", WORKING, "#4E7A57"),
    (1, "▲ Needs a look", LOOK, LOOK),
    (2, "■ Down", DOWN, "#D55E00"),
    (3, "○ No news", NO_NEWS, "#2C2F36"),
]


RUN_ERRORS = "/d/hermes-runs?viewPanel=11&from=now-24h&to=now"
MODEL_ERRORS = "/d/hermes-runs?viewPanel=17&from=now-24h&to=now"


def mappings(strip=False):
    return [{"type": "value", "options": {str(v): {"text": text, "color": fill if strip else color, "index": v}}}
            for v, text, color, fill in STATES]


def state(down, look, no_news=None):
    """One sample, 0 to 3. Each argument is an expression that gives one unlabelled sample, 0 or 1."""
    s = f"clamp_max(2 * ({down}) + ({look}), 2)"
    if no_news:
        s = f"({s}) * (1 - ({no_news})) + 3 * ({no_news})"
    return f"({s}) or on() vector(3)"


def probe(job, look_below=0.9):
    """Down: no answer for 5 minutes. Needs a look: under 90% answered in the last hour."""
    return state(f'max(avg_over_time(probe_success{{job="{job}"}}[5m])) == bool 0',
                 f'max(avg_over_time(probe_success{{job="{job}"}}[1h])) < bool {look_below}')


def age(source):
    return f'time() - max(kaizen_ingest_last_success_timestamp_seconds{{source="{source}"}})'


# Copies of the database that answered in the last 5 minutes.
COPIES = '(count(max_over_time(cnpg_collector_up{namespace="postgres",cluster="postgres"}[5m]) == 1) or vector(0))'

DAY = ("(date_trunc('day', (now() at time zone 'Asia/Kathmandu') - interval '5 hours') + interval '5 hours')"
       " at time zone 'Asia/Kathmandu'")

JOBS = f"""with t as (
  select coalesce(sum(runs), 0) as runs, coalesce(sum(completed), 0) as ok
  from fact.run_total where period_start >= {DAY}),
recent as (select coalesce(sum(runs - completed), 0) as bad from fact.run_total
           where period_start >= now() - interval '3 hours'),
last as (select max(period_end) as at from fact.run_period)
select case when (select at from last) is null or (select at from last) < now() - interval '1 hour' then 3
            when (select bad from recent) > 0 then 1 else 0 end as state,
       format('%s of %s completed', ok, runs) as detail
from t"""

CALLS = f"""with t as (
  select coalesce(sum(requests) filter (where ok), 0) as good, coalesce(sum(requests) filter (where not ok), 0) as bad
  from fact.provider_total where period_start >= {DAY}),
last as (select period_end, recorded from fact.provider_period order by period_start desc limit 1)
select case when (select period_end from last) is null or (select period_end from last) < now() - interval '1 hour'
                 or not (select recorded from last) then 3
            when bad > 0 and good = 0 then 2
            when bad > 0 then 1 else 0 end as state,
       format('%s failed of %s', bad, good + bad) as detail
from t"""

NETWORK = "/d/devata-network?${__url_time_range}"
DEVATA = "/d/devata-lab?${__url_time_range}"
HERMES = "/d/devata-hermes?${__url_time_range}"

# Each thing: name, area, state expression, detail (expression, unit), link, and why its thresholds are what they are.
THINGS = [
    dict(area="Home network", name="Router", state=probe("home-router"),
         detail=('max(probe_duration_seconds{job="home-router"}) * 1000', "ms"), link=NETWORK,
         why="Down: no ping answer for 5 minutes. Needs a look: under 90% answered in the last hour."),
    dict(area="Home network", name="Internet", state=probe("internet"),
         detail=('min(probe_duration_seconds{job="internet"}) * 1000', "ms"), link=NETWORK,
         why="Pings 1.1.1.1 and 8.8.8.8. Down: neither answered for 5 minutes."),
    dict(area="Home network", name="Name lookups",
         state=state('min(max by (job) (avg_over_time(probe_success{job=~"dns-router|dns-cluster"}[5m]))) == bool 0',
                     'min(max by (job) (avg_over_time(probe_success{job=~"dns-router|dns-cluster"}[1h]))) < bool 0.9'),
         detail=('max(probe_duration_seconds{job="dns-router"}) * 1000', "ms"), link=NETWORK,
         why="The router's DNS and the lab's DNS, the worse of the two. Outside DNS is blocked by the ISP and is not counted."),
    dict(area="Devata", name="Machines",
         state=state('sum(1 - max_over_time(kube_node_status_condition{condition="Ready",status="true"}[5m])) > bool 0',
                     'sum(1 - min_over_time(kube_node_status_condition{condition="Ready",status="true"}[1h])) > bool 0'),
         detail=('sum(kube_node_status_condition{condition="Ready",status="true"})', "suffix: ready"), link=DEVATA,
         why="Down: a machine not Ready for 5 minutes. Needs a look: a machine was not Ready in the last hour."),
    dict(area="Devata", name="Apps",
         state=state('(sum(argocd_app_info{health_status=~"Degraded|Missing"}) or vector(0)) > bool 0',
                     '(sum(argocd_app_info{health_status!~"Healthy|Degraded|Missing"}) or vector(0)) > bool 0'),
         detail=('count(argocd_app_info{health_status="Healthy"})', "suffix: healthy"), link=DEVATA,
         why="Argo CD health. Down: an app is Degraded or Missing. Needs a look: an app is Progressing, Suspended or Unknown."),
    dict(area="Devata", name="Storage and backups",
         state=state('(max(longhorn_volume_robustness{state="faulted"}) or vector(0)) == bool 1',
                     '((max(longhorn_volume_robustness{state="degraded"}) or vector(0))'
                     ' + (sum(increase(velero_backup_failure_total[24h])) or vector(0))'
                     ' + ((time() - max(kube_cronjob_status_last_successful_time{namespace="postgres",cronjob="postgres-backup"})) > bool 93600)) > bool 0'),
         detail=('time() - max(kube_cronjob_status_last_successful_time{namespace="postgres",cronjob="postgres-backup"})',
                 "dtdurations"), link=DEVATA,
         why="Down: a Longhorn volume is faulted. Needs a look: a degraded volume, a failed Velero backup today,"
             " or a database backup older than 26 hours. The detail is the age of the last database backup."),
    dict(area="Devata", name="Database",
         state=state(f'{COPIES} < bool 1', f'{COPIES} < bool 2'),
         detail=(COPIES, "suffix:  of 2 up"),
         link=DEVATA, why="CloudNativePG, over the last 5 minutes so one missed scrape does not count."
                        " Down: no copy answers. Needs a look: one of the two copies is missing."),
    dict(area="Devata", name="Public sites",
         state=state('(sum(cloudflared_tunnel_ha_connections{namespace="cloudflare-tunnel"}) or vector(0)) < bool 1',
                     '(min(kube_deployment_status_replicas_available{namespace="cloudflare-tunnel",deployment="cloudflared"}) or vector(0)) < bool 2'),
         detail=('sum(cloudflared_tunnel_ha_connections{namespace="cloudflare-tunnel"})', "suffix: tunnel links"),
         link=DEVATA, why="The Cloudflare tunnel. Down: no connection to Cloudflare. Needs a look: fewer than 2 cloudflared pods."),
    dict(area="Hermes", name="Hermes", area_page=False,
         state=state('clamp_max((1 - max(hermes_gateway_up)) + (1 - min(hermes_platform_up)), 1)',
                     '(max(hermes_platform_degraded) + (max(hermes_cron_jobs_overdue) > bool 0)'
                     ' + (max(hermes_cron_scheduler_heartbeat_age_seconds) > bool 300)) > bool 0'),
         detail=('max(hermes_cron_jobs_enabled)', "suffix: jobs on"), link=HERMES,
         why="Down: the gateway or a chat platform is down. Needs a look: a platform is degraded, a job is overdue,"
             " or the scheduler has not ticked for 5 minutes. No news: Hermes has sent nothing."),
    dict(area="Hermes", name="Gateway", home=False,
         state=state('1 - max(hermes_gateway_up)',
                     '(max(hermes_gateway_memory_pressure{hermes_memory_pressure!~"ok|unknown"}) or vector(0)) > bool 0'),
         detail=('max(hermes_gateway_active_agents)', "suffix:  active"), link=HERMES,
         why="The Hermes process on the ProBook. Down: it reports itself not running. Needs a look: memory pressure."
             " The detail is how many conversations it is working on."),
    dict(area="Hermes", name="Chat platforms", home=False,
         state=state('((count(hermes_platform_up == 0) or vector(0)) > bool 0) and on() count(hermes_platform_up)',
                     '(sum(hermes_platform_degraded) or vector(0)) > bool 0'),
         detail=('count(hermes_platform_up == 1)', "suffix:  connected"), link=HERMES,
         why="Discord and the webhook. Down: one is disconnected. Needs a look: one reports itself degraded."),
    dict(area="Hermes", name="Scheduler", home=False,
         state=state('max(hermes_cron_scheduler_heartbeat_age_seconds) > bool 900',
                     '((max(hermes_cron_jobs_overdue) > bool 0) + (max(hermes_cron_scheduler_heartbeat_age_seconds) > bool 300)) > bool 0'),
         detail=('max(hermes_cron_jobs_enabled)', "suffix:  jobs on"), link=HERMES,
         why="The clock that starts Hermes's jobs. Down: no tick for 15 minutes. Needs a look: a job is overdue,"
             " or no tick for 5 minutes."),
    dict(area="Hermes", name="ProBook", state=probe("probook"),
         detail=('max(probe_duration_seconds{job="probook"}) * 1000', "ms"), link=HERMES,
         why="The laptop Hermes runs on, pinged over Tailscale."),
    dict(area="Hermes", name="Jobs today", sql=JOBS, link=RUN_ERRORS,
         why="Hermes's day starts at 05:00; the count is for today. Needs a look: a run did not complete in the last 3 hours."
             " No news: no run totals for an hour."),
    dict(area="Hermes", name="Model calls", sql=CALLS, link=MODEL_ERRORS,
         why="Needs a look: a model call failed today. Down: every call today failed. No news: the recorder was off or silent for an hour."),
    dict(area="Hermes", name="Reporting",
         state=state(f'(({age("hermes-telemetry")}) > bool 1800) + (({age("hermes-log")}) > bool 1200) > bool 0',
                     f'(({age("hermes-telemetry")}) > bool 900) + (({age("hermes-log")}) > bool 600) > bool 0'),
         detail=(age("hermes-telemetry"), "dtdurations"), link=HERMES,
         why="The copy of Hermes's run results and logs into the lab. Down: 30 minutes without a reconciled cycle,"
             " the same as the Discord alert. The detail is the age of the newest run result."),
    dict(area="Hermes", name="Phone feed",
         state=state("vector(0)", "vector(0)", no_news=f'({age("phone")}) > bool 129600'),
         detail=(age("phone"), "dtdurations"), link=HERMES,
         why="Data from the iPhone Shortcut. No news after 36 hours without a delivery."),
]

AREAS = ["Home network", "Devata", "Hermes"]
ROW = 1  # grid units per thing


class Panels:
    def __init__(self):
        self.items, self.y, self.next_id = [], 0, 1

    def add(self, panel, x, w, h, advance=False):
        panel.update(id=self.next_id, gridPos={"x": x, "y": self.y, "w": w, "h": h})
        self.next_id += 1
        self.items.append(panel)
        if advance:
            self.y += h
        return panel


RECORD = "devata:thing_state"
RAW = False  # True writes the state expressions inline, for a Prometheus that has no recorded series yet.


def recorded(thing):
    return thing["state"] if RAW else f'{RECORD}{{thing="{thing["name"]}"}}'


def strip_expr(thing):
    """The worst state in each step. No news (3) counts only when nothing else was recorded in the step,
    and a step with nothing recorded at all is no news too, so the strip never has gaps."""
    if RAW:
        return thing["state"]
    sel = recorded(thing)
    return (f"max(max_over_time(({sel} != 3)[$__interval:1m])) or max(max_over_time({sel}[$__interval]))"
            " or vector(3)")


def target(thing, instant=True, ref="A"):
    if "sql" in thing:
        return {"datasource": PG, "refId": ref, "format": "table", "rawQuery": True, "editorMode": "code",
                "rawSql": thing["sql"]}
    return {"datasource": PROM, "refId": ref, "expr": recorded(thing) if instant else strip_expr(thing),
            "legendFormat": thing["name"], "instant": instant, "range": not instant}


def links(thing):
    return [{"title": f"Open {thing['name']}", "url": thing["link"]}] if thing.get("link") else []


def state_panel(thing):
    return {
        "type": "stat", "title": "", "transparent": True, "description": thing["why"],
        "datasource": PG if "sql" in thing else PROM, "targets": [target(thing)],
        "fieldConfig": {"defaults": {"displayName": thing["name"], "mappings": mappings(), "links": links(thing),
                                     "color": {"mode": "fixed", "fixedColor": NO_NEWS}, "noValue": "○ No news"},
                        "overrides": []},
        # The SQL's detail column is text, so the state is the only number a stat panel picks up.
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "",
                                      "values": False},
                    "textMode": "value_and_name", "colorMode": "value", "graphMode": "none", "justifyMode": "auto",
                    "orientation": "horizontal", "wideLayout": True, "showPercentChange": False,
                    "text": {"titleSize": 15, "valueSize": 15}},
    }


def detail_panel(thing):
    if "sql" in thing:
        t, fields, unit = target(thing), "/^detail$/", None
    else:
        expr, unit = thing["detail"]
        t, fields = {"datasource": PROM, "refId": "A", "expr": expr, "instant": True, "range": False}, ""
    defaults = {"color": {"mode": "fixed", "fixedColor": "#9A9AAA"}, "noValue": " ", "decimals": 0, "links": links(thing)}
    if unit:
        defaults["unit"] = unit
    return {
        "type": "stat", "title": "", "transparent": True, "datasource": t["datasource"], "targets": [t],
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": fields, "values": False},
                    "textMode": "value", "colorMode": "value", "graphMode": "none", "justifyMode": "auto",
                    "orientation": "horizontal", "text": {"valueSize": 14}},
    }


def strip_panel(thing):
    if "sql" in thing:
        return None
    t = target(thing, instant=False)
    t["interval"] = "1h"
    return {
        "type": "state-timeline", "title": "", "transparent": True, "datasource": PROM, "targets": [t],
        "interval": "1h", "maxDataPoints": 200,
        "fieldConfig": {"defaults": {"displayName": " ", "mappings": mappings(strip=True), "links": links(thing),
                                     "color": {"mode": "fixed", "fixedColor": "#2C2F36"},
                                     "custom": {"fillOpacity": 90, "lineWidth": 0, "axisPlacement": "hidden",
                                                "hideFrom": {"legend": True}}},
                        "overrides": []},
        "options": {"showValue": "never", "mergeValues": True, "rowHeight": 0.75, "alignValue": "left",
                    "legend": {"showLegend": False}, "tooltip": {"mode": "single"}},
    }


MIXED = {"type": "datasource", "uid": "-- Mixed --"}


# The top line sorts by how bad a state is, not by its number: down, then needs a look, then no news.
RANK = {2: 3, 1: 2, 3: 1, 0: 0}
NAMED = 5  # Prometheus things named at most; past that the line says how many more the rows hold.
MORE = "In the rows below"


def problems(p, things, show_all=False):
    """The top line: what is not working, by name, worst first. Nothing to list reads as all working."""
    keep = ">= 0" if show_all else "> 0"
    if RAW:
        every = " or ".join(f'label_replace({t["state"]}, "thing", "{t["name"]}", "", "")' for t in things if "state" in t)
    else:
        every = f'{RECORD}{{thing=~"{"|".join(t["name"] for t in things if "state" in t)}"}}'
    rank = " + ".join(f"{r} * (({every}) == bool {v})" for v, r in RANK.items() if r)
    targets = [{"datasource": PROM, "refId": "A", "expr": f"sort_desc(topk({NAMED}, ({rank}) {keep}))",
                "instant": True, "range": False, "legendFormat": "{{thing}}"},
               {"datasource": PROM, "refId": "M", "expr": f"count(({rank}) {keep}) - {NAMED} > 0",
                "instant": True, "range": False, "legendFormat": MORE}]
    case = " ".join(f"when {v} then {r}" for v, r in RANK.items())
    for i, t in enumerate(x for x in things if "sql" in x):
        # One numeric column named after the thing, and a row only when it is not working.
        sql = f'select case state {case} end as "{t["name"]}" from ({t["sql"]}) s where state {keep}'
        targets.append({"datasource": PG, "refId": chr(66 + i), "format": "table", "rawQuery": True,
                        "editorMode": "code", "rawSql": sql})
    ranked = [{"type": "value", "options": {str(RANK[v]): {"text": text, "color": color, "index": v}}}
              for v, text, color, _ in STATES]
    p.add({"type": "stat", "title": "", "transparent": True, "datasource": MIXED, "targets": targets,
           "description": f"What is not working, worst first. Past {NAMED}, the rest are counted, not named.",
           "fieldConfig": {"defaults": {"mappings": ranked, "noValue": "● Everything is working",
                                        "color": {"mode": "fixed", "fixedColor": WORKING}},
                           "overrides": [field(t["name"], links=links(t)) for t in things if links(t)] + [{"matcher": {"id": "byName", "options": MORE}, "properties": [
                               {"id": "mappings", "value": []}, {"id": "unit", "value": "suffix:  more"},
                               {"id": "color", "value": {"mode": "fixed", "fixedColor": NO_NEWS}}]}]},
           "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                       "textMode": "value_and_name", "colorMode": "value", "graphMode": "none",
                       "justifyMode": "center", "orientation": "vertical", "wideLayout": True,
                       "text": {"titleSize": 16, "valueSize": 16}}},
          0, 24, 2, advance=True)


def thing_rows(p, things, strip=True):
    for t in things:
        p.add(state_panel(t), 0, 9, ROW)
        p.add(detail_panel(t), 9, 5, ROW)
        s = strip_panel(t) if strip else None
        # A blank panel holds the place of a missing strip; Grafana would pull the next row's strip up into it.
        p.add(s or {"type": "text", "title": "", "transparent": True, "options": {"mode": "markdown", "content": ""}},
              14, 10, ROW)
        p.y += ROW


def advanced_row(p, panels):
    row = {"type": "row", "title": "Advanced", "collapsed": True, "panels": []}
    p.add(row, 0, 24, 1, advance=True)
    y = p.y
    for i, panel in enumerate(panels):
        panel.update(id=p.next_id, gridPos={"x": (i % 2) * 12, "y": y + (i // 2) * 8, "w": 12, "h": 8})
        p.next_id += 1
        row["panels"].append(panel)


def timeseries(title, expr, legend, unit, desc, log=False):
    custom = {"lineWidth": 1, "fillOpacity": 0}
    if log:
        custom["scaleDistribution"] = {"type": "log", "log": 10}
    return {"type": "timeseries", "title": title, "description": desc, "datasource": PROM,
            "targets": [{"datasource": PROM, "refId": "A", "expr": expr, "legendFormat": legend}],
            "fieldConfig": {"defaults": {"unit": unit, "custom": custom}, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}}


def dashboard(uid, title, description, panels, links_=None):
    return {"uid": uid, "title": title, "description": description, "editable": False, "graphTooltip": 1,
            "timezone": "Asia/Kathmandu", "refresh": "1m", "schemaVersion": 41, "tags": ["devata", "generated"],
            "time": {"from": "now-7d", "to": "now"}, "timepicker": {}, "templating": {"list": []},
            "annotations": {"list": []}, "links": links_ or [], "panels": panels}


def on_home(area=None):
    return [t for t in THINGS if t.get("home", True) and area in (None, t["area"])]


def on_area_page(area):
    return [t for t in THINGS if t.get("area_page", True) and t["area"] == area]


def home(show_all=False):
    p = Panels()
    problems(p, on_home(), show_all)
    for area in AREAS:
        p.add({"type": "row", "title": area, "collapsed": False, "panels": []}, 0, 24, 1, advance=True)
        thing_rows(p, on_home(area))
    advanced_row(p, [
        timeseries("Probe answer time", 'probe_duration_seconds{job!="dns-public"}', "{{job}} {{instance}}", "s",
                   "blackbox-exporter probes, every 30 seconds. Log scale. Outside DNS is left out: the ISP blocks it,"
                   " so it only ever times out.", log=True),
        timeseries("Scrape targets up", "sum by (job) (up)", "{{job}}", "short", "Prometheus targets per job."),
        {"type": "alertlist", "title": "Firing alerts", "description": "Grafana's view of Prometheus alerts.",
         "options": {"alertListOptions": {}, "showOptions": "current", "maxItems": 20, "sortOrder": 1,
                     "dashboardAlerts": False, "alertName": "", "stateFilter": {"firing": True, "pending": True}}},
        timeseries("Machine CPU", 'sum by (node) (rate(node_cpu_seconds_total{mode!="idle"}[5m])'
                   ' * on (instance) group_left (node) label_replace(kube_node_info, "instance", "$1:9100", "internal_ip", "(.*)"))',
                   "{{node}}", "short", "CPU cores in use per machine."),
    ])
    return dashboard("devata-overview", "Is everything OK?",
                     "Generated by tools/grafana/generate.py. Hover a state for what makes it orange or red.",
                     p.items)


def network():
    p = Panels()
    p.add({"type": "text", "title": "", "transparent": True,
           "options": {"mode": "markdown", "content": "If the router is down, nothing below it can work."}},
          0, 24, 2, advance=True)
    layers = [t for t in THINGS if t["area"] == "Home network"]
    thing_rows(p, layers)
    p.add({"type": "stat", "title": "", "transparent": True, "datasource": PROM,
           "description": "1.1.1.1 and 8.8.8.8 on port 53. The ISP blocks outside DNS for the whole house, so this is a record of that, not a fault.",
           "targets": [{"datasource": PROM, "refId": "A", "expr": 'max(probe_success{job="dns-public"})',
                        "instant": True, "range": False}],
           "fieldConfig": {"defaults": {"displayName": "Outside DNS", "color": {"mode": "fixed", "fixedColor": NO_NEWS},
                                        "mappings": [{"type": "value", "options": {
                                            "0": {"text": "Blocked by the ISP", "color": NO_NEWS, "index": 0},
                                            "1": {"text": "Answering", "color": WORKING, "index": 1}}}]},
                           "overrides": []},
           "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                       "textMode": "value_and_name", "colorMode": "value", "graphMode": "none",
                       "justifyMode": "auto", "orientation": "horizontal", "text": {"titleSize": 15, "valueSize": 15}}},
          0, 9, 2, advance=True)
    p.add({"type": "row", "title": "Answer time", "collapsed": False, "panels": []}, 0, 24, 1, advance=True)
    p.add(timeseries("Router and internet", 'probe_duration_seconds{job=~"home-router|internet"}',
                     "{{job}} {{instance}}", "s", "Ping round trip. Log scale, so one slow answer does not flatten the rest.",
                     log=True), 0, 12, 8)
    p.add(timeseries("Name lookups", 'probe_duration_seconds{job=~"dns-router|dns-cluster"}',
                     "{{job}}", "s", "Time to answer a lookup of github.com. Log scale.", log=True), 12, 12, 8, advance=True)
    return dashboard("devata-network", "Home network", "Generated by tools/grafana/generate.py.", p.items, BACK)


def sql(query, fmt="table", ref="A"):
    return {"datasource": PG, "refId": ref, "format": fmt, "rawQuery": True, "editorMode": "code", "rawSql": query}


def prom_table(expr, ref):
    return {"datasource": PROM, "refId": ref, "expr": expr, "instant": True, "range": False, "format": "table"}


def table(title, desc, targets, overrides=(), transformations=(), sort=None):
    return {"type": "table", "title": title, "description": desc,
            "datasource": MIXED if len({t["datasource"]["uid"] for t in targets}) > 1 else targets[0]["datasource"],
            "targets": list(targets), "transformations": list(transformations),
            "fieldConfig": {"defaults": {"custom": {"align": "auto", "cellOptions": {"type": "color-text"}},
                                         "color": {"mode": "thresholds"},
                                         "thresholds": {"mode": "absolute", "steps": [{"color": "text", "value": None}]}},
                            "overrides": list(overrides)},
            "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False},
                        "sortBy": [sort] if sort else []}}


def field(name, **props):
    """An override for one column: unit, decimals, mappings, or a warn level that turns the cell orange."""
    out = []
    for key, value in props.items():
        if key == "warn":
            out.append({"id": "thresholds", "value": {"mode": "absolute", "steps": [
                {"color": "text", "value": None}, {"color": LOOK, "value": value}]}})
        else:
            out.append({"id": {"mappings": "mappings", "unit": "unit", "decimals": "decimals",
                               "width": "custom.width", "links": "links", "hidden": "custom.hidden"}[key], "value": value})
    return {"matcher": {"id": "byName", "options": name}, "properties": out}


def section(p, title):
    p.add({"type": "row", "title": title, "collapsed": False, "panels": []}, 0, 24, 1, advance=True)


# Kubernetes node names for node-exporter series, joined on the machine's IP.
NODE_OF = 'label_replace(kube_node_info, "instance", "$1:9100", "internal_ip", "(.*)")'


def per_node(metric):
    return f"max by (node) ({metric} * on (instance) group_left (node) {NODE_OF})"


def devata_page():
    p = Panels()
    things = on_area_page("Devata")
    problems(p, things)
    thing_rows(p, things)
    section(p, "Machines")
    ready = [{"type": "value", "options": {"1": {"text": "● Ready", "color": WORKING, "index": 0},
                                           "0": {"text": "■ Not ready", "color": DOWN, "index": 1}}}]
    p.add(table("", "Now. Disk is the /var partition, where Talos keeps containers and volumes.", [
        prom_table('max by (node) (kube_node_status_condition{condition="Ready",status="true"})', "A"),
        prom_table(f'100 * (1 - avg by (node) (rate(node_cpu_seconds_total{{mode="idle"}}[5m])'
                   f' * on (instance) group_left (node) {NODE_OF}))', "B"),
        prom_table(f'100 * (1 - {per_node("node_memory_MemAvailable_bytes")} / {per_node("node_memory_MemTotal_bytes")})', "C"),
        prom_table(f'100 * (1 - {per_node("node_filesystem_avail_bytes{mountpoint=\"/var\"}")}'
                   f' / {per_node("node_filesystem_size_bytes{mountpoint=\"/var\"}")})', "D"),
        prom_table(per_node("node_hwmon_temp_celsius"), "E"),
    ], overrides=[
        field("Ready", mappings=ready), field("CPU", unit="percent", decimals=0, warn=80),
        field("Memory", unit="percent", decimals=0, warn=85), field("Disk", unit="percent", decimals=0, warn=80),
        field("Hottest sensor", unit="celsius", decimals=0, warn=80),
    ], transformations=[
        {"id": "merge", "options": {}},
        {"id": "organize", "options": {"excludeByName": {"Time": True},
                                       "renameByName": {"node": "Machine", "Value #A": "Ready", "Value #B": "CPU",
                                                        "Value #C": "Memory", "Value #D": "Disk",
                                                        "Value #E": "Hottest sensor"}}},
    ]), 0, 24, 5, advance=True)
    section(p, "Apps")
    health = [{"type": "value", "options": {"Healthy": {"text": "● Healthy", "color": WORKING, "index": 0}}},
              {"type": "regex", "options": {"pattern": "Degraded|Missing",
                                            "result": {"text": "■ $0", "color": DOWN, "index": 1}}},
              {"type": "regex", "options": {"pattern": "(.+)", "result": {"text": "▲ $1", "color": LOOK, "index": 2}}}]
    sync = [{"type": "value", "options": {"Synced": {"text": "Synced", "color": "text", "index": 0}}},
            {"type": "regex", "options": {"pattern": "(.+)", "result": {"text": "$1", "color": LOOK, "index": 1}}}]
    p.add(table("", "Argo CD's view of every app it deploys from the lab repo. Not healthy first.", [
        # The value ranks the row: 2 degraded or missing, 1 anything else not healthy, 0 healthy.
        prom_table('max by (name, health_status, sync_status) ('
                   '2 * argocd_app_info{health_status=~"Degraded|Missing"}'
                   ' or argocd_app_info{health_status!~"Healthy|Degraded|Missing"}'
                   ' or 0 * argocd_app_info{health_status="Healthy"})', "A"),
    ], overrides=[field("Health", mappings=health), field("In step with git", mappings=sync)], transformations=[
        {"id": "sortBy", "options": {"sort": [{"field": "Value", "desc": True}]}},
        {"id": "organize", "options": {"excludeByName": {"Time": True, "Value": True},
                                       "indexByName": {"name": 0, "health_status": 1, "sync_status": 2},
                                       "renameByName": {"name": "App", "health_status": "Health",
                                                        "sync_status": "In step with git"}}},
    ]), 0, 24, 9, advance=True)
    advanced_row(p, [
        timeseries("Machine CPU", f'sum by (node) (rate(node_cpu_seconds_total{{mode!="idle"}}[5m])'
                   f' * on (instance) group_left (node) {NODE_OF})', "{{node}}", "short", "CPU cores in use per machine."),
        timeseries("Machine memory", f'100 * (1 - {per_node("node_memory_MemAvailable_bytes")}'
                   f' / {per_node("node_memory_MemTotal_bytes")})', "{{node}}", "percent", "Memory in use per machine."),
        timeseries("Disk busy", f'max by (node) (rate(node_disk_io_time_seconds_total[5m])'
                   f' * on (instance) group_left (node) {NODE_OF})', "{{node}}", "percentunit",
                   "Share of time the busiest disk on each machine was working. Near 100% means queries and writes wait."),
        timeseries("Pods restarting", "sum by (namespace) (increase(kube_pod_container_status_restarts_total[1h])) > 0",
                   "{{namespace}}", "short", "Container restarts per namespace in the last hour."),
    ])
    return dashboard("devata-lab", "Devata", "Generated by tools/grafana/generate.py.", p.items, BACK)


JOB = "coalesce(nullif(job_name, ''), job)"


def hermes_page():
    p = Panels()
    things = on_area_page("Hermes")
    problems(p, things)
    thing_rows(p, things)

    section(p, "Jobs")
    done = [{"type": "value", "options": {"0": {"text": "All completed", "color": "#4E7A57", "index": 0},
                                          "1": {"text": "One or more did not complete", "color": LOOK, "index": 1}}}]
    p.add({"type": "state-timeline", "title": "", "transparent": True, "datasource": PG,
           "description": "One line per job, one block per hour with runs. Orange: a run in that hour did not complete.",
           "targets": [sql(f"""select date_trunc('hour', period_start) as time, {JOB} as metric,
       case when sum(runs - completed) > 0 then 1 else 0 end as value
from fact.run_total
where $__timeFilter(period_start) and runs > 0
group by 1, 2
order by 1""", fmt="time_series")],
           "fieldConfig": {"defaults": {"mappings": done, "color": {"mode": "fixed", "fixedColor": "#2C2F36"},
                                        "custom": {"fillOpacity": 90, "lineWidth": 0}}, "overrides": []},
           "options": {"showValue": "never", "mergeValues": True, "rowHeight": 0.8, "alignValue": "left",
                       "legend": {"showLegend": False}, "tooltip": {"mode": "single"}}}, 0, 24, 8, advance=True)
    p.add(table("Today", "Since 05:00 Kathmandu time, Hermes's day.", [sql(f"""select {JOB} as "Job",
       md5({JOB}) as "Job key",
       sum(runs) as "Runs",
       sum(runs - completed) as "Did not complete",
       max(period_end) filter (where runs > 0) as "Last run",
       max(longest_ms) / 1000.0 as "Longest"
from fact.run_total
where period_start >= {DAY}
group by 1, 2
order by 4 desc, 3 desc""")], overrides=[
        field("Job", width=520), field("Job key", hidden=True),
        field("Did not complete", warn=1, links=[{"title": "See this job’s failed runs",
              "url": RUN_ERRORS + "&var-job_key=${__data.fields[\"Job key\"]}"}]), field("Last run", unit="dateTimeFromNow"),
        field("Longest", unit="s", decimals=0),
    ]), 0, 24, 8, advance=True)

    section(p, "Model calls")
    p.add(table("Today", "Every call Hermes made to a model since 05:00. Failed counts calls that got an error.",
                [sql(f"""select model as "Model", provider as "Provider",
       md5(jsonb_build_array(provider, model)::text) as "Model key",
       sum(requests) as "Calls",
       coalesce(sum(requests) filter (where not ok), 0) as "Failed",
       sum(duration_ms)::float / nullif(sum(requests), 0) / 1000 as "Average time",
       sum(input_tokens) as "Tokens in",
       sum(output_tokens) as "Tokens out"
from fact.provider_total
where period_start >= {DAY}
group by 1, 2, 3
order by 4 desc""")], overrides=[
        field("Model key", hidden=True),
        field("Failed", warn=1, links=[{"title": "See this model’s provider errors",
              "url": MODEL_ERRORS + "&var-model_key=${__data.fields[\"Model key\"]}"}]), field("Average time", unit="s", decimals=1),
        field("Tokens in", unit="short"), field("Tokens out", unit="short"),
    ]), 0, 24, 5, advance=True)
    bars = timeseries("Calls per hour", "", "", "short", "Answered and failed calls, per hour.")
    bars.update(datasource=PG, targets=[sql("""select date_trunc('hour', period_start) as time,
       case when ok then 'Answered' else 'Failed' end as metric,
       sum(requests) as value
from fact.provider_total
where $__timeFilter(period_start)
group by 1, 2
order by 1""", fmt="time_series")])
    bars["fieldConfig"]["defaults"]["custom"].update(drawStyle="bars", fillOpacity=80, stacking={"mode": "normal"})
    bars["fieldConfig"]["overrides"] = [
        {"matcher": {"id": "byName", "options": n}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]}
        for n, c in (("Answered", "#4E7A57"), ("Failed", LOOK))]
    p.add(bars, 0, 24, 7, advance=True)

    advanced_row(p, [
        timeseries("Conversations in progress", "max(hermes_gateway_active_agents)", "active", "short",
                   "Conversations the gateway is working on."),
        timeseries("Gateway diagnostics", "sum by (hermes_error_class) (increase(hermes_gateway_diagnostics_total[1h]))",
                   "{{hermes_error_class}}", "short", "Errors the gateway logged, per hour, by kind."),
        timeseries("Scheduler heartbeat age", "max(hermes_cron_scheduler_heartbeat_age_seconds)", "age", "s",
                   "Seconds since the scheduler last ticked. It ticks about once a minute."),
        {"type": "text", "title": "Older pages", "options": {"mode": "markdown", "content":
            "- [Gateway detail](/d/hermes): lifecycle, platforms, the scheduler and the pipeline in full.\n"
            "- [Run results](/d/hermes-runs): every run that did not complete, by class and owner."}},
    ])
    return dashboard("devata-hermes", "Hermes", "Generated by tools/grafana/generate.py.", p.items, BACK)


BACK = [{"title": "Is everything OK?", "url": "/d/devata-overview", "type": "link"}]


def rules():
    lines = ["# Generated by tools/grafana/generate.py. Edit the generator, not this file.",
             "# One recorded state per thing on the Grafana pages: 0 working, 1 needs a look, 2 down, 3 no news.",
             "apiVersion: monitoring.coreos.com/v1", "kind: PrometheusRule",
             "metadata:", "  name: devata-things", "  namespace: monitoring",
             "spec:", "  groups:", "    - name: devata.things", "      interval: 1m", "      rules:"]
    for t in THINGS:
        if "state" in t:
            lines += [f"        - record: {RECORD}", f"          expr: {json.dumps(t['state'])}",
                      "          labels:", f"            thing: {json.dumps(t['name'])}",
                      f"            area: {json.dumps(t['area'])}"]
    return "\n".join(lines) + "\n"


def configmap(name, key, folder, board):
    body = json.dumps(board, indent=2, ensure_ascii=False)
    lines = "\n".join("    " + line for line in body.splitlines())
    return (f"# Generated by tools/grafana/generate.py. Edit the generator, not this file.\n"
            f"apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {name}\n  namespace: monitoring\n"
            f"  labels:\n    grafana_dashboard: \"1\"\n  annotations:\n    grafana_folder: {folder}\n"
            f"data:\n  {key}: |-\n{lines}\n")


FILES = {
    OUT / "devata-lab-dashboard.yaml":
        lambda: configmap("grafana-dashboard-devata-lab", "devata-lab.json", "/tmp/dashboards/Devata", devata_page()),
    OUT / "devata-hermes-dashboard.yaml":
        lambda: configmap("grafana-dashboard-devata-hermes", "devata-hermes.json", "/tmp/dashboards/Devata", hermes_page()),
    OUT / "devata-things-rule.yaml": rules,
    OUT / "devata-overview-dashboard.yaml":
        lambda: configmap("grafana-dashboard-devata-overview", "devata-overview.json", "/tmp/dashboards/Devata", home()),
    OUT / "devata-network-dashboard.yaml":
        lambda: configmap("grafana-dashboard-devata-network", "devata-network.json", "/tmp/dashboards/Devata", network()),
}


def main():
    check = "--check" in sys.argv
    stale = []
    for path, make in FILES.items():
        text = make()
        if check:
            if not path.exists() or path.read_text() != text:
                stale.append(str(path.relative_to(ROOT)))
        else:
            path.write_text(text)
    if stale:
        sys.exit("not generated from tools/grafana/generate.py: " + ", ".join(stale))


if __name__ == "__main__":
    main()
