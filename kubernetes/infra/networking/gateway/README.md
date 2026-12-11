# LAN gateway

The Cilium Gateway API terminates public ACME certificates for Grafana, Hubble, infra-portal, kaizen-ingest, and the OpenTelemetry collector on the LAN. MetalLB assigns `192.168.1.244` to the generated LoadBalancer Service. DNS-only `A` records for `grafana.lab.pragalva.me` and `hubble.lab.pragalva.me` point to that address.

The Gateway uses the `metallb.universe.tf` annotation prefix required by the installed MetalLB `v0.14.5` controller.

The Gateway routes to the `kps-grafana`, `hubble-ui`, and `infra-portal` Services through explicit cross-namespace grants. The infra-portal grant lives beside the workload in `kubernetes/apps/infra-portal/`, so it is created with its namespace; infra-portal is ClusterIP only and has no `.lab` DNS record, so it is reached through the tunnel. Grafana keeps its LoadBalancer address, `192.168.1.242`, as the compatibility and rollback path. The `hubble-ui` Service is ClusterIP only: on the LAN, Hubble is reached through `hubble.lab.pragalva.me` on the Gateway.

`ingest.lab.pragalva.me` has its own HTTPS listener, `https-ingest`, and its own certificate, `kaizen-ingest-tls` (`certificate-ingest.yaml`), so it never reissues `lan-services-tls`. The listener was added only after that Secret existed: a listener that points at a missing Secret can affect the shared 443 listener. The HTTPRoute sends `/v1/`, `/healthz` and `/readyz` to the `kaizen-ingest` Service; `/metrics` is not routed. The grant lives in `kubernetes/apps/kaizen-ingest/`. The name has no DNS record: LAN clients pin the address, for example `curl --resolve ingest.lab.pragalva.me:443:192.168.1.244`. See [ADR 0010](../../../../docs/decisions/0010-kaizen-ingest-gateway.md).

`otel.lab.pragalva.me` follows the same pattern for the OpenTelemetry collector, with listener `https-otel` and certificate `otel-collector-tls` (`certificate-otel.yaml`). The listener was added only after that Secret existed. The HTTPRoute sends only `/v1/traces`, `/v1/metrics` and `/v1/logs` to the `otel-collector` Service on port 4318. The grant lives in `kubernetes/infra/observability/otel-collector/resources/`. The ProBook maps the name in `/etc/hosts`. See [ADR 0012](../../../../docs/decisions/0012-hermes-telemetry.md).

## Verification

```bash
kubectl -n gateway-system get gateway,httproute,certificate
kubectl -n monitoring get referencegrant allow-grafana-route
kubectl -n kube-system get referencegrant allow-hubble-route
kubectl -n gateway-system get certificate kaizen-ingest-tls
kubectl -n kaizen-ingest get referencegrant allow-kaizen-ingest-route
kubectl -n gateway-system get certificate otel-collector-tls
kubectl -n otel-collector get referencegrant allow-otel-collector-route
curl -I http://grafana.lab.pragalva.me
curl -I https://grafana.lab.pragalva.me
curl -I https://hubble.lab.pragalva.me
curl -sS --resolve ingest.lab.pragalva.me:443:192.168.1.244 https://ingest.lab.pragalva.me/healthz
curl -sS -o /dev/null -w '%{http_code}\n' --resolve otel.lab.pragalva.me:443:192.168.1.244 -X POST https://otel.lab.pragalva.me/v1/metrics
```

The HTTP request must redirect to HTTPS, every HTTPS request must validate without `--insecure`, and all route conditions must be `Accepted=True` and `ResolvedRefs=True`. The unauthenticated push to `otel.lab.pragalva.me` must return `401`.

## Rollback

Revert the Gateway manifests and `gatewayAPI.enabled` value through Git. Remove the DNS records after Argo reconciles the revert. Grafana remains reachable at `http://192.168.1.242` throughout. Hubble has no direct address; while the Gateway is down, use `kubectl -n kube-system port-forward svc/hubble-ui 12000:80`.
