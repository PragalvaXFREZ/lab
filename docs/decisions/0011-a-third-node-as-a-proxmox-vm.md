# 0011 - A third node as a VM on a Proxmox host

- Status: accepted
- Date: 2026-12-10
- Amends: the second consequence of [0005](./0005-probook-leaves-the-cluster.md), "Devata has no spare node"

## Context

Devata has two nodes. The OptiPlex carries the control plane, workloads and Longhorn, and used 76 percent of its memory on 10 December. The Nitro 5 worker used 48 percent. A drain of either node puts every workload on the other one.

A spare laptop is available: an Acer Nitro AN515-45 with a Ryzen 7 5800H, 16 GB of memory as two 8 GB modules, a 512 GB NVMe disk, a GTX 1650 Mobile, and a Realtek Killer E2600 wired port. About 15 GiB of the memory is usable; the integrated GPU reserves 512 MiB.

The laptop has two jobs. Devata needs memory. An AI agent that runs on the ProBook needs a machine for heavy work, mainly a browser with several pages open. The two jobs must not share credentials: [0005](./0005-probook-leaves-the-cluster.md) keeps devata credentials off the agent's host, and [0010](./0010-kaizen-ingest-gateway.md) allows only one scoped token there.

[The Proxmox retirement on the OptiPlex](https://github.com/PragalvaXFREZ/lab/pull/45) removed a hypervisor that only split one machine into two identical Talos workers. A hypervisor earns its place when one machine must run different operating systems that should not see each other. This laptop is that case.

The options were:

| Option | Against it |
| --- | --- |
| The whole laptop as a Talos worker | The agent's browser would run inside devata, with access to the cluster network and scheduling, or not at all. |
| The whole laptop for the agent | Devata gets nothing. |
| Ubuntu host with one Talos VM | Root on the agent's host controls the worker VM and can read its disk, which holds the worker's cluster credentials. A browser that exhausts host memory can get the worker VM killed. |
| Proxmox VE host with two VMs | One more operating system to maintain. Chosen. |

## Decision

Install Proxmox VE 9.3 on the laptop as host `frez-pve`, with ext4 on LVM, wired networking only, and the lid switch ignored. It runs two VMs:

| VM | Purpose | Memory | Addresses |
| --- | --- | --- | --- |
| `talos-frez-vm` | devata worker and Longhorn node | 9 GiB | `192.168.1.21`, `192.168.0.21` |
| `hermes-workshop` | Ubuntu 24.04 for the agent, outside devata | 4 GiB | `192.168.0.22` |

The host keeps about 2 GiB. The host itself is `192.168.0.20`.

The worker VM:

- Boots the Image Factory schematic [`qemu-longhorn.yaml`](../../talos/schematics/qemu-longhorn.yaml) and uses the patch [`frez-vm.machine.patch.yaml`](../../talos/machineconfigs/frez-vm.machine.patch.yaml).
- Is a Longhorn node, with its data directory inside the EPHEMERAL volume like the Nitro 5. A worker without the Longhorn manager has no CSI plugin, so a pod with a `longhorn` claim that lands there cannot start. As a Longhorn node it can take Prometheus, Grafana and Loki off the OptiPlex.
- Uses CPU type `host`, a `virtio-scsi-pci` controller, a virtio NIC on the LAN bridge, ballooning off, and the QEMU guest agent, following the Sidero Labs guidance for Proxmox.
- Enrolls in Tailscale like the other nodes ([0009](./0009-tailscale-remote-access.md)).
- Has no registry mirror. No running pod pulls from the `192.168.1.13:5000` mirror on the other nodes, and the registry of Talos installers that ran on this laptop's previous system is gone.

The agent VM holds no devata credentials and no key to the Proxmox host. The GPU is not passed through to either VM.

## Consequences

- Devata has three nodes and three Longhorn locations. A drain of the Nitro 5 or of the worker VM no longer leaves a single worker.
- The worker VM and the agent VM share one physical failure domain. Only one of them is a devata node, so the laptop failing removes one node, as with any other machine.
- Root on `frez-pve` can read the worker VM's disk. The Proxmox host is therefore inside the devata trust boundary, like a node. Its root login takes SSH keys only, and the agent has no key to it.
- The wired link negotiated 100 Mb/s on the first cable and port. Longhorn replication to this node is limited by that until the cable or the port is replaced.
- Laptop risks: the Realtek r8169 driver has had link drops on recent Proxmox kernels, the lid switch and sleep must stay disabled, and the battery is not a UPS.
- The memory split leaves no room for growth. Removing unused workloads frees memory first; more memory needs new modules (the board takes at least 32 GB).
