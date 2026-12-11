#!/bin/sh
# Converge the Proxmox host frez-pve to this folder. Run it from a machine that has `ssh frez-pve`.
#   sh proxmox/frez-pve/apply.sh           copy each changed file, then reload what reads it
#   sh proxmox/frez-pve/apply.sh --check   report drift only; exit 1 when the host differs
set -eu
HOST=${FREZ_PVE_HOST:-frez-pve}
HERE=$(cd "$(dirname "$0")" && pwd)
MODE=apply
[ "${1:-}" = "--check" ] && MODE=check
drift=0
changed=""

for path in $(cd "$HERE/files" && find . -type f | sed 's|^\.||' | sort); do
  if ssh "$HOST" "cat '$path' 2>/dev/null" | cmp -s - "$HERE/files$path"; then
    continue
  fi
  drift=1
  echo "differs: $path"
  [ "$MODE" = apply ] || continue
  ssh "$HOST" "mkdir -p '$(dirname "$path")' && cat > '$path.new'" < "$HERE/files$path"
  case "$path" in
    *.nft) ssh "$HOST" "nft -c -f '$path.new'" || { ssh "$HOST" "rm -f '$path.new'"; echo "refused: $path does not parse" >&2; exit 1; } ;;
  esac
  ssh "$HOST" "mv '$path.new' '$path'"
  changed="$changed $path"
done

# Settings that are not whole files. Each line: a name, a test, and the fix.
setting() {
  ssh "$HOST" "$2" >/dev/null 2>&1 && return 0
  drift=1
  echo "differs: $1"
  [ "$MODE" = apply ] && ssh "$HOST" "$3"
  return 0
}
setting "sleep targets masked" \
  '[ "$(systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target | sort -u)" = masked ]' \
  'systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target'
setting "enterprise repositories off" \
  'grep -q "^Enabled: false" /etc/apt/sources.list.d/pve-enterprise.sources && grep -q "^Enabled: false" /etc/apt/sources.list.d/ceph.sources' \
  'for f in pve-enterprise ceph; do grep -q "^Enabled: false" /etc/apt/sources.list.d/$f.sources || echo "Enabled: false" >> /etc/apt/sources.list.d/$f.sources; done'
setting "VM wall enabled and loaded" \
  'systemctl is-enabled hermes-vm-wall.service && nft list table bridge hermes_vm_wall' \
  'systemctl daemon-reload && systemctl enable --now hermes-vm-wall.service'
setting "kernel command line" \
  'grep -qx "GRUB_CMDLINE_LINUX_DEFAULT=\"quiet consoleblank=60 tsc=reliable\"" /etc/default/grub' \
  'echo "Set GRUB_CMDLINE_LINUX_DEFAULT in /etc/default/grub by hand, run update-grub, then reboot the host." >&2'

for path in $changed; do
  case "$path" in
    */hermes-vm-wall.service) ssh "$HOST" 'systemctl daemon-reload && systemctl reload-or-restart hermes-vm-wall.service' ;;
    */hermes-vm-wall.nft) ssh "$HOST" 'systemctl reload hermes-vm-wall.service' ;;
    */logind.conf.d/*) ssh "$HOST" 'systemctl kill -s HUP systemd-logind' ;;
    */sshd_config.d/*) ssh "$HOST" 'sshd -t && systemctl reload ssh' ;;
    */snippets/hermes-workshop.yaml) echo "note: VM 101 treats its next boot as a first boot and reruns its package and Playwright steps." ;;
  esac
done

[ "$MODE" = check ] && exit "$drift"
echo "frez-pve converged"
