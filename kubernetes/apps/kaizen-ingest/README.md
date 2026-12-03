# kaizen-ingest

A small write gateway in front of the `kaizen` database in the shared [PostgreSQL cluster](../../infra/storage/postgres/).
The ProBook mirror sends the Hermes planning log here, and the phone sends its inbox entries. The source code and the
image build are in [`image/`](./image). [ADR 0010](../../../docs/decisions/0010-kaizen-ingest-gateway.md) records why
it exists and what the ProBook token can do.

## Request path

```
ProBook mirror -> LAN 192.168.1.244:443 -> Cilium Gateway (ingest.lab.pragalva.me) -> Service kaizen-ingest:80 -> pod :8000 -> postgres-rw.postgres.svc:5432/kaizen
```

There is no public route and no DNS record. Clients pin the address:
`curl --resolve ingest.lab.pragalva.me:443:192.168.1.244 https://ingest.lab.pragalva.me/...`.

## Files

| File | Purpose |
| --- | --- |
| `namespace.yaml` | The `kaizen-ingest` namespace. Sync wave -1. |
| `sealedsecret-db.yaml` | `DATABASE_URL` of role `kaizen_ingest`. The same password is sealed in `kubernetes/infra/storage/postgres/sealedsecret-kaizen-ingest-role.yaml`. |
| `sealedsecret-tokens.yaml` | `TOKEN_SHA256_HERMES_LOG`, `TOKEN_SHA256_PHONE`: the hex SHA-256 of each source token. The tokens are not in the cluster. |
| `migrate-job.yaml` | Applies `image/migrations/*.sql` as an Argo CD Sync hook. Sync wave 1. |
| `deployment.yaml` | The gateway and its Service, on the Nitro next to the PostgreSQL primary. Sync wave 2. |
| `network-policy.yaml` | Default deny for every pod in the namespace, with the flows below allowed. |
| `reference-grant.yaml` | Lets the HTTPRoute in `gateway-system` reach the Service. |
| `service-monitor.yaml` | Prometheus scrapes `/metrics` every 30 seconds. |
| `prometheus-rule.yaml` | `KaizenIngestStale`, `KaizenIngestNoSuccessSeries`, `KaizenIngestConflict`. |

Outside this folder: the role, the `Database` resource and the ingress rule in `kubernetes/infra/storage/postgres/`, and
the listener, certificate and HTTPRoute in `kubernetes/infra/networking/gateway/`. Those go live when they merge. This
folder goes live only when its Application is synced.

## Wire contract

Every write takes `Authorization: Bearer <token>` and a JSON body of at most 2 MB. No token or an unknown token: `401`.
A token used on another source's endpoint, or with another `source` in the body: `403`. Nothing is written in either case.

| Endpoint | Source | Does |
| --- | --- | --- |
| `POST /v1/lines` | `hermes-log` | Appends up to 500 lines of one `.jsonl` file. Key `(source, file, line_no)`. Same key and hash: `duplicate`. Same key, other hash: `conflict`, not written, counted. Reply `{"inserted","duplicate","conflict"}`. |
| `PUT /v1/docs` | `hermes-log` | Stores a new version of a file that is rewritten whole, unless the newest version has the same SHA-256. Reply `{"result":"stored"/"unchanged","sha256"}`. |
| `POST /v1/manifest` | `hermes-log` | End of a mirror cycle. The server recomputes each file's line count and the SHA-256 of its lines joined with `\n` (each line ends with one), and each document's newest hash. Only a full match sets the last success time. Reply `{"reconciled","mismatches"}`. |
| `POST /v1/inbox` | `phone` | The kaizen-box inbox envelope. One ack per entry: `appended`, `duplicate`, or `rejected` with a `reason`. An accepted call sets the phone's last success time. |
| `GET /healthz`, `GET /readyz` | none | Process alive; database reachable. |
| `GET /metrics` | none | Not routed on the Gateway. `kaizen_ingest_last_success_timestamp_seconds{source}` is read from the database at each scrape, so it survives a restart. |

