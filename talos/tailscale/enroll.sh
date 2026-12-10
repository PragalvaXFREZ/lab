#!/usr/bin/env bash
# Give one devata node its Tailscale ExtensionServiceConfig, without a reboot.
#
#   enroll.sh dry-run <hostname> <address>   show the change, with a placeholder key
#   enroll.sh apply   <hostname> <address>   take the auth key from the clipboard and apply
#
# The key is read from the clipboard, written only to a private temporary file,
# never printed, and the clipboard is cleared afterwards. Set TALOSCTL to use a
# talosctl that matches the node's Talos version.
set -euo pipefail

usage() { sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
[ $# -eq 3 ] || usage
mode=$1 host=$2 addr=$3
talosctl=${TALOSCTL:-talosctl}

case "$host" in
  talos-opt-7040|talos-lqv-w4u|talos-frez-vm) ;;
  *) echo "refusing unknown node: $host" >&2; exit 2 ;;
esac

actual=$("$talosctl" --nodes "$addr" get hostname --output jsonpath='{.spec.hostname}')
if [ "$actual" != "$host" ]; then
  echo "$addr is $actual, not $host" >&2
  exit 1
fi

patch=$(mktemp)
trap 'rm -P "$patch" 2>/dev/null || rm -f "$patch"' EXIT
chmod 600 "$patch"

write_patch() {
  cat > "$patch" <<EOF
apiVersion: v1alpha1
kind: ExtensionServiceConfig
name: tailscale
environment:
  - TS_AUTHKEY=$1
  - TS_HOSTNAME=$host
  - TS_AUTH_ONCE=true
  - TS_ACCEPT_DNS=false
  - TS_EXTRA_ARGS=--netfilter-mode=off
EOF
}

case "$mode" in
  dry-run)
    write_patch REPLACE_WITH_ONE_OFF_AUTH_KEY
    "$talosctl" --nodes "$addr" patch machineconfig --patch @"$patch" \
      --mode=no-reboot --dry-run 2>&1 \
      | grep -E '^[+-]' | grep -v -E '^(\+\+\+|---) ' || true
    ;;
  apply)
    key=$(pbpaste)
    if [[ ! $key =~ ^tskey-auth-[A-Za-z0-9_-]+$ ]]; then
      echo "the clipboard does not hold a Tailscale auth key" >&2
      exit 1
    fi
    write_patch "$key"
    unset key
    "$talosctl" --nodes "$addr" patch machineconfig --patch @"$patch" --mode=no-reboot
    pbcopy < /dev/null
    "$talosctl" --nodes "$addr" get extensionserviceconfigs
    ;;
  *)
    usage
    ;;
esac
