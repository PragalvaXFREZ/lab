# 0009 - Tailscale remote access

- Status: accepted
- Date: 2026-12-03
- Supersedes: [0003](./0003-talos-native-remote-access.md)

## Context

[0003](./0003-talos-native-remote-access.md) put NetBird on each node as a Talos system extension. The constraints behind it still hold. Devata sits behind CGNAT, no other always-on host on the LAN can carry a tunnel, and recovery access must work when Kubernetes, the CNI, or GitOps is down. Remote access has to run below Kubernetes, on the node.

The admin devices already use Tailscale. Keeping NetBird for the cluster alone means a second overlay, a second client and a second set of keys on every admin device.

The NetBird extension is in the contrib tier of the Talos extension catalog, which the community supports. 0003 recorded that every upgrade therefore needed its own check of the extension and its service. The Tailscale extension, `siderolabs/tailscale`, is in the extra tier, and Sidero Labs manages its updates. On Talos v1.12.11 the catalog gives Tailscale 1.94.2.

Both overlays assign addresses from `100.64.0.0/10`. The move needs a period where both run, so that access over NetBird stays available until access over Tailscale is proven. Tailscale 1.94.2 on Linux installs a firewall rule that drops traffic from `100.64.0.0/10` that does not arrive on `tailscale0`. That rule would drop NetBird traffic. Version 1.94.2 has no node attribute that turns the rule off.

## Decision

Replace NetBird with Tailscale, run as the `siderolabs/tailscale` Talos system extension on both nodes. Do not run Tailscale as a DaemonSet, an operator, or on a separate LAN host.

The extension runs in kernel mode with a `tailscale0` interface. It keeps its state in `/var/lib/tailscale` on the node, so the node identity survives reboots and upgrades.

Each node gets an `ExtensionServiceConfig` named `tailscale` with these variables:

| Variable | Value | Reason |
| --- | --- | --- |
| `TS_AUTHKEY` | a one-off auth key | Registers the node once. The key is not reusable and not ephemeral, expires after one day, carries `tag:devata`, and is pre-approved when device approval is on. |
| `TS_HOSTNAME` | the node hostname | The device name matches the Kubernetes node name. |
| `TS_AUTH_ONCE` | `true` | Logs in only when the node has no identity, so a restart never sends the key again. |
| `TS_ACCEPT_DNS` | `false` | Tailscale does not change the node resolver. |
| `TS_EXTRA_ARGS` | `--netfilter-mode=off` | Tailscale writes no firewall rules, so it cannot drop NetBird traffic during the overlap. |

With `--netfilter-mode=off`, tailscaled still enforces the tailnet access policy in its own packet filter. Talos has no host firewall configured on these nodes, so turning off the Tailscale rules removes no other filtering. The setting stays after NetBird is gone.

The tailnet access policy:

- `tag:devata` is owned by the tailnet admins.
- Admin devices reach `tag:devata` on TCP 50000, the Talos API, and on TCP 6443, the Kubernetes API. Nothing else is allowed to the nodes.
- No rule has `tag:devata` as its source, so the nodes start no connections on the tailnet.

Kubelet `nodeIP.validSubnets` and etcd `advertisedSubnets` stay pinned to `192.168.1.0/24`. Kubernetes and etcd never use the tailnet address. The pins hold for any overlay interface, not only `tailscale0`.

Roll out in two steps, one node at a time, the Nitro before the OptiPlex:

1. Enroll the node and upgrade it to an image that has both NetBird and Tailscale. Prove access over Tailscale from outside the home network.
2. Delete the `ExtensionServiceConfig` named `netbird` and upgrade the node to its Tailscale-only image.

Save an etcd snapshot off the node before each upgrade of the OptiPlex, which is the only control plane node.

The overlap images, as Image Factory schematic IDs for Talos v1.12.11:

| Node | Extensions | Schematic ID |
| --- | --- | --- |
| `talos-lqv-w4u` | `nonfree-kmod-nvidia-lts`, `nvidia-container-toolkit-lts`, `iscsi-tools`, `netbird`, `tailscale`, `util-linux-tools` | `4f724cf5f6a9ad1e67299ea32ed4f9e418f97f0058c97310e6595d1500e42cfa` |
| `talos-opt-7040` | `intel-ucode`, `iscsi-tools`, `netbird`, `tailscale`, `util-linux-tools` | `49141befd6489f495e28547da992be8da8b5777db9153fa6c76e95523fc16507` |

The final images are in [`talos/schematics/`](../../talos/schematics). Enrollment, upgrade, verification, and rollback are in [`talos/tailscale/`](../../talos/tailscale).

## Consequences

- Remote recovery works while Kubernetes, the CNI, or GitOps is unhealthy, as long as the node and the Tailscale coordination service are reachable.
- Tailscale becomes the external coordination and relay dependency in place of NetBird Cloud. Traffic between devices stays encrypted end to end.
- Every Talos image must keep the `siderolabs/tailscale` extension.
- The Tailscale version is fixed by the Talos release. A newer Tailscale needs a newer Talos.
- Tailscale on the node writes no firewall rules. The tailnet policy is the only filter on `tailscale0`.
- The auth key stays in plain text in the machine configuration after enrollment. It is single-use and consumed at the first login, so it cannot register another device.
- Tagged devices have key expiry turned off, so the nodes do not need to log in again.
- `talosctl reset` or a wipe of the EPHEMERAL volume removes `/var/lib/tailscale`. The node then needs a new one-off key.
- The move costs two upgrades and two reboots per node, and an etcd snapshot before each OptiPlex upgrade.
