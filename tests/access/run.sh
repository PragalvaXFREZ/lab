#!/usr/bin/env bash
# Prove what the agent identity and the admission policies in
# kubernetes/infra/access/ do.
#
#   tests/access/run.sh          on a disposable API server on this machine
#   tests/access/run.sh --live   on the current cluster, with reads and
#                                server-side dry runs only
#
# The disposable server is the real kube-apiserver and etcd of devata's
# Kubernetes version. It has no nodes and no controllers. Needs curl, openssl
# and jq.
set -euo pipefail

version=1.34.1
root=$(cd "$(dirname "$0")/../.." && pwd)
access=$root/kubernetes/infra/access
cache=${ENVTEST_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/devata-envtest/$version}
port=${TEST_PORT:-16443}
failed=0

ok() { echo "ok    $1"; }
bad() { echo "FAIL  $1"; failed=1; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }

if [ "${1:-}" = --live ]; then
  echo "cluster: $(kubectl config current-context), reads and server-side dry runs only"
  echo "login:   $(kubectl auth whoami -o jsonpath='{.status.userInfo.username}')"
  kubectl get validatingadmissionpolicies,validatingadmissionpolicybindings -o json | jq -e '
    [.items[] | select(.metadata.name | endswith(".devata.pragalva.me"))] |
    (map(select(.kind == "ValidatingAdmissionPolicy")) | length > 0 and all(.[]; .spec.failurePolicy == "Ignore")) and
    (map(select(.kind == "ValidatingAdmissionPolicyBinding")) | length > 0 and all(.[]; .spec.validationActions == ["Warn", "Audit"]))' >/dev/null &&
    ok "every policy only warns and records" || bad "every policy only warns and records"
  err=$(kubectl create clusterrolebinding access-test --clusterrole=view --user=claude --dry-run=server -o name 2>&1 >/dev/null)
  case $err in *"sets what an agent may do"*) ok "a binding for the agent gives a warning (dry run)" ;; *) bad "a binding for the agent gives a warning (dry run)" ;; esac
  err=$(kubectl create configmap access-test -n default --from-literal=a=b --dry-run=server -o name 2>&1 >/dev/null)
  check "normal work gives no warning (dry run)" "$err" ""
  check "the dry runs left nothing behind" "$(kubectl get clusterrolebinding/access-test --ignore-not-found -o name)$(kubectl get configmap/access-test -n default --ignore-not-found -o name)" ""
  exit $failed
fi

# --- binaries, checked against the published sums ---------------------------
os=$(uname -s | tr '[:upper:]' '[:lower:]')
arch=$(uname -m | sed 's/x86_64/amd64/; s/aarch64/arm64/')
case $os-$arch in
darwin-arm64) sum=43d7c10b74100d20044df7c73be03e26f8243a9cb7c1d3035e581ee7bb0c7ffcaf759b9e182186b5bb2f47d1608835414ca443181a02d9ecb6c9cf04b43e3809 ;;
linux-amd64) sum=c5e7c237ae18a8c65d0df1214b864ecd19aa9ff4f1383dbd477c202546d778c0f74efe15750ec38f57d8de26ba17cd62f404446cdd3c975399a5d4589de35cdd ;;
linux-arm64) sum=bf13d2456183e66d084e28e1c9eed6a408fb77a06d8d1fd0461a7d9bc0c90b63d29ea67870b28f80d1f992acb026007d6f43987753c859c81d6a78bc1ca2c903 ;;
*) echo "no binaries for $os-$arch" >&2; exit 2 ;;
esac
if [ ! -x "$cache/kube-apiserver" ]; then
  mkdir -p "$cache"
  curl -fsSL -o "$cache/envtest.tar.gz" "https://github.com/kubernetes-sigs/controller-tools/releases/download/envtest-v$version/envtest-v$version-$os-$arch.tar.gz"
  got=$(openssl dgst -sha512 "$cache/envtest.tar.gz" | awk '{print $NF}')
  [ "$got" = "$sum" ] || { echo "checksum mismatch" >&2; exit 2; }
  tar -xzf "$cache/envtest.tar.gz" -C "$cache" --strip-components=2
fi