Tables: `raw.line`, `raw.doc_version`, `raw.inbox`, `raw.manifest`, `raw.source_status` (`image/migrations/001_raw.sql`).
The `kaizen_ingest` role owns them and has revoked UPDATE, DELETE and TRUNCATE on them from itself, except UPDATE on
`raw.source_status`. An owner can grant itself those rights again, so this stops a code mistake, not the owner.

## Allowed flows

| From | To | Port |
| --- | --- | --- |
| Gateway (`ingress` identity) | gateway pod | 8000 |
| Prometheus (`monitoring`) | gateway pod | 8000 |
| gateway pod, migration job | kube-dns | 53 |
| gateway pod, migration job | PostgreSQL instances (`postgres` namespace) | 5432 |

## Alerts

All three watch source `hermes-log` only, because the phone sends nothing yet. All are `warning`, so they reach Discord.

- `KaizenIngestStale`: last success older than 20 minutes for 5 minutes. The mirror runs every 5 minutes.
- `KaizenIngestNoSuccessSeries`: no last-success series for 20 minutes. The gateway is down, cannot read the database, or no cycle has reconciled yet. After the first sync it fires until the mirror is installed.
- `KaizenIngestConflict`: a stored line came back with another hash in the last hour.

## Release

1. A merge to `main` that changes `image/` runs `.github/workflows/kaizen-ingest.yaml`. Its summary prints
   `ghcr.io/pragalvaxfrez/kaizen-ingest:sha-<short>@sha256:<digest>`.
2. Put that reference in `deployment.yaml` and `migrate-job.yaml`, in one pull request.
3. After merge, sync the Application. Argo CD runs the migration hook and then rolls the Deployment.

## Secrets

The source tokens live outside every repository, in `~/.config/devata/kaizen-ingest/` (mode 600). Seal only their hashes:

```bash
D=~/.config/devata/kaizen-ingest
kubectl create secret generic kaizen-ingest-tokens -n kaizen-ingest --dry-run=client -o yaml \
  --from-file=TOKEN_SHA256_HERMES_LOG=<(tr -d '\n' < "$D/hermes-log.token" | shasum -a 256 | cut -d' ' -f1 | tr -d '\n') \
  --from-file=TOKEN_SHA256_PHONE=<(tr -d '\n' < "$D/phone.token" | shasum -a 256 | cut -d' ' -f1 | tr -d '\n') \
  | kubeseal --context pragalva@devata --format yaml > sealedsecret-tokens.yaml
```

A new database password is sealed twice in one pull request: the `basic-auth` Secret in `postgres` and `DATABASE_URL`
here. After sealing, bump `kaizen-ingest.pragalva.me/secrets-revision` in `deployment.yaml`.

## Verification

```bash
kubectl --context pragalva@devata -n kaizen-ingest get pods,job,svc
kubectl --context pragalva@devata -n kaizen-ingest logs job/kaizen-ingest-migrate
curl -sS --resolve ingest.lab.pragalva.me:443:192.168.1.244 https://ingest.lab.pragalva.me/readyz
# Must be 401 and write nothing:
curl -sS -o /dev/null -w '%{http_code}\n' --resolve ingest.lab.pragalva.me:443:192.168.1.244 \
  -X POST -H 'Content-Type: application/json' -d '{"source":"hermes-log","file":"x.jsonl","rows":[{"line_no":1,"raw":"x"}]}' \
  https://ingest.lab.pragalva.me/v1/lines
# Must be 404: /metrics is not routed.
curl -sS -o /dev/null -w '%{http_code}\n' --resolve ingest.lab.pragalva.me:443:192.168.1.244 https://ingest.lab.pragalva.me/metrics
```

## Rollback

Delete the Application (it has no automated sync), then revert the pull request. The `kaizen` database stays: the
`Database` resource has `databaseReclaimPolicy: retain` and Argo CD never prunes it.
