# otel-collector

One OpenTelemetry Collector that receives the Hermes gateway's monitoring export from the ProBook and serves it to
Prometheus as metrics. It stores nothing itself and opens no outbound connection. The Grafana dashboard **Hermes**, in
the folder **Hermes**, reads those metrics. [ADR 0012](../../../../docs/decisions/0012-hermes-telemetry.md) records why
it is shaped this way and what the ProBook token can do.

The child Application is [`../../../clusters/devata/otel-collector.yaml`](../../../clusters/devata/otel-collector.yaml).
It installs the `opentelemetry-collector` chart with `values.yaml` and applies the manifests in `resources/`.

## Request path

```
Hermes gateway -> LAN 192.168.1.244:443 -> Cilium Gateway (otel.lab.pragalva.me) -> Service otel-collector:4318 -> pod :4318
Prometheus -> pod :8889 (Hermes gauges), :8890 (Hermes event counters), :8888 (collector metrics)
```

The hostname has no DNS record. The ProBook resolves it through `/etc/hosts`, because the Hermes exporter cannot pin an
address the way `curl --resolve` does.

The line must be in the template, not only in the file. On the ProBook, cloud-init runs `update_etc_hosts` at every
boot and writes `/etc/hosts` again from `/etc/cloud/templates/hosts.debian.tmpl`. A line added to `/etc/hosts` by hand
is gone after the next restart, and Hermes then logs `NameResolutionError` on every export. That happened on
12 December 2026, when the ProBook restarted twice. The template now holds:

```text
192.168.1.244 otel.lab.pragalva.me
```

To check without a restart, rebuild the file the way a boot does and look the name up:

```bash
sudo cloud-init single --name update_etc_hosts --frequency always
getent hosts otel.lab.pragalva.me
```

## Files

| File | Purpose |
| --- | --- |
| `values.yaml` | Chart values and the whole collector configuration (`alternateConfig`). One replica, never on `talos-frez-vm`, on `talos-lqv-w4u` when that node is there ([ADR 0015](../../../../docs/decisions/0015-the-collector-leaves-the-worker-vm.md)). |
| `resources/sealedsecret-tokens.yaml` | Secret `otel-collector-tokens`, key `tokens`: one line per sender, the token and then the sender name. |
| `resources/network-policy.yaml` | Default deny for the namespace, with the flows below allowed. |
| `resources/reference-grant.yaml` | Lets the HTTPRoute in `gateway-system` reach the Service. |
| `resources/service-monitor.yaml` | Prometheus scrapes the three metrics ports every 30 seconds, with sample and label limits. |
| `resources/prometheus-rule.yaml` | `HermesTelemetrySilent`. |
| `resources/dashboard-hermes.yaml` | The Grafana dashboard, picked up by the Grafana sidecar through the `grafana_dashboard` label. |

Outside this folder, the certificate `otel-collector-tls` is in `kubernetes/infra/networking/gateway/`. The listener and
the HTTPRoute go there in a second pull request, after that certificate's Secret exists, for the reason in the
[gateway README](../../networking/gateway/README.md).

## Wire contract

Every request takes `Authorization: Bearer <token>`. No token or an unknown token gets `401`, and the collector does
not read the body. The body limit is 2 MiB. OTLP/HTTP with protobuf or JSON bodies is accepted on `/v1/traces`,
`/v1/metrics` and `/v1/logs`.

The collector keeps only what the Hermes gateway monitoring plane sends. It drops everything else and still answers
`200`:

- Resource `service.name` must be `hermes-gateway`.
- Spans must be named `hermes.gateway_health` or `hermes.cron_execution`. Hermes ends each span at the moment it starts
  it, so a span is an event, not a timed operation.
- Metric names must start with `hermes.`.
- Log records must come from resource scope `telemetry.scope=gateway_diagnostics`. Their body is always the constant
  `gateway diagnostic`, and only the attributes are kept.

Prometheus then stores these series. Every label value is a state, a bounded class, a count, or a hashed key.

| Series | From | Labels worth knowing |
| --- | --- | --- |
| `hermes_gateway_up`, `_state`, `_busy`, `_drainable`, `_restart_requested`, `_active_agents`, `_background_work`, `_background_delegations`, `_previous_exit`, `_memory_pressure` | Hermes gauges, every 60 s | `hermes_gateway_state`, `hermes_previous_exit`, `hermes_memory_pressure`, `service_version` |
| `hermes_platform_up`, `hermes_platform_degraded` | Hermes gauges | `hermes_platform`, `hermes_platform_state`, `hermes_error_code` |
| `hermes_cron_jobs_enabled`, `_running`, `_overdue`, `hermes_cron_scheduler_*`, `hermes_cron_store_*` | Hermes gauges | none |
| `hermes_cron_executions_total` | `hermes.cron_execution` spans | `hermes_status`, `hermes_job_key` (a hash), `hermes_source`, `hermes_error_class`, `hermes_delivery_outcome` |
| `hermes_cron_execution_duration_seconds` | the `hermes.duration_ms` attribute of those spans | `hermes_status`, `hermes_job_key` |
| `hermes_gateway_transitions_total` | `hermes.gateway_health` spans other than snapshots | `hermes_name`, `hermes_old_state`, `hermes_new_state`, `hermes_exit_reason` |
| `hermes_gateway_snapshots_total` | the 5 second health snapshot spans | none |
| `hermes_gateway_diagnostics_total` | diagnostic log records | `hermes_name`, `hermes_severity`, `hermes_subsystem`, `hermes_error_class`, `hermes_platform` |

