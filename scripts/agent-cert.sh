#!/usr/bin/env bash
# Issue, renew or check the client certificate of an agent identity.
#   scripts/agent-cert.sh check|renew
# The result is a kubeconfig of its own. The administrator kubeconfig is only read.
set -euo pipefail
umask 077

name=${AGENT_NAME:-claude}
days=${AGENT_CERT_DAYS:-30}
out=${AGENT_KUBECONFIG:-$HOME/.kube/$name.config}
issuer=${ISSUER_KUBECONFIG:-$HOME/.kube/config}

check() {
  local pem end
  pem=$(kubectl --kubeconfig "$out" config view --raw --minify -o jsonpath='{.users[0].user.client-certificate-data}' | base64 -d)
  end=$(openssl x509 -noout -enddate <<<"$pem" | cut -d= -f2)
  echo "file:     $out"
  echo "expires:  $end"
  openssl x509 -noout -checkend $((7 * 86400)) <<<"$pem" >/dev/null || echo "renew:    less than 7 days left, run: $0 renew"
  echo "login:    $(kubectl --kubeconfig "$out" auth whoami -o jsonpath='{.status.userInfo.username}')"
}

renew() {
  [ "$(cd "$(dirname "$out")" && pwd)/$(basename "$out")" != "$(cd "$(dirname "$issuer")" && pwd)/$(basename "$issuer")" ] ||
    { echo "refusing to overwrite the issuer's kubeconfig" >&2; exit 1; }
  local tmp csr new context cluster server ca
  tmp=$(mktemp -d)
  # shellcheck disable=SC2064
  trap "rm -f '$tmp'/*; rmdir '$tmp'" EXIT
  csr="$name-$(date +%Y%m%d%H%M%S)"
  new="$tmp/kubeconfig"

  openssl req -new -newkey rsa:2048 -nodes -keyout "$tmp/key" -out "$tmp/csr" -subj "/CN=$name" 2>/dev/null
  kubectl --kubeconfig "$issuer" create -f - <<EOF
apiVersion: certificates.k8s.io/v1
kind: CertificateSigningRequest
metadata:
  name: $csr
spec:
  request: $(base64 <"$tmp/csr" | tr -d '\n')
  signerName: kubernetes.io/kube-apiserver-client
  expirationSeconds: $((days * 86400))
  usages: ["client auth"]
EOF
  kubectl --kubeconfig "$issuer" certificate approve "$csr"
  for _ in $(seq 20); do
    kubectl --kubeconfig "$issuer" get csr "$csr" -o jsonpath='{.status.certificate}' | base64 -d >"$tmp/crt"
    [ -s "$tmp/crt" ] && break
    sleep 1
  done
  [ -s "$tmp/crt" ] || { echo "the cluster did not sign $csr" >&2; exit 1; }

  # Same API addresses and default namespace as the issuer, under the agent's name.
  kubectl --kubeconfig "$new" config set-credentials "$name" --client-certificate "$tmp/crt" --client-key "$tmp/key" --embed-certs >/dev/null
  while read -r context cluster namespace; do
    server=$(kubectl --kubeconfig "$issuer" config view --raw -o jsonpath="{.clusters[?(@.name=='$cluster')].cluster.server}")
    tls=$(kubectl --kubeconfig "$issuer" config view --raw -o jsonpath="{.clusters[?(@.name=='$cluster')].cluster.tls-server-name}")
    kubectl --kubeconfig "$issuer" config view --raw -o jsonpath="{.clusters[?(@.name=='$cluster')].cluster.certificate-authority-data}" | base64 -d >"$tmp/ca"
    kubectl --kubeconfig "$new" config set-cluster "$cluster" --server "$server" ${tls:+--tls-server-name "$tls"} --certificate-authority "$tmp/ca" --embed-certs >/dev/null
    kubectl --kubeconfig "$new" config set-context "$name@$cluster" --cluster "$cluster" --user "$name" --namespace "${namespace:-default}" >/dev/null
  done < <(kubectl --kubeconfig "$issuer" config view -o jsonpath='{range .contexts[*]}{.name} {.context.cluster} {.context.namespace}{"\n"}{end}')
  context=$(kubectl --kubeconfig "$issuer" config view --minify -o jsonpath='{.contexts[0].context.cluster}')
  kubectl --kubeconfig "$new" config use-context "$name@$context" >/dev/null

  [ "$(kubectl --kubeconfig "$new" auth whoami -o jsonpath='{.status.userInfo.username}')" = "$name" ] ||
    { echo "the new certificate does not log in as $name; $out is unchanged" >&2; exit 1; }
  mv "$new" "$out"
  check
}

case "${1:-}" in
check) check ;;
renew) renew ;;
*) echo "usage: $0 check|renew" >&2; exit 2 ;;
esac