# --- disposable server ------------------------------------------------------
work=$(mktemp -d)
pids=()
cleanup() {
  for p in ${pids[@]+"${pids[@]}"}; do kill "$p" 2>/dev/null || true; done
  for p in ${pids[@]+"${pids[@]}"}; do wait "$p" 2>/dev/null || true; done
  rm -rf "$work"
}
trap cleanup EXIT

openssl req -x509 -newkey rsa:2048 -nodes -keyout "$work/ca.key" -out "$work/ca.crt" -subj /CN=throwaway-ca -days 2 2>/dev/null
cert() { # file, subject, extra extension
  openssl req -new -newkey rsa:2048 -nodes -keyout "$work/$1.key" -out "$work/$1.csr" -subj "$2" 2>/dev/null
  printf 'extendedKeyUsage=clientAuth,serverAuth\n%s\n' "${3:-}" >"$work/ext"
  openssl x509 -req -in "$work/$1.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" -CAcreateserial -days 1 -out "$work/$1.crt" -extfile "$work/ext" 2>/dev/null
}
cert server /CN=127.0.0.1 subjectAltName=IP:127.0.0.1
cert root /O=system:masters/CN=test-root
cert claude /CN=claude
openssl genrsa -out "$work/sa.key" 2048 2>/dev/null
printf 'apiVersion: audit.k8s.io/v1\nkind: Policy\nrules: [{level: Metadata}]\n' >"$work/audit-policy.yaml"

"$cache/etcd" --data-dir "$work/etcd" --listen-client-urls "http://127.0.0.1:$((port + 1))" --advertise-client-urls "http://127.0.0.1:$((port + 1))" \
  --listen-peer-urls "http://127.0.0.1:$((port + 2))" --initial-advertise-peer-urls "http://127.0.0.1:$((port + 2))" \
  --initial-cluster "default=http://127.0.0.1:$((port + 2))" >"$work/etcd.log" 2>&1 &
pids+=($!)
"$cache/kube-apiserver" --etcd-servers "http://127.0.0.1:$((port + 1))" --bind-address 127.0.0.1 --secure-port "$port" --cert-dir "$work" \
  --tls-cert-file "$work/server.crt" --tls-private-key-file "$work/server.key" --client-ca-file "$work/ca.crt" \
  --service-account-key-file "$work/sa.key" --service-account-signing-key-file "$work/sa.key" --service-account-issuer https://throwaway \
  --authorization-mode Node,RBAC --service-cluster-ip-range 10.99.0.0/24 \
  --audit-policy-file "$work/audit-policy.yaml" --audit-log-path "$work/audit.log" >"$work/apiserver.log" 2>&1 &
pids=($! "${pids[@]}")

k() { # login, then kubectl arguments
  local who=$1; shift
  if [ "$who" = argo ]; then
    "$cache/kubectl" --kubeconfig /dev/null --server "https://127.0.0.1:$port" --certificate-authority "$work/ca.crt" --token "$argo_token" "$@"
  else
    "$cache/kubectl" --kubeconfig /dev/null --server "https://127.0.0.1:$port" --certificate-authority "$work/ca.crt" --client-certificate "$work/$who.crt" --client-key "$work/$who.key" "$@"
  fi
}
for i in $(seq 90); do
  k root get --raw /readyz >/dev/null 2>&1 && break
  [ "$i" = 90 ] && { tail -5 "$work/apiserver.log"; exit 1; }
  sleep 1
done

crd() { # group, plural, kind
  k root apply -f - >/dev/null <<EOF
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata: {name: $2.$1}
spec:
  group: $1
  names: {plural: $2, singular: $(echo "$3" | tr '[:upper:]' '[:lower:]'), kind: $3}
  scope: Namespaced
  versions: [{name: v1, served: true, storage: true, schema: {openAPIV3Schema: {type: object, x-kubernetes-preserve-unknown-fields: true}}}]
EOF
}
crd postgresql.cnpg.io clusters Cluster
crd example.test widgets Widget
k root create namespace argocd >/dev/null
k root create serviceaccount argocd-application-controller -n argocd >/dev/null
k root create clusterrolebinding argocd --clusterrole=cluster-admin --serviceaccount=argocd:argocd-application-controller >/dev/null
argo_token=$(k root create token argocd-application-controller -n argocd)