A gauge disappears 3 minutes after its last push. The event counters stay until the collector restarts, so a rare event
is a step in a continuous series. Dashboard queries count the first value of a new series too, because `increase()`
alone misses it.

## What Hermes 1.0.0 does not send

Hermes hands every scheduled run to a worker process, and only the gateway process exports. Measured on the ProBook on
11 December 2026: each run produced two `hermes.cron_execution` spans with `hermes.status=claimed` and nothing else,
while Hermes's own run ledger recorded the same runs as `completed`. So:

- `hermes_cron_executions_total` carries `claimed` (twice per run) and the states the gateway writes itself: `missed`,
  `unknown` (the worker died), `failed` (the run could not be dispatched) and `cancelled`.
- `completed`, a failure inside the worker, the delivery outcome and `hermes_cron_execution_duration_seconds` never
  arrive.

The dashboard's Cron row therefore shows run starts and gateway-ended runs, and says so in a text panel. The connector
rules for the missing states stay in `values.yaml`, so they fill in if a later Hermes exports from its workers. At that
point the dashboard's halving of `claimed` needs another look.

## Allowed flows

| From | To | Port |
| --- | --- | --- |
| Gateway (`ingress` identity) | collector pod | 4318 |
| Prometheus (`monitoring`) | collector pod | 8888, 8889, 8890 |

The collector pod has no egress, not even DNS. A pod in another namespace cannot reach the collector or its Service
directly. It can reach the LAN Gateway address `192.168.1.244` like any LAN client, and there it needs the token.

## Alert

`HermesTelemetrySilent` (`warning`, so it reaches Discord) fires when `hermes_gateway_up` has been absent for 10 minutes,
about 13 minutes after the last push. It fires from the first sync until Hermes is configured to export. Create an
Alertmanager silence for `alertname=HermesTelemetrySilent` before the first sync, and expire it once the dashboard shows
the gateway as up.

## Sender setup

Hermes 1.0.0 or later. On the Hermes host, install the optional exporter:

```bash
hermes pm install --extra otlp
```

Add this block to the Hermes `config.yaml`. Set `install_id` yourself. Hermes otherwise writes a new one into the file.
The collector sees only its SHA-256, as `service.instance.id`.

```yaml
monitoring:
  install_id: <any stable string>
  export:
    otlp:
      enabled: true
      endpoint: https://otel.lab.pragalva.me/v1/traces
      headers_env:
        Authorization: DEVATA_OTLP_AUTH
  gateway_health_export:
    enabled: true
```

The endpoint must end in `/v1/traces`. Hermes derives `/v1/metrics` and `/v1/logs` from it. Hermes sends the value of
`DEVATA_OTLP_AUTH` as the whole header, so the variable holds `Bearer <token>`. Put it in the Hermes `.env`.

Do not set any `OTEL_EXPORTER_OTLP_*` variable for Hermes. Other libraries in the Hermes process read those variables,
and one of them would then export prompt and response text.

## Secrets

The tokens live outside every repository, one file per sender. To seal the current set:

```bash
D=~/devata-secrets/hermes-otel
kubectl create secret generic otel-collector-tokens -n otel-collector --dry-run=client -o yaml \
  --from-file=tokens=<(printf '%s hermes-probook\n' "$(tr -d '\n' < "$D/token")") \
  | kubeseal --context pragalva@devata --format yaml > resources/sealedsecret-tokens.yaml
```

To rotate, generate a new token with `umask 077; openssl rand -hex 32`, seal both the old and the new line, merge, change
the sender, then seal the new line alone. The collector rereads the file when the Secret changes, so no restart is
needed.

## Verification

```bash
kubectl --context pragalva@devata -n otel-collector get pods,svc,servicemonitor,prometheusrule
kubectl --context pragalva@devata -n gateway-system get certificate otel-collector-tls
# Must be 401:
curl -sS -o /dev/null -w '%{http_code}\n' --resolve otel.lab.pragalva.me:443:192.168.1.244 \
  -X POST -H 'Content-Type: application/x-protobuf' --data-binary '' https://otel.lab.pragalva.me/v1/metrics
```

In Prometheus, `up{namespace="otel-collector"}` must be `1` for all three endpoints. After Hermes is configured,
`hermes_gateway_up{namespace="otel-collector"}` must be `1` within 2 minutes.

## Rollback

Revert the pull requests that added the collector, the route and the Application. Delete the Application if it was
synced by hand. The collector keeps no state. The Hermes series stay in Prometheus until its 7 day retention removes
them.
