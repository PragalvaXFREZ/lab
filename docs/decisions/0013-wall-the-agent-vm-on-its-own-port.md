# 0013 - Wall the agent VM on its own bridge port

- Status: accepted
- Date: 2026-12-10
- Amends: [0011](./0011-a-third-node-as-a-proxmox-vm.md), which put the agent VM on the LAN bridge with no filter

## Context

The agent VM `hermes-workshop` (VM 101 on `frez-pve`) runs an AI agent's browser and shell. The agent reads web pages, so a page can try to steer it. On 10 December the VM could open the Proxmox web interface on `192.168.0.20:8006` and the router's admin page on `192.168.0.1`. Both have passwords. The agent should not be able to reach them at all, and it should not reach the cluster, the Mac, or the ProBook.

The same host runs the devata worker VM `talos-frez-vm` (VM 100) on the same bridge. A wall around VM 101 must not change any traffic of VM 100.

The options were:

| Option | Result |
| --- | --- |
| The Proxmox firewall, with rules on VM 101 only | Tried on 10 December. The rules on VM 101 worked. Turning on the datacenter firewall also sends every bridged frame through the host's iptables. The control plane then lost the kubelet port `10250` on VM 100, and the pods on VM 100 went `Unknown` until the firewall was turned off. Rejected. |
| A separate bridge with NAT on the host | Works, but moves VM 101 to a new address, adds routing and NAT to the host, and needs a port forward for SSH. More moving parts than the problem needs. |
| nftables rules in the `bridge` family that match only `tap101i0` | Rules see only frames to and from VM 101's port. VM 100's frames never match them. Chosen. |

## Decision

A table `bridge hermes_vm_wall` on the host filters VM 101's bridge port, `tap101i0`. The systemd unit `hermes-vm-wall.service` loads it before the guests start. The files live in [`proxmox/frez-pve/`](../../proxmox/frez-pve), and `apply.sh` there converges the host.

From VM 101, the rules allow:

- ARP.
- DNS to the router.
- Replies to SSH and ping from the ProBook, the Mac, and the host.
- Any destination that is not a private, shared, link-local, multicast, or broadcast address.

To VM 101, the rules allow:

- ARP.
- DNS replies from the router.
- SSH and ping from the ProBook, the Mac, and the host.
- Traffic from any address that is not private.

The rules drop frames with another source MAC or IPv4 address than VM 101's own, and all IPv6. The rules use no connection tracking, so they do not depend on `br_netfilter` or `nf_conntrack_bridge`.

## Consequences

- The agent on VM 101 cannot open a connection to any machine at home. A test on 10 December also added a fake `192.168.1.99` address in the VM. The cluster stayed unreachable from it.
- VM 100 is unaffected. After the wall went up, all three nodes were Ready, `cilium status` was OK on `talos-frez-vm`, and a pod there resolved cluster DNS and reached a service on another node.
- The rules have no state. Root inside VM 101 could send traffic from source port 22 to the three admin addresses. The agent's user on the VM has no root.
- The admin addresses are fixed IPs. The Mac's address comes from DHCP and can change, which cuts the Mac's SSH to VM 101 until the set is updated. The host console still works.
