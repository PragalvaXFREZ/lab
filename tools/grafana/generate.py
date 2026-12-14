#!/usr/bin/env python3
"""Writes the Grafana home page and the Home network page from one list of things.

Each thing has one state expression with four values: 0 working, 1 needs a look, 2 down, 3 no news.
The state word, the 7-day strip and the verdict all come from that expression, so they cannot disagree.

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


DAY = ("(date_trunc('day', (now() at time zone 'Asia/Kathmandu') - interval '5 hours') + interval '5 hours')"
       " at time zone 'Asia/Kathmandu'")

JOBS = f"""with t as (
  select coalesce(sum(runs), 0) as runs, coalesce(sum(completed), 0) as ok
  from fact.run_total where period_start >= {DAY}),
last as (select max(period_end) as at from fact.run_period)
select case when (select at from last) is null or (select at from last) < now() - interval '1 hour' then 3
            when runs > ok then 1 else 0 end as state,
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
HERMES = "/d/hermes?${__url_time_range}"
RUNS = "/d/hermes-runs?${__url_time_range}"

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
         detail=('sum(kube_node_status_condition{condition="Ready",status="true"})', "suffix: ready"), link=None,
         why="Down: a machine not Ready for 5 minutes. Needs a look: a machine was not Ready in the last hour."),
    dict(area="Devata", name="Apps",
         state=state('(sum(argocd_app_info{health_status=~"Degraded|Missing"}) or vector(0)) > bool 0',
                     '(sum(argocd_app_info{health_status!~"Healthy|Degraded|Missing"}) or vector(0)) > bool 0'),
         detail=('count(argocd_app_info{health_status="Healthy"})', "suffix: healthy"), link=None,
         why="Argo CD health. Down: an app is Degraded or Missing. Needs a look: an app is Progressing, Suspended or Unknown."),
    dict(area="Devata", name="Storage and backups",
         state=state('(max(longhorn_volume_robustness{state="faulted"}) or vector(0)) == bool 1',
                     '((max(longhorn_volume_robustness{state="degraded"}) or vector(0))'
                     ' + (sum(increase(velero_backup_failure_total[24h])) or vector(0))'
                     ' + ((time() - max(kube_cronjob_status_last_successful_time{namespace="postgres",cronjob="postgres-backup"})) > bool 93600)) > bool 0'),
         detail=('time() - max(kube_cronjob_status_last_successful_time{namespace="postgres",cronjob="postgres-backup"})',
                 "dtdurations"), link=None,
         why="Down: a Longhorn volume is faulted. Needs a look: a degraded volume, a failed Velero backup today,"
             " or a database backup older than 26 hours. The detail is the age of the last database backup."),
    dict(area="Devata", name="Database",
         state=state('(count(cnpg_collector_up{namespace="postgres",cluster="postgres"} == 1) or vector(0)) < bool 1',
                     '(count(cnpg_collector_up{namespace="postgres",cluster="postgres"} == 1) or vector(0)) < bool 2'),
         detail=('count(cnpg_collector_up{namespace="postgres",cluster="postgres"} == 1)', "suffix: copies up"),
         link=None, why="CloudNativePG. Down: no instance up. Needs a look: one of the two copies is missing."),
    dict(area="Devata", name="Public sites",
         state=state('(sum(cloudflared_tunnel_ha_connections{namespace="cloudflare-tunnel"}) or vector(0)) < bool 1',
                     '(min(kube_deployment_status_replicas_available{namespace="cloudflare-tunnel",deployment="cloudflared"}) or vector(0)) < bool 2'),
         detail=('sum(cloudflared_tunnel_ha_connections{namespace="cloudflare-tunnel"})', "suffix: tunnel links"),
         link=None, why="The Cloudflare tunnel. Down: no connection to Cloudflare. Needs a look: fewer than 2 cloudflared pods."),
    dict(area="Hermes", name="Hermes",
         state=state('clamp_max((1 - max(hermes_gateway_up)) + (1 - min(hermes_platform_up)), 1)',
                     '(max(hermes_platform_degraded) + (max(hermes_cron_jobs_overdue) > bool 0)'
                     ' + (max(hermes_cron_scheduler_heartbeat_age_seconds) > bool 300)) > bool 0'),
         detail=('max(hermes_cron_jobs_enabled)', "suffix: jobs on"), link=HERMES,
         why="Down: the gateway or a chat platform is down. Needs a look: a platform is degraded, a job is overdue,"
             " or the scheduler has not ticked for 5 minutes. No news: Hermes has sent nothing."),
    dict(area="Hermes", name="ProBook", state=probe("probook"),
         detail=('max(probe_duration_seconds{job="probook"}) * 1000', "ms"), link=HERMES,
         why="The laptop Hermes runs on, pinged over Tailscale."),
    dict(area="Hermes", name="Jobs today", sql=JOBS, link=RUNS,
         why="Hermes's day starts at 05:00. Needs a look: a run today did not complete. No news: no run totals for an hour."),
    dict(area="Hermes", name="Model calls", sql=CALLS, link=RUNS,
         why="Needs a look: a model call failed today. Down: every call today failed. No news: the recorder was off or silent for an hour."),
    dict(area="Hermes", name="Reporting",
         state=state(f'(({age("hermes-telemetry")}) > bool 1800) + (({age("hermes-log")}) > bool 1200) > bool 0',
                     f'(({age("hermes-telemetry")}) > bool 900) + (({age("hermes-log")}) > bool 600) > bool 0'),
         detail=(age("hermes-telemetry"), "dtdurations"), link=RUNS,
         why="The copy of Hermes's run results and logs into the lab. Down: 30 minutes without a reconciled cycle,"
             " the same as the Discord alert. The detail is the age of the newest run result."),
    dict(area="Hermes", name="Phone feed",
         state=state("vector(0)", "vector(0)", no_news=f'({age("phone")}) > bool 129600'),
         detail=(age("phone"), "dtdurations"), link=None,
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


def target(thing, instant=True, ref="A"):
    if "sql" in thing:
        return {"datasource": PG, "refId": ref, "format": "table", "rawQuery": True, "editorMode": "code",
                "rawSql": thing["sql"]}
    return {"datasource": PROM, "refId": ref, "expr": thing["state"], "legendFormat": thing["name"],
            "instant": instant, "range": not instant}


def links(thing):
    return [{"title": f"Open {thing['name']}", "url": thing["link"]}] if thing.get("link") else []


def state_panel(thing):
    return {
        "type": "stat", "title": "", "transparent": True, "description": thing["why"],
        "datasource": PG if "sql" in thing else PROM, "targets": [target(thing)],
        "fieldConfig": {"defaults": {"displayName": thing["name"], "mappings": mappings(), "links": links(thing),
                                     "color": {"mode": "fixed", "fixedColor": NO_NEWS}, "noValue": "○ No news"},
                        "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/^state$/" if "sql" in thing else "",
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
    defaults = {"color": {"mode": "fixed", "fixedColor": "#9A9AAA"}, "noValue": " ", "decimals": 0}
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


def verdict_expr(things):
    rows = [f'label_replace({t["state"]}, "thing", "{t["name"]}", "", "")' for t in things if "state" in t]
    every = "(" + " or ".join(rows) + ")"
    return every, (f"100 * (count({every} == 2) or vector(0)) + (count({every} == 1) or vector(0))"
                   f" + (count({every} == 3) or vector(0))")


WORDS = {0: "Everything is working.", 1: "One thing needs a look.", 2: "Two things need a look.",
         3: "Three things need a look.", 4: "Four things need a look."}


def verdict(p, things):
    every, expr = verdict_expr(things)
    maps = [{"type": "value", "options": {str(k): {"text": v, "color": WORKING if k == 0 else LOOK, "index": k}}}
            for k, v in WORDS.items()]
    maps.append({"type": "range", "options": {"from": 5, "to": 99,
                                              "result": {"text": "Several things need a look.", "color": LOOK}}})
    maps.append({"type": "range", "options": {"from": 100, "to": 100000,
                                              "result": {"text": "Something is down.", "color": DOWN}}})
    p.add({"type": "stat", "title": "", "datasource": PROM,
           "description": "Counts every thing below that reads from Prometheus. Jobs today and Model calls are not counted yet.",
           "targets": [{"datasource": PROM, "refId": "A", "expr": expr, "instant": True, "range": False}],
           "fieldConfig": {"defaults": {"mappings": maps, "color": {"mode": "fixed", "fixedColor": NO_NEWS}},
                           "overrides": []},
           "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                       "textMode": "value", "colorMode": "value", "graphMode": "none", "justifyMode": "auto",
                       "orientation": "auto", "text": {"valueSize": 30}}}, 0, 24, 3, advance=True)
    p.add({"type": "stat", "title": "", "transparent": True, "datasource": PROM,
           "targets": [{"datasource": PROM, "refId": "A", "expr": f"{every} > 0", "instant": True, "range": False,
                        "legendFormat": "{{thing}}"}],
           "fieldConfig": {"defaults": {"mappings": mappings(), "noValue": " ",
                                        "color": {"mode": "fixed", "fixedColor": NO_NEWS}}, "overrides": []},
           "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                       "textMode": "value_and_name", "colorMode": "value", "graphMode": "none",
                       "justifyMode": "center", "orientation": "vertical", "text": {"titleSize": 14, "valueSize": 14}}},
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


def engineers_row(p, panels):
    row = {"type": "row", "title": "For engineers", "collapsed": True, "panels": []}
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


def home():
    p = Panels()
    verdict(p, THINGS)
    for area in AREAS:
        p.add({"type": "row", "title": area, "collapsed": False, "panels": []}, 0, 24, 1, advance=True)
        thing_rows(p, [t for t in THINGS if t["area"] == area])
    engineers_row(p, [
        timeseries("Probe answer time", "probe_duration_seconds", "{{job}} {{instance}}", "s",
                   "blackbox-exporter probes, every 30 seconds."),
        timeseries("Scrape targets up", "sum by (job) (up)", "{{job}}", "short", "Prometheus targets per job."),
        {"type": "alertlist", "title": "Firing alerts", "description": "Grafana's view of Prometheus alerts.",
         "options": {"alertListOptions": {}, "showOptions": "current", "maxItems": 20, "sortOrder": 1,
                     "dashboardAlerts": False, "alertName": "", "stateFilter": {"firing": True, "pending": True}}},
        timeseries("Node CPU", 'sum by (instance) (rate(node_cpu_seconds_total{mode!="idle"}[5m]))',
                   "{{instance}}", "short", "CPU cores in use per machine."),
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
    return dashboard("devata-network", "Home network", "Generated by tools/grafana/generate.py.", p.items,
                     [{"title": "Is everything OK?", "url": "/d/devata-overview", "type": "link"}])


def configmap(name, key, folder, board):
    body = json.dumps(board, indent=2, ensure_ascii=False)
    lines = "\n".join("    " + line for line in body.splitlines())
    return (f"# Generated by tools/grafana/generate.py. Edit the generator, not this file.\n"
            f"apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {name}\n  namespace: monitoring\n"
            f"  labels:\n    grafana_dashboard: \"1\"\n  annotations:\n    grafana_folder: {folder}\n"
            f"data:\n  {key}: |-\n{lines}\n")


FILES = {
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
