# frez-pve

`frez-pve` is the Proxmox VE host that runs the devata worker VM `talos-frez-vm` and the agent VM `hermes-workshop`. The reasons for the host are in [decision 0011](../../docs/decisions/0011-a-third-node-as-a-proxmox-vm.md). The reasons for the agent VM's network wall are in [decision 0013](../../docs/decisions/0013-wall-the-agent-vm-on-its-own-port.md).

This folder holds the host settings that are not part of a stock Proxmox install. [`apply.sh`](./apply.sh) makes the host match the folder. Nothing reconciles the host on its own.

## What the folder manages

| Path on the host | Purpose |
| --- | --- |
| `/etc/hermes-vm-wall.nft` | nftables rules on the bridge port of VM 101 (`tap101i0`). The agent VM reaches DNS on the router and the internet. It cannot reach any private address. Only the ProBook, the Mac, and the host can open SSH to it. |
| `/etc/systemd/system/hermes-vm-wall.service` | Loads the wall before the guests start, and on `systemctl reload`. |
| `/etc/ssh/sshd_config.d/10-hardening.conf` | Root logs in with an SSH key only. Password and keyboard-interactive logins are off. The web UI login is not affected. |
| `/etc/systemd/logind.conf.d/lid-ignore.conf` | The laptop keeps running with the lid closed. |
| `/etc/apt/apt.conf.d/99force-ipv4` | apt uses IPv4. The host has no IPv6 route, and the Proxmox mirror publishes an IPv6 address. |
| `/etc/apt/sources.list.d/pve-no-subscription.sources` | The no-subscription Proxmox repository. |
| `/var/lib/vz/snippets/hermes-workshop.yaml` | The cloud-init user data of VM 101. It also keeps VNC inside the VM on `localhost`. |

`apply.sh` also checks four settings that are not whole files: the sleep targets are masked, the enterprise repositories are off, the wall unit is enabled and loaded, and the kernel command line is `quiet consoleblank=60 tsc=reliable`.

## Use it

Run the script from a machine that has an SSH alias `frez-pve` for root on the host.

```sh
sh proxmox/frez-pve/apply.sh --check   # report drift; exit 1 when the host differs
sh proxmox/frez-pve/apply.sh           # copy each changed file, then reload what reads it
```

The script refuses an nftables file that does not parse. It writes each file to a temporary name and renames it into place.

## Verify the wall

Run these from the Mac after a change to the wall.

```sh
ssh hermes-workshop 'curl -sk -m 5 -o /dev/null -w "%{http_code}\n" https://192.168.0.20:8006/'   # expect 000, blocked
ssh hermes-workshop 'curl -s -m 5 -o /dev/null -w "%{http_code}\n" https://github.com/'           # expect 200
kubectl --context pragalva@devata get nodes                                                        # all Ready
```

## Roll back

To remove the wall at once, run `systemctl stop hermes-vm-wall.service` on the host. The unit deletes only its own table, `bridge hermes_vm_wall`. To keep it off after a reboot, also run `systemctl disable hermes-vm-wall.service`.

## Known limits

- The Mac's address `192.168.0.102` comes from DHCP. If it changes, the Mac loses SSH to VM 101 until the `admins` set in the wall is updated. The host's console (`qm terminal 101`) always works.
- A change to `hermes-workshop.yaml` changes the VM's cloud-init instance ID. The next boot of VM 101 then runs as a first boot and reruns the package and Playwright steps. `ssh_deletekeys: false` keeps its SSH host keys.
- The wall drops all IPv6 to and from VM 101.
