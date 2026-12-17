# devata

![talos](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.cluster.osVersion&label=talos&logo=talos&color=363636&style=flat-square&cacheSeconds=3600)
![kubernetes](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.cluster.kubernetesVersion&label=kubernetes&logo=kubernetes&logoColor=white&color=326ce5&style=flat-square&cacheSeconds=3600)
![nodes ready](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.totals.nodesReady&label=nodes%20ready&color=blue&style=flat-square&cacheSeconds=3600)
![pods](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.workloads.pods&label=pods&color=blue&style=flat-square&cacheSeconds=3600)
![argo apps](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.apps.length&label=argo%20apps&color=blue&style=flat-square&cacheSeconds=3600)
![vCPU](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.totals.vcpu&label=vCPU&color=blue&style=flat-square&cacheSeconds=3600)
![memory](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.totals.memoryGiB&label=memory&suffix=%20GiB&color=blue&style=flat-square&cacheSeconds=3600)
![cluster age](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.nodes%5B0%5D.ageDays&label=cluster%20age&suffix=%20days&color=blue&style=flat-square&cacheSeconds=3600)
![last snapshot](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FPragalvaXFREZ%2Fdevata-snapshot%2Fmain%2Fsnapshot.json&query=%24.generatedAt&label=last%20snapshot&color=lightgrey&style=flat-square&cacheSeconds=3600)

