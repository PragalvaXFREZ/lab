# 0015 - The collector leaves the worker VM

- Status: accepted
- Date: 2026-12-12
- Amends: the placement in [0012](./0012-hermes-telemetry.md), "on `talos-frez-vm`"

## Context

[0012](./0012-hermes-telemetry.md) put the OpenTelemetry Collector on `talos-frez-vm`. The OptiPlex had little free memory, so new workloads went to the new node. The collector is the only path for Hermes health into Prometheus, and it keeps the event counters in memory.

The VM turned out to be the least steady node:

- It has restarted about every 71 minutes since it joined on 10 December. Its image carries the Tailscale extension, but the VM had no `ExtensionServiceConfig` named `tailscale`. The extension service waited for one. Talos gave up after its 70 minute boot timeout (`startAllServices: context deadline exceeded`) and rebooted the machine.
- It was away for several hours on 12 December. That cause is not known.
- It shares one laptop with the agent VM ([0011](./0011-a-third-node-as-a-proxmox-vm.md)).

Each restart of the VM stopped the collector for a few minutes and reset its counters.

The collector has no volume. Its route goes through the LAN Gateway to a Service, so the pod can run on any node. It requests 64 MiB of memory and is limited to 192 MiB.

The options were:

| Option | Against it |
| --- | --- |
| Stay on the VM and fix only the restarts | The outage of 12 December with no known cause, and the shared laptop, remain. |
| Pin to the Nitro 5 | A drain or a failure of the Nitro 5 leaves the collector pending, though the OptiPlex could hold it. |
| Anywhere but the VM, the Nitro 5 preferred | Chosen. |

## Decision

The collector never runs on `talos-frez-vm`, and prefers `talos-lqv-w4u`. `values.yaml` holds this as a node affinity in place of the node selector.

The restarts of the VM get their own fix: the VM enrolls in Tailscale, as [0011](./0011-a-third-node-as-a-proxmox-vm.md) decided.

## Consequences

- A restart of the VM no longer interrupts Hermes health or resets the event counters.
- If the Nitro 5 is away when the pod is scheduled, the collector lands on the OptiPlex and stays there until its next restart. It can use up to 192 MiB there.
- If the Nitro 5 and the OptiPlex are both away, the collector stays pending. Prometheus runs on the OptiPlex, so nothing could scrape it then.
- The rule can go once the VM has been steady for some time. The other workloads on the VM are outside this record.
