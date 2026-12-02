# blackbox-exporter

The [prometheus-blackbox-exporter](https://github.com/prometheus-community/helm-charts/tree/main/charts/prometheus-blackbox-exporter) chart, running as one replica in the `monitoring` namespace. Prometheus uses it to probe the ProBook host outside the cluster at `192.168.1.8` (see [ADR 0005](../../../../docs/decisions/0005-probook-leaves-the-cluster.md)), and to tell apart where a home network failure is: the router, the internet line, the router's DNS, or the cluster's DNS.

The child Application is [`../../../clusters/devata/blackbox-exporter.yaml`](../../../clusters/devata/blackbox-exporter.yaml). It installs the chart with `values.yaml` and applies the plain manifests in `resources/`.

## Files

- `values.yaml` defines the `icmp` and `tcp_connect` modules, the security context, and resource limits.
- `resources/probe.yaml` is the `Probe` that Prometheus selects through its `release: kps` label. It probes every 60 seconds as job `probook`.
- `resources/home-network-probes.yaml` holds five more Probes, every 60 seconds: `home-router` (ping 192.168.0.1), `internet` (ping 1.1.1.1 and 8.8.8.8), `dns-router` (look up github.com at 192.168.0.1), `dns-public` (the same at 1.1.1.1 and 8.8.8.8) and `dns-cluster` (the same at the kube-dns Service, 10.96.0.10, which goes through CoreDNS and the Talos host DNS).
- `resources/prometheus-rule.yaml` alerts when every ProBook probe fails for 10 minutes, and when no probe result exists for 15 minutes. For the home network it has one alert per layer, and each fires only when the layer under it works: `HomeRouterDown`, `HomeInternetDown` (router up, no public address answers), `RouterDNSFailing` (internet up, the router's DNS fails), `ClusterDNSFailing` (public DNS works, the cluster's fails), and `HomeNetworkProbesMissing`.

## Why the home network probes exist

On 2 December 2026, from 12:20 to 15:33 local time (+0545), the house lost its internet connection. Inside the cluster it looked like a DNS fault (`Could not resolve hostname github.com`), and it produced ten separate `KubeJobFailed` and `ArgoCDApplicationUnhealthy` alerts. The ProBook's logs showed that connections to fixed public addresses failed too, so the line or the router's uplink was down, not DNS. With these probes the same event gives one `HomeInternetDown` alert. While the internet is down Discord cannot be reached, so the alert arrives once it is back, and its resolved message marks the end.

Shorter DNS-only failures were also seen (1 December 04:25 and 2 December 01:10, local time), with the tunnels still connected. Their cause is not known; `RouterDNSFailing` and `ClusterDNSFailing` are there to catch the next one.

## Modules

The Probe uses the `icmp` module. The `tcp_connect` module is configured as an alternative: swap the `module` and target lines in `resources/probe.yaml` for the commented ones.

The exporter tries an unprivileged ICMP socket before a raw one. The pod sets `net.ipv4.ping_group_range` to the exporter group, so ICMP works without a capability and the container keeps the chart default security context: UID and GID 1000, non-root, read-only root filesystem, and every capability dropped. The `tcp_connect` module needs no special privilege.

## Verification

```bash
kubectl -n monitoring get deploy,svc blackbox-exporter
kubectl -n monitoring get probe probook home-router internet dns-router dns-public dns-cluster
```

`probe_success{job="probook"}` must return `1` in Prometheus. To see the prober's own log of one attempt, port-forward the Service and request `/probe?target=192.168.1.8&module=icmp&debug=true`.

## Rollback

Revert the change in git. Argo CD prunes the exporter, the Probes, and their rules. No state is kept.
