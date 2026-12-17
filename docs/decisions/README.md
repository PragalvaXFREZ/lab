# Architecture decision records

Each file here records one decision: the context it was made in, the choice, and the consequences. The point is to capture the reasoning so a future reader, including a future me, does not have to reverse engineer why the cluster is shaped the way it is.

The format is lightweight, after [Michael Nygard's ADRs](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions). Records are numbered, append only, and immutable: when a decision changes, a new record supersedes the old one instead of editing it.

## Index

- [0001 - Repository structure](./0001-repository-structure.md)
- [0002 - Outbound aggregate traffic relay](./0002-outbound-aggregate-traffic-relay.md)
- [0003 - Talos-native remote access](./0003-talos-native-remote-access.md), superseded by 0009
- [0004 - Control plane on the OptiPlex](./0004-control-plane-on-the-optiplex.md)
- [0005 - The ProBook leaves the cluster](./0005-probook-leaves-the-cluster.md), amended by 0010 and 0011
- [0006 - Archive Uptime Kuma](./0006-archive-uptime-kuma.md)
- [0007 - Host infra-portal from its own repository](./0007-host-infra-portal.md)
- [0008 - Alerting to Discord and a shared PostgreSQL foundation](./0008-alerting-and-a-postgres-foundation.md)
- [0009 - Tailscale remote access](./0009-tailscale-remote-access.md)
- [0010 - kaizen-ingest gateway and a scoped token on the ProBook](./0010-kaizen-ingest-gateway.md), amended by 0012 and 0014
- [0011 - A third node as a VM on a Proxmox host](./0011-a-third-node-as-a-proxmox-vm.md), amended by 0013
- [0012 - Hermes telemetry as Prometheus metrics through one collector](./0012-hermes-telemetry.md), amended by 0015
- [0013 - Wall the agent VM on its own bridge port](./0013-wall-the-agent-vm-on-its-own-port.md)
- [0014 - Run telemetry through kaizen-ingest, one line of an error at most](./0014-run-telemetry-through-kaizen-ingest.md)
- [0015 - The collector leaves the worker VM](./0015-the-collector-leaves-the-worker-vm.md)
- [0016 - A separate identity for the coding agent](./0016-a-separate-identity-for-the-coding-agent.md)
- [0017 - Admission policies that warn before they block](./0017-admission-policies-that-warn.md)