refused=$(k claude get namespaces 2>&1 || true)
case $refused in *Forbidden*) ok "without its binding, claude signs in and may do nothing" ;; *) bad "without its binding, claude signs in and may do nothing" ;; esac
for f in "$access"/*.yaml; do k root apply -f "$f" >/dev/null; done
check "claude signs in under its own name" "$(k claude auth whoami -o jsonpath='{.status.userInfo.username}')" claude
for _ in $(seq 30); do # the policies take a few seconds to load
  k root create clusterrolebinding probe --clusterrole=view --user=claude --dry-run=server 2>&1 >/dev/null | grep -q "sets what an agent may do" && break
  sleep 1
done

# --- what warns -------------------------------------------------------------
# Each request must succeed, show a warning, and be marked in the audit log
# under the name of its caller.
warns() { # description, login, audit user, kubectl arguments
  local what=$1 who=$2 user=$3 from out; shift 3
  from=$(($(wc -c <"$work/audit.log") + 1))
  if ! out=$(k "$who" "$@" 2>&1 >/dev/null); then bad "$what: refused: $out"; return; fi
  case $out in *"Validation failed for ValidatingAdmissionPolicy"*) ;; *) bad "$what: no warning"; return ;; esac
  sleep 0.3
  tail -c "+$from" "$work/audit.log" | jq -es --arg u "$user" 'any(.[]; .user.username == $u and .annotations["validation.policy.admission.k8s.io/validation_failure"] != null)' >/dev/null ||
    { bad "$what: not marked in the audit log for $user"; return; }
  ok "$what: allowed, warned, recorded as $user"
}
quiet() { # description, login, kubectl arguments
  local what=$1 out; shift
  if ! out=$(k "$@" 2>&1 >/dev/null); then bad "$what: refused: $out"; return; fi
  check "$what: no warning" "$out" ""
}
objects() {
  k root apply -f - >/dev/null <<'EOF'
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: data, namespace: default}
spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Gi}}}
---
apiVersion: v1
kind: PersistentVolume
metadata: {name: data}
spec: {capacity: {storage: 1Gi}, accessModes: [ReadWriteOnce], hostPath: {path: /x}}
---
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata: {name: db, namespace: default}
EOF
}
argo=system:serviceaccount:argocd:argocd-application-controller
for who in claude argo; do
  user=$who; [ "$who" = argo ] && user=$argo
  objects
  warns "delete a volume claim" $who $user delete pvc data -n default --wait=false
  warns "delete a volume" $who $user delete pv data --wait=false
  warns "delete a database" $who $user delete clusters.postgresql.cnpg.io db -n default
  warns "give the agent another role" $who $user create clusterrolebinding "extra-$who" --clusterrole=view --user=claude
  k root patch pvc/data -n default --type=merge -p '{"metadata":{"finalizers":null}}' >/dev/null 2>&1 || true
  k root patch pv/data --type=merge -p '{"metadata":{"finalizers":null}}' >/dev/null 2>&1 || true
done
warns "delete a resource type" claude claude delete crd widgets.example.test --wait=false
warns "issue a token for another identity" claude claude create token argocd-application-controller -n argocd

# --- what stays quiet -------------------------------------------------------
for who in claude argo; do
  quiet "$who creates a deployment" $who create deployment "web-$who" --image=busybox -n default
  quiet "$who scales it" $who scale deployment "web-$who" --replicas=2 -n default
  quiet "$who deletes it" $who delete deployment "web-$who" -n default
  quiet "$who creates and deletes a config map" $who create configmap "c-$who" --from-literal=a=b -n default
  quiet "$who gives an app a role" $who create rolebinding "app-$who" --clusterrole=view --serviceaccount=default:app -n default
done

# --- and nothing in the repository can refuse a request ---------------------
check "no policy can refuse a request" "$(k root get validatingadmissionpolicybindings -o json | jq -c '[.items[].spec.validationActions] | unique')/$(k root get validatingadmissionpolicies -o json | jq -c '[.items[].spec.failurePolicy] | unique')" '[["Warn","Audit"]]/["Ignore"]'

[ $failed = 0 ] && echo "all passed"
exit $failed
