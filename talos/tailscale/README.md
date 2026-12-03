# Tailscale remote access

Tailscale runs as a Talos extension service on both nodes. It gives admin devices the Talos API and the Kubernetes API from outside the home network. It does not depend on Kubernetes, Cilium, Argo CD, or another host on the LAN. [ADR 0009](../../docs/decisions/0009-tailscale-remote-access.md) records the decision.

## What runs on each node

- Extension: `siderolabs/tailscale`, Tailscale 1.94.2 on Talos v1.12.11, in the extra tier of the extension catalog.
- Mode: kernel mode, with a `tailscale0` interface.
- State: `/var/lib/tailscale` on the node. It survives reboots and upgrades. `talosctl reset` or a wipe of the EPHEMERAL volume removes it.
- Configuration: an `ExtensionServiceConfig` named `tailscale`. [`enroll.sh`](./enroll.sh) writes it.

| Variable | Value |
| --- | --- |
| `TS_AUTHKEY` | One-off auth key. Not reusable, not ephemeral, expires after one day, tagged `tag:devata`. Pre-approved, if device approval is on. |
| `TS_HOSTNAME` | The node hostname, `talos-lqv-w4u` or `talos-opt-7040`. |
| `TS_AUTH_ONCE` | `true`. The node logs in only when it has no identity. |
| `TS_ACCEPT_DNS` | `false`. Tailscale leaves the node resolver alone. |
| `TS_EXTRA_ARGS` | `--netfilter-mode=off`. Tailscale writes no firewall rules. |

With `--netfilter-mode=off`, tailscaled still enforces the tailnet access policy in its own packet filter. Talos has no host firewall configured on these nodes. ADR 0009 explains why the setting is needed while NetBird and Tailscale both run.

Kubelet `nodeIP.validSubnets` and etcd `advertisedSubnets` are pinned to `192.168.1.0/24` in [`../machineconfigs/`](../machineconfigs). Kubernetes and etcd therefore never use the tailnet address.

## Access policy

- `tag:devata` is owned by the tailnet admins.
- Admin devices reach `tag:devata` on `tcp:50000`, the Talos API, and on `tcp:6443`, the Kubernetes API. No other port is allowed to the nodes.
- No rule has `tag:devata` as its source. The nodes start no connections on the tailnet.

The policy must be in place before you enroll a node.

## Enroll a node

| Node | Address |
| --- | --- |
| `talos-lqv-w4u` | `192.168.1.9` |
| `talos-opt-7040` | `192.168.1.10` |

`enroll.sh` runs on macOS. It checks that the address belongs to the named node, then patches the machine configuration without a reboot. Set `TALOSCTL` to a `talosctl` v1.12.11 binary if the default `talosctl` is another version.

1. Show the change with a placeholder key:

	```bash
	talos/tailscale/enroll.sh dry-run talos-lqv-w4u 192.168.1.9
	```

	The output must add only the `ExtensionServiceConfig` named `tailscale`. On the OptiPlex, it must not remove or change `VolumeConfig/EPHEMERAL` or `UserVolumeConfig/longhorn`.

2. In the Tailscale admin console, create an auth key with the settings in the table above. Copy it to the clipboard.

3. Apply the change:

	```bash
	talos/tailscale/enroll.sh apply talos-lqv-w4u 192.168.1.9
	```

	The script reads the key from the clipboard, never prints it, and clears the clipboard. It then lists the node's `ExtensionServiceConfig` documents.

4. Start the extension before the key expires. If the node runs an image without the extension, upgrade it as described below. If the extension already runs, reboot the node with `talosctl --nodes <address> reboot`.

## Move from NetBird

Do one node at a time, the Nitro before the OptiPlex. Stop at the first failed check. Keep LAN or console access until Tailscale access works from outside the home network.

Use a `talosctl` that matches Talos v1.12.11 for every upgrade.

### 1. Run Tailscale beside NetBird

The overlap images carry both extensions:

| Node | Overlap installer |
| --- | --- |
| `talos-lqv-w4u` | `factory.talos.dev/metal-installer/4f724cf5f6a9ad1e67299ea32ed4f9e418f97f0058c97310e6595d1500e42cfa:v1.12.11` |
| `talos-opt-7040` | `factory.talos.dev/metal-installer/49141befd6489f495e28547da992be8da8b5777db9153fa6c76e95523fc16507:v1.12.11` |