<sub>These numbers are published by the cluster itself: a read-only CronJob in devata renders an allowlisted snapshot every hour and pushes it to [devata-snapshot](https://github.com/PragalvaXFREZ/devata-snapshot), and the badges read that file. The publisher lives in [`kubernetes/apps/showcase/snapshot-publisher/`](./kubernetes/apps/showcase/snapshot-publisher). The colors are deliberately neutral rather than green: a badge shows the last published value, and the `last snapshot` timestamp is the freshness check. The same file drives the live page at [pragalva.me/homelab](https://pragalva.me/homelab).</sub>

This repository defines **devata**, a [Talos Linux](https://www.talos.dev/) Kubernetes cluster managed with Argo CD. It is the declarative source of truth for the cluster and a reviewable record of its architecture, trust boundaries, and operating model.

Talos machine configuration inputs are version controlled here and applied out of band with `talosctl`. Kubernetes platform components and workloads are reconciled from Git. Experiments remain outside the reconciled paths so they can fail without becoming desired state.

## Architecture

The cluster sits on a home LAN behind CGNAT. Desired state comes in through Argo CD's outbound pull. Public evidence leaves through narrow outbound publishers: an hourly durable snapshot and a closed aggregate traffic stream.

```mermaid
flowchart LR
    operator["operator<br/>talosctl"]
    lab["lab repository<br/>desired state"]
    subgraph lan["home LAN behind CGNAT"]
        devata["devata<br/>Talos + Kubernetes"]
    end
    snap["devata-snapshot<br/>observed state"]
    relay["Cloudflare relay<br/>aggregate traffic only"]
    hub["pragalva.me/homelab"]
    lab -->|"Argo CD pulls"| devata
    operator -->|"applies talos/"| devata
    devata -->|"publisher pushes"| snap
    devata -->|"aggregate rates push"| relay
    snap --> hub
```

The repository separates three operational planes and an unreconciled sandbox:

1. **OS and machine** lives in [`talos/`](./talos). Node configuration, reusable patches, and Image Factory schematics. Version controlled for history and review, applied with `talosctl`. This is the GitOps boundary: the reconciler manages Kubernetes objects, not the operating system.

2. **Platform** lives in [`kubernetes/infra/`](./kubernetes/infra). The components that make the cluster usable: networking, controllers, observability, ingress, and storage.

3. **Workloads** live in [`kubernetes/apps/`](./kubernetes/apps). The things that run on top of the platform.

The **sandbox** in [`lab-experiments/`](./lab-experiments) is where things get broken on purpose. Argo CD never points at it, which makes it safe to experiment without fighting the reconciler.

## Trust boundaries

- **`talos/` is reviewed but not reconciled.** It contains reusable patches, non-secret volume documents, and Image Factory schematics. Rendered machine configurations contain cluster trust material and remain outside Git.
- **`kubernetes/` contains authoritative cluster state.** Bootstrap is applied once by hand; the root and child Applications reconcile cluster composition, platform components, and workloads with self-heal enabled. Pruning is enabled except where a component's recovery boundary requires otherwise, such as Argo CD managing its own installation.
- **`lab-experiments/` is non-authoritative.** Nothing in the sandbox is referenced by the GitOps root or child Applications.
- **infra-portal is the one public application that accepts input.** Its source and image come from a separate repository; this repository pins the image digest, so only a reviewed commit here changes what runs. Writing requires an invited GitHub account, and its database accepts connections only from the app and its migration job.
- **kaizen-ingest accepts writes through the LAN Gateway only.** Git holds no public route for it. Its only route, added after the app runs, is `ingest.lab.pragalva.me` on the LAN Gateway at `192.168.1.244`. Each source holds one bearer token, the cluster stores only its SHA-256, and the gateway logs in as a role that does not own its tables: it can insert into them but not update, delete or re-grant them. [ADR 0010](./docs/decisions/0010-kaizen-ingest-gateway.md) records the one scoped token on the ProBook.
- **The OpenTelemetry collector accepts pushes through the LAN Gateway only.** Its route is `otel.lab.pragalva.me` on the LAN Gateway, it needs a bearer token, and it keeps only series shaped like the Hermes gateway health export. It stores nothing and has no egress. Prometheus scrapes it with sample and label limits. [ADR 0012](./docs/decisions/0012-hermes-telemetry.md) records the second scoped token on the ProBook, which the Hermes process can read.
- **The coding agent has its own login.** It signs in as `claude` with a 30-day certificate, so the API audit log tells it apart from the administrator. [ADR 0016](./docs/decisions/0016-a-separate-identity-for-the-coding-agent.md) records the choice and its limits.
- **Public state is allowlisted.** The snapshot publisher builds a validated document from approved fields and can write only to `devata-snapshot`. The traffic streamer has no inbound route or Kubernetes API token and can send only two aggregate Prometheus rates to its authenticated relay.

## Repository map

```
lab/
├── README.md                  # this file: what devata is, the architecture, the map
├── docs/
│   ├── conventions.md         # the hygiene rules this repo lives by
│   └── decisions/             # architecture decision records (why, not just what)
│
├── talos/                     # OS and machine layer, applied by talosctl, NOT reconciled by GitOps
│   ├── machineconfigs/        # per node configuration
│   ├── patches/               # reusable config patches
│   └── schematics/            # Image Factory schematics (system extensions, kernel args)
│
├── kubernetes/                # authoritative cluster state, the ONLY path the GitOps controller watches
│   ├── bootstrap/             # the GitOps controller install and the single root app applied once by hand
│   ├── clusters/
│   │   └── devata/            # the app of apps and ApplicationSets for this cluster
│   ├── infra/                 # the platform layer
│   │   ├── networking/        # cluster networking and service load balancing
│   │   ├── controllers/       # cluster-wide operators
│   │   ├── observability/     # metrics, logs, and dashboards
│   │   ├── ingress/           # public exposure components
│   │   └── storage/           # storage classes and persistence configuration
│   └── apps/                  # workloads
│       ├── infra-portal/      # member profiles and blogs, image built in its own repository
│       ├── kaizen-ingest/     # write gateway behind the LAN Gateway for the Hermes planning log, image built here
│       └── showcase/          # public evidence produced by the cluster
│
├── proxmox/
│   └── frez-pve/              # Proxmox host settings and the agent VM's network wall, applied by apply.sh
├── ansible/                   # host bootstrap and automation
├── scripts/                   # deterministic repository checks
│
├── lab-experiments/           # the sandbox, the reconciler NEVER points here, safe to break
│   └── kubernetes/            # practice manifests and one off experiments
│
├── archive/                   # historical learning material
└── blogs/                     # links to published write ups
```

## Bootstrap and validation

The manifests are specific to devata rather than a generic cluster template. After the Talos cluster exists, the [`kubernetes/bootstrap/` runbook](./kubernetes/bootstrap) installs Argo CD and applies the single root Application that transfers ownership to GitOps.

Pull requests validate Kubernetes manifests with strict `kubeconform`, render every chart-backed Argo CD Application with its repository values, and check active Markdown files and the root README contract. The exact checks live in [`.github/workflows/`](./.github/workflows).

Run the deterministic documentation check locally with:

```sh
python3 scripts/check-docs.py
```

## Engineering records

- Repository rules and documentation ownership: [`docs/conventions.md`](./docs/conventions.md)
- Architecture decisions and their consequences: [`docs/decisions/`](./docs/decisions)
- Reproducible experiments and failure evidence: [`lab-experiments/`](./lab-experiments)
- Live public cluster view: [pragalva.me/homelab](https://pragalva.me/homelab)
- Generated public data: [PragalvaXFREZ/devata-snapshot](https://github.com/PragalvaXFREZ/devata-snapshot)
- Work queue and acceptance criteria: [GitHub issues](https://github.com/PragalvaXFREZ/lab/issues)
- Published write ups: [`blogs/`](./blogs)

The reasoning behind the repository structure is recorded as [ADR 0001](./docs/decisions/0001-repository-structure.md).
