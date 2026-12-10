# LAN gateway

The Cilium Gateway API terminates public ACME certificates for Grafana, Hubble, infra-portal, and kaizen-ingest on the LAN. MetalLB assigns `192.168.1.244` to the generated LoadBalancer Service. DNS-only `A` records for `grafana.lab.pragalva.me` and `hubble.lab.pragalva.me` point to that address.

The Gateway uses the `metallb.universe.tf` annotation prefix required by the installed MetalLB `v0.14.5` controller.

The Gateway routes to the `kps-grafana`, `hubble-ui`, and `infra-portal` Services through explicit cross-namespace grants. The infra-portal grant lives beside the workload in `kubernetes/apps/infra-portal/`, so it is created with its namespace; infra-portal is ClusterIP only and has no `.lab` DNS record, so it is reached through the tunnel. Grafana keeps its LoadBalancer address, `192.168.1.242`, as the compatibility and rollback path. The `hubble-ui` Service is ClusterIP only: on the LAN, Hubble is reached through `hubble.lab.pragalva.me` on the Gateway.

`ingest.lab.pragalva.me` has its own HTTPS listener, `https-ingest`, and its own certificate, `kaizen-ingest-tls` (`certificate-ingest.yaml`), so it never reissues `lan-services-tls`. The listener was added only after that Secret existed: a listener that points at a missing Secret can affect the shared 443 listener. The HTTPRoute sends `/v1/`, `/healthz` and `/readyz` to the `kaizen-ingest` Service; `/metrics` is not routed. The grant lives in `kubernetes/apps/kaizen-ingest/`. The name has no DNS record: LAN clients pin the address, for example `curl --resolve ingest.lab.pragalva.me:443:192.168.1.244`. See [ADR 0010](../../../../docs/decisions/0010-kaizen-ingest-gateway.md).

## Verification

```bash
kubectl -n gateway-system get gateway,httproute,certificate
kubectl -n monitoring get referencegrant allow-grafana-route
kubectl -n kube-system get referencegrant allow-hubble-route
kubectl -n gateway-system get certificate kaizen-ingest-tls
kubectl -n kaizen-ingest get referencegrant allow-kaizen-ingest-route
curl -I http://grafana.lab.pragalva.me
curl -I https://grafana.lab.pragalva.me
curl -I https://hubble.lab.pragalva.me
curl -sS --resolve ingest.lab.pragalva.me:443:192.168.1.244 https://ingest.lab.pragalva.me/healthz
```

The HTTP request must redirect to HTTPS, every HTTPS request must validate without `--insecure`, and all route conditions must be `Accepted=True` and `ResolvedRefs=True`.

## Rollback

Revert the Gateway manifests and `gatewayAPI.enabled` value through Git. Remove the DNS records after Argo reconciles the revert. Grafana remains reachable at `http://192.168.1.242` throughout. Hubble has no direct address; while the Gateway is down, use `kubectl -n kube-system port-forward svc/hubble-ui 12000:80`.
