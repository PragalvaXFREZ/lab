# [![Devata — Pragalva Sapkota’s Kubernetes homelab in Nepal. A Dell control plane, a bare-metal Acer worker and a virtual worker on a second Acer.](./docs/assets/devata.svg)](./talos/machineconfigs)

![talos](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.cluster.osVersion&label=talos&logo=talos&color=363636&style=flat-square&cacheSeconds=3600)
![kubernetes](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.cluster.kubernetesVersion&label=kubernetes&logo=kubernetes&logoColor=white&color=326ce5&style=flat-square&cacheSeconds=3600)
![nodes ready](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.totals.nodesReady&label=nodes%20ready&color=blue&style=flat-square&cacheSeconds=3600)
![pods](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.workloads.pods&label=pods&color=blue&style=flat-square&cacheSeconds=3600)
![argo apps](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.apps.length&label=argo%20apps&color=blue&style=flat-square&cacheSeconds=3600)
![last snapshot](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.generatedAt&label=last%20snapshot&color=lightgrey&style=flat-square&cacheSeconds=3600)

<sub>[Hourly snapshot](https://github.com/PragalvaXFREZ/devata-snapshot/blob/main/snapshot.json) · [Publisher](./kubernetes/apps/showcase/snapshot-publisher) · Badges retain the last report during outages.</sub>

## Cluster

I apply [Talos patches](./talos/machineconfigs) with `talosctl`. [Argo CD](./kubernetes/bootstrap) reconciles [Devata’s applications](./kubernetes/clusters/devata) from `kubernetes/`. [Experiments](./lab-experiments) stay outside that tree.

| Talos patch | Role |
| --- | --- |
| [`talos-opt-7040`](./talos/machineconfigs/optiplex-7040.controlplane.patch.yaml) | Control plane · [etcd on NVMe](./docs/decisions/0004-control-plane-on-the-optiplex.md) |
| [`talos-lqv-w4u`](./talos/machineconfigs/nitro-5.machine.patch.yaml) | Bare-metal worker |
| [`talos-frez-vm`](./talos/machineconfigs/frez-vm.machine.patch.yaml) | [Proxmox](./proxmox/frez-pve) worker · [Hermes VM isolation](./docs/decisions/0013-wall-the-agent-vm-on-its-own-port.md) |

The [coding agent](./docs/decisions/0016-a-separate-identity-for-the-coding-agent.md) signs in as `claude` so its API calls appear separately in the audit log.

## Stack

| Layer | Components |
| --- | --- |
| Network | [Cilium](./kubernetes/infra/networking/cilium) · [MetalLB](./kubernetes/infra/networking/metallb) · [Gateway API](./kubernetes/infra/networking/gateway) |
| Storage | [Longhorn](./kubernetes/infra/storage/longhorn) · [Local Path](./kubernetes/infra/storage/local-path) |
| Monitoring | [Prometheus and Grafana](./kubernetes/infra/observability/kps) · [Loki](./kubernetes/infra/observability/loki) |
| Apps | [Infra Portal](./kubernetes/apps/infra-portal) · [Kaizen Ingest](./kubernetes/apps/kaizen-ingest) |

[Architecture decisions](./docs/decisions) · [Cluster overview](https://pragalva.me/homelab/overview) · [Writing](./blogs)

## [Walk through Devata](https://pragalva.me/homelab/)

In the game, each house is a node and the water follows [Hubble traffic](./kubernetes/apps/showcase/hubble-traffic-stream).

<a href="https://pragalva.me/homelab/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/night.jpg">
    <img src="./docs/assets/day.jpg" width="100%" alt="Walk into Devata through the gate in the city wall">
  </picture>
</a>