Before you upgrade the OptiPlex, save an etcd snapshot outside the cluster and check that it is not empty:

```bash
talosctl --nodes 192.168.1.10 etcd snapshot etcd.snapshot
```

Enroll the node, then upgrade it:

```bash
talosctl upgrade --nodes 192.168.1.9 \
	--image factory.talos.dev/metal-installer/4f724cf5f6a9ad1e67299ea32ed4f9e418f97f0058c97310e6595d1500e42cfa:v1.12.11 \
	--wait

talosctl upgrade --nodes 192.168.1.10 \
	--image factory.talos.dev/metal-installer/49141befd6489f495e28547da992be8da8b5777db9153fa6c76e95523fc16507:v1.12.11 \
	--wait
```

Run every check in [Verify a node](#verify-a-node). NetBird must still work.

### 2. Remove NetBird

Do this only after Tailscale access works from outside the home network.

Delete the `ExtensionServiceConfig` named `netbird`. Dry-run first. The removed lines include the used NetBird setup key, so keep the output private.

```bash
cat > netbird-delete.yaml <<'EOF'
apiVersion: v1alpha1
kind: ExtensionServiceConfig
name: netbird
$patch: delete
EOF

talosctl --nodes 192.168.1.9 patch machineconfig \
	--patch @netbird-delete.yaml --mode=no-reboot --dry-run
talosctl --nodes 192.168.1.9 patch machineconfig \
	--patch @netbird-delete.yaml --mode=no-reboot
```

Upgrade the node to its Tailscale-only image from [`../schematics/`](../schematics). Save a new etcd snapshot before you upgrade the OptiPlex.

```bash
talosctl upgrade --nodes 192.168.1.9 \
	--image factory.talos.dev/metal-installer/65029c1c5bd8246ac7598e17066308059df50bc7e751040850c6ea3a05ee1bb4:v1.12.11 \
	--wait

talosctl upgrade --nodes 192.168.1.10 \
	--image factory.talos.dev/metal-installer/012427dcde4d2c4eff11f55adf2f20679292fcdffb76b5700dd022c813908b07:v1.12.11 \
	--wait
```

Run the checks again. `talosctl get extensions` must no longer list `netbird`. When both nodes pass, remove both peers from NetBird.

## Verify a node

On the LAN:

- `talosctl --nodes <address> get extensions` lists `tailscale` and every other extension of the node's schematic.
- `talosctl --nodes <address> service ext-tailscale` shows the service running.
- `talosctl --nodes <address> logs ext-tailscale` shows one login and no repeated authentication errors.
- `kubectl get node <hostname> --output jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}'` prints the node's `192.168.1.x` address.
- On the OptiPlex, `talosctl --nodes 192.168.1.10 etcd members` shows a `192.168.1.10` peer URL.
- The Tailscale admin console shows the device under the node hostname, with `tag:devata` and key expiry turned off.

From an admin device on a network outside the home, with no route to the LAN:

- `talosctl --endpoints <tailnet address> --nodes <tailnet address> version` answers.
- On the OptiPlex, `kubectl --server https://<tailnet address>:6443 --tls-server-name talos-opt-7040 get nodes` answers.
- A port outside the policy does not answer. For example, `nc -z -w 5 <tailnet address> 10250` fails.

`tailscale status` on the admin device shows each node's tailnet address.

## Roll back

- Stop after any failed check. Do not upgrade the next node.
- While the NetBird document is still in place, `talosctl rollback --nodes <address> --wait` returns the node to its previous image. Remove the device from the tailnet.
- After the NetBird document is deleted, a rollback does not bring NetBird back. Recovery then uses the LAN or the console.
- If the OptiPlex does not recover, restore etcd from the saved snapshot with `talosctl bootstrap --recover-from`.

## Auth keys

- Never put an auth key in Git, an issue, a pull request, shell history, or chat.
- The key stays in plain text in the machine configuration after enrollment. It is single-use and the first login consumes it. With `TS_AUTH_ONCE=true`, the node does not send it again. You do not need to remove it.
- A node that loses `/var/lib/tailscale` needs a new key. Remove the old device from the tailnet, run `enroll.sh apply` with a new key, and reboot the node.
