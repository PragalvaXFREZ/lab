# 0012 - Hermes telemetry as Prometheus metrics through one collector

- Status: accepted
- Date: 2026-12-11
- Amends: the ProBook credential in [0010](./0010-kaizen-ingest-gateway.md), "The ProBook holds exactly one devata credential"

## Context

Hermes 1.0.0 can export its own health over OpenTelemetry. The Hermes gateway on the ProBook is outside devata ([0005](./0005-probook-leaves-the-cluster.md)), so its health is now visible only on the ProBook. The goal is to store that export on devata and show it in Grafana.

The Hermes source at tag `v1.0.0` (`agent/monitoring/`) fixes what arrives:

- OTLP/HTTP with protobuf bodies only. One configured endpoint, which must end in `/v1/traces`. Hermes derives `/v1/metrics` and `/v1/logs` from it. Headers come from environment variables named in the config.
- About 20 gauges every 60 seconds: gateway state and work, platform connections, and cron scheduler and job counts.
- Events as spans: a health snapshot every 5 seconds, gateway state changes and exits, and cron run state changes with the run time as an attribute. Hermes ends each span at the moment it starts it. Every trace holds one span of zero duration.
- Warnings and errors as log records whose body is always the constant `gateway diagnostic`. The facts are in a closed set of attributes: event name, subsystem, error class, platform, severity.
- No prompts, replies, tool calls, model names, token counts or costs. Hermes builds this export to carry none, and its redaction step runs on every string. Cron jobs appear only as a hashed key.

The ProBook already reaches the LAN Gateway at `192.168.1.244` over HTTPS for kaizen-ingest ([0010](./0010-kaizen-ingest-gateway.md)). Prometheus keeps 7 days on the OptiPlex. Loki keeps 72 hours on the OptiPlex. The OptiPlex used about 79 percent of its memory on 10 December, so new workloads go to `talos-frez-vm` ([0011](./0011-a-third-node-as-a-proxmox-vm.md)).

Three designs were measured on `talos-frez-vm`, in a scratch namespace outside Argo CD that was deleted afterwards. `telemetrygen` sent each store a load shaped like Hermes for 15 minutes: a span every 5 seconds, a metric batch every 2 seconds and a log record every 10 seconds. Tempo received only the spans. Option b received the real Hermes 1.0.0 exporter at its production intervals instead, and then 5 minutes of `telemetrygen` at 200 spans, 200 metric points and 200 log records per second with a valid token. Memory is the container working set from cAdvisor, sampled every 15 seconds over the last 10 minutes of the load.

| Option | Memory, median (range) | Grafana | Retention | Upkeep |
| --- | --- | --- | --- | --- |
| a. Collector, Tempo for traces, span metrics into Prometheus | Tempo 3.1.2 97 MiB (76 to 142), plus the collector | A new Tempo datasource. Each trace is one span of zero duration, so the trace view shows nothing a counter does not. | Tempo needs its own volume and retention settings. | A second stateful store. The Grafana `tempo` chart is deprecated at Tempo 2.9, and Tempo 3.0 removed the compactor block from the configuration. |
| b. Collector into Prometheus | Collector 46 MiB (45 to 49). 67 MiB (64 to 69) under a flood of 600 items per second. | The existing Prometheus datasource. | Prometheus, 7 days, like every other metric. | One stateless Deployment. Renovate bumps the chart. |
| c. `grafana/otel-lgtm` 0.42.0, all in one container | 694 MiB (621 to 731) | A second Grafana, or new datasources into its Prometheus, Loki and Tempo. | All three stores in one container volume. | Its README says it is meant for development, demos and testing, and that 1 GB of memory is not enough. |

The collector figures for option b come from the configuration before it gained detailed telemetry, which adds HTTP request metrics. The committed configuration used 50 MiB (47 to 51) over 4 minutes with the real exporter.

Option b was first planned with the diagnostics in Loki. Loki would hold log lines that all read `gateway diagnostic`, with the useful facts in labels. A counter per event name and error class holds the same facts. A Loki write path would also add load to the OptiPlex and give a leaked token a way to fill Loki's 5 GiB volume.

## Decision

Run one OpenTelemetry Collector (`otelcol-contrib` 0.166.0, chart `opentelemetry-collector` 0.184.3) in its own namespace `otel-collector`, on `talos-frez-vm`, and store everything in the existing Prometheus.

- Its only route is the LAN Gateway at `https://otel.lab.pragalva.me`, on its own listener and certificate, the same way as kaizen-ingest. It has no DNS record. The ProBook maps the name in `/etc/hosts`, because the Hermes exporter cannot pin an address.
- Every request needs a bearer token. The collector compares the token in constant time against a file from a SealedSecret, and rereads the file when the Secret changes.
- An allowlist keeps only the Hermes shape: service name `hermes-gateway`, the two Hermes span names, metric names under `hermes.`, and the diagnostics scope. The collector drops anything else after it accepts it.
- Hermes gauges go to Prometheus as they arrive. A connector turns event spans and diagnostic records into counters, and turns the cron run time into a histogram with buckets from 1 second to 1 hour. Prometheus scrapes both, plus the collector's own metrics.
- The collector has no egress at all. It stores nothing.
- Prometheus applies a sample limit, a label limit and a label length limit to the scrape, and keeps only `hermes_*` names from the Hermes ports. Pushed labels never override scrape labels.
- `HermesTelemetrySilent` warns in Discord after `hermes_gateway_up` has been absent for 10 minutes.
- The dashboard **Hermes** is generated JSON in a ConfigMap. Grafana's sidecar loads it.

The ProBook now holds two devata credentials. The `hermes-log` token from 0010 is unchanged. The new `hermes-probook` telemetry token is in the Hermes `.env` as `DEVATA_OTLP_AUTH`, because the Hermes process itself sends the export. Hermes hides variables with `AUTH` in their name from the shells and scripts its agent starts, but the agent can read the `.env` file. That token can:

- push OTLP data to `otel.lab.pragalva.me` only.

It cannot read anything back, reach Prometheus, Grafana, the Kubernetes API, the Talos API or PostgreSQL, or change another job's series. It works from any host that reaches the LAN Gateway.

## Consequences

- A leaked telemetry token lets a LAN host or a pod write false Hermes health into Prometheus. It can hide a real outage for as long as it keeps sending. It cannot add series outside `hermes_*`. More than 4,000 samples on one port fail that port's scrape, and the existing `PrometheusScrapeSampleLimitHit` and `TargetDown` rules report it. If the gauge port fails, every Hermes gauge disappears and `HermesTelemetrySilent` fires as well. Rotation is one new SealedSecret line and one `.env` line, with no restart of the collector.
- The cluster stores the token itself, not a hash, because the collector's token check compares the plain value. A cluster administrator can read it.
- Gauges disappear 3 minutes after the last push. Event counters stay until the collector restarts. A collector restart resets them, and the dashboard queries count a new series from its first value.
- Hermes 1.0.0 does not export model calls, token counts or costs. Adding them later means a Hermes plugin on its `post_api_request` hook, and new allowlist entries here. Setting any `OTEL_EXPORTER_OTLP_*` variable for Hermes would make another library in its process export prompt and response text, so the Hermes config must name its exporter endpoint and leave those variables unset.
- The listener and the route merge in a second change, after the certificate Secret exists ([0010](./0010-kaizen-ingest-gateway.md) has the reason).
