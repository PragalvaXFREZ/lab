# LAN gateway

The Cilium Gateway API terminates public ACME certificates for Grafana, Hubble, and infra-portal on the LAN. MetalLB assigns `192.168.1.244` to the generated LoadBalancer Service. DNS-only `A` records for `grafana.lab.pragalva.me` and `hubble.lab.pragalva.me` point to that address.

The Gateway uses the `metallb.universe.tf` annotation prefix required by the installed MetalLB `v0.14.5` controller.

The Gateway routes to the `kps-grafana`, `hubble-ui`, and `infra-portal` Services through explicit cross-namespace grants. The infra-portal grant lives beside the workload in `kubernetes/apps/infra-portal/`, so it is created with its namespace; infra-portal is ClusterIP only and has no `.lab` DNS record, so it is reached through the tunnel. The Grafana and Hubble LoadBalancer types and direct addresses stay unchanged as the compatibility and rollback path.

`certificate-ingest.yaml` issues `kaizen-ingest-tls` for `ingest.lab.pragalva.me`, separate from `lan-services-tls` so that it never reissues the shared certificate. No listener uses it yet. A listener that points at a Secret that does not exist can affect the shared 443 listener, so the `https-ingest` listener and its HTTPRoute are added in a later change, after this Secret exists. See [ADR 0010](../../../../docs/decisions/0010-kaizen-ingest-gateway.md).

## Verification

```bash
kubectl -n gateway-system get gateway,httproute,certificate
kubectl -n monitoring get referencegrant allow-grafana-route
kubectl -n kube-system get referencegrant allow-hubble-route
kubectl -n gateway-system get certificate kaizen-ingest-tls
curl -I http://grafana.lab.pragalva.me
curl -I https://grafana.lab.pragalva.me
curl -I https://hubble.lab.pragalva.me
```

The HTTP request must redirect to HTTPS, every HTTPS request must validate without `--insecure`, and all route conditions must be `Accepted=True` and `ResolvedRefs=True`.

## Rollback

Revert the Gateway manifests and `gatewayAPI.enabled` value through Git. Remove the DNS records after Argo reconciles the revert. Grafana remains reachable at `http://192.168.1.242` and Hubble remains reachable at `http://192.168.1.243` throughout the migration.
