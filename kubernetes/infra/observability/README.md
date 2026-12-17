# observability

Metrics, logs, and dashboards for the cluster: the Prometheus stack, Loki and Promtail, the audit shipper that copies the useful part of the API audit log to Loki, the blackbox exporter that probes hosts outside the cluster, the OpenTelemetry collector that receives the Hermes health export, and the dashboards that read them.

Wired up early so changes are observable rather than guessed at. Dashboards are generated from source and not hand edited.
