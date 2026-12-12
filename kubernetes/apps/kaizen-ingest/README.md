# kaizen-ingest

A small write gateway in front of the `kaizen` database in the shared [PostgreSQL cluster](../../infra/storage/postgres/).
The ProBook mirror sends the Hermes planning log here, a second copy of that mirror sends run telemetry (which job
runs and model requests failed, and why), and the phone sends its inbox entries. The source code and the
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
| `sealedsecret-db.yaml` | Secret `kaizen-ingest-db`: `DATABASE_URL` of role `kaizen_ingest`, the database owner. Only the migration job reads it. The same password is sealed in `kubernetes/infra/storage/postgres/sealedsecret-kaizen-ingest-role.yaml`. |
| `sealedsecret-app-db.yaml` | Secret `kaizen-ingest-app-db`: `DATABASE_URL` of role `kaizen_ingest_app`. Only the gateway reads it. The same password is sealed in `kubernetes/infra/storage/postgres/sealedsecret-kaizen-ingest-app-role.yaml`. |
| `sealedsecret-tokens.yaml` | `TOKEN_SHA256_HERMES_LOG`, `TOKEN_SHA256_PHONE` and `TOKEN_SHA256_HERMES_TELEMETRY`: the hex SHA-256 of each source token. The tokens are not in the cluster. A source whose key is missing does not exist: its token is refused like any unknown one. |
| `migrate-job.yaml` | Applies `image/migrations/*.sql` as role `kaizen_ingest`, then sets the grants of `kaizen_ingest_app` and of the dashboard role `grafana_kaizen`. Argo CD Sync hook, sync wave 1. |
| `deployment.yaml` | The gateway and its Service, on the Nitro next to the PostgreSQL primary. Sync wave 2. |
| `network-policy.yaml` | Default deny for every pod in the namespace, with the flows below allowed. |
| `reference-grant.yaml` | Lets the HTTPRoute in `gateway-system` reach the Service. |
| `service-monitor.yaml` | Prometheus scrapes `/metrics` every 30 seconds. |
| `prometheus-rule.yaml` | `KaizenIngestStale`, `KaizenIngestNoSuccessSeries`, `KaizenIngestConflict`, `KaizenTelemetryStale`. |
| `dashboard-run-results.yaml` | The Grafana dashboard "Hermes run results", as a ConfigMap that Grafana's sidecar loads into the Hermes folder. |

Outside this folder: the roles, the `Database` resource and the ingress rules in `kubernetes/infra/storage/postgres/`,
Grafana's data source in `kubernetes/infra/observability/kps/secrets/`,
and the listener, certificate and HTTPRoute in `kubernetes/infra/networking/gateway/`. Those go live when they merge. This folder goes live only
when its Application is synced.

## Wire contract

Every write takes `Authorization: Bearer <token>` and a JSON body of at most 2 MB. No token or an unknown token: `401`.
A token used on another source's endpoint, or with another `source` in the body: `403`. Nothing is written in either case.

| Endpoint | Source | Does |
| --- | --- | --- |
| `POST /v1/lines` | `hermes-log`, `hermes-telemetry` | Appends up to 500 lines of one `.jsonl` file, byte for byte, also a line that is not valid JSON. Key `(source, file, line_no)`. Same key and hash: `duplicate`. Same key, other hash: `conflict`, not written, counted. Reply `{"inserted","duplicate","conflict"}`. |
| `PUT /v1/docs` | `hermes-log`, `hermes-telemetry` | Stores a new version of a file that is rewritten whole, unless the newest version has the same SHA-256. Reply `{"result":"stored"/"unchanged","sha256"}`. |
| `POST /v1/manifest` | `hermes-log`, `hermes-telemetry` | End of a mirror cycle. The server recomputes each file's line count and the SHA-256 of its lines joined with `\n` (each line ends with one), and each document's newest hash. A stored file or document that the manifest does not list is a mismatch, and a manifest that lists nothing never reconciles. Only a full match sets the last success time. Reply `{"reconciled","mismatches"}`; the mismatches show stored line counts and hashes. |
| `POST /v1/inbox` | `phone` | The kaizen-box inbox envelope. One ack per entry: `appended`, `duplicate`, or `rejected` with a `reason`. An accepted call sets the phone's last success time. |
| `GET /healthz`, `GET /readyz` | none | Process alive; database reachable. |
| `GET /metrics` | none | Not routed on the Gateway. `kaizen_ingest_last_success_timestamp_seconds{source}` and `kaizen_ingest_unparsed_lines{source}` (stored lines that are not valid jsonb) are read from the database at each scrape, so they survive a restart. |

The two mirror sources share these three endpoints and nothing else. Each is stored, reconciled and timed under its
own name: a token writes only as its own source, a manifest is checked only against that source's files, and a
success is recorded only for that source. A problem in one never marks or stops the other.

## Run telemetry (source `hermes-telemetry`)

Three append-only files, written on the ProBook from what Hermes keeps about its own job runs and model requests
(the code and what each line holds are in the private `hermes-kaizen` repository, `hermes/telemetry/`).
[ADR 0014](../../../docs/decisions/0014-run-telemetry-through-kaizen-ingest.md) records why they come this way and
what may leave the ProBook.

| File | One line is | View (`image/migrations/004_telemetry.sql`) |
| --- | --- | --- |
| `log/run-failures.jsonl` | a job run that did not complete: status, class, owner, one line of the error. One more line if Hermes later changes the run's status | `fact.run_failure`, `fact.run_outcome` |
| `log/run-totals.jsonl` | 15 minutes: per job, runs ended and how | `fact.run_period`, `fact.run_total` |
| `log/provider-totals.jsonl` | 15 minutes: per provider, model and outcome, requests and tokens | `fact.provider_period`, `fact.provider_total` |

The views store nothing. A blank or torn line is skipped, a value of the wrong type reads as null, and a period that
was written twice counts once (the later line wins). Job names are in these rows. They are data in the database, and
no name, error line or job id belongs in this repository: tests and examples use made-up ones.

Not built yet: alerts on a job that keeps failing.

### Dashboard

"Hermes run results" (`/d/hermes-runs`, folder Hermes) shows the runs that did not complete with class, owner and line,
the totals per job, and the provider tables. It is the one place outside the database where job names appear.

- **Role.** Grafana logs in as `grafana_kaizen`, declared in `kubernetes/infra/storage/postgres/`. The migration job
  has `READER_ROLE` set, so every run sets that role's rights to SELECT on the six views above and nothing else. It
  cannot read schema `raw` or `mart`, or the planning views of schema `fact`. The role may open four connections.
- **Data source.** The Secret `grafana-kaizen-datasource` in `monitoring` holds one provisioning file, sealed whole
  because the password is inside it. Grafana's data source sidecar loads it without a restart. Its content, without
  the password:

  ```yaml
  apiVersion: 1
  datasources:
    - name: Kaizen run results
      uid: kaizen-postgres
      type: grafana-postgresql-datasource
      access: proxy
      url: postgres-rw.postgres.svc:5432
      user: grafana_kaizen
      isDefault: false
      editable: false
      jsonData:
        database: kaizen
        sslmode: require
        maxOpenConns: 2
        maxIdleConns: 1
        maxIdleConnsAuto: false
        connMaxLifetime: 600
        timescaledb: false
      secureJsonData:
        password: "<the role's password>"
  ```

- **A broken file stops Grafana from starting.** Grafana reads every file in its data source folder at startup. Keep
  the file valid YAML with this `uid` and no `isDefault: true`.
- **Anyone who can sign in to Grafana and use Explore can run SQL as this role.** That is why the role is this
  narrow.

Tables: `raw.line`, `raw.doc_version`, `raw.inbox`, `raw.manifest`, `raw.source_status` (`image/migrations/001_raw.sql`).
Role `kaizen_ingest` owns them, and only the migration job logs in as it. The gateway logs in as `kaizen_ingest_app`,
which owns nothing. After every run the migration job sets its rights on schema `raw` to SELECT and INSERT, plus UPDATE
on `raw.source_status`, with no grant option. It cannot update, delete, truncate, alter or drop a raw table, or grant
itself a right.

## Allowed flows

| From | To | Port |
| --- | --- | --- |
| Gateway (`ingress` identity) | gateway pod | 8000 |
| Prometheus (`monitoring`) | gateway pod | 8000 |
| gateway pod, migration job | kube-dns | 53 |
| gateway pod, migration job | PostgreSQL instances (`postgres` namespace) | 5432 |

These policies stop a pod in another namespace from reaching the gateway pod or the Service directly. They do not stop
it from reaching the LAN Gateway address `192.168.1.244`, like any LAN client; such a pod can reach `/v1/` there, and the
token is what refuses its writes.

## Alerts

All three watch source `hermes-log` only, because the phone sends nothing yet. All are `warning`, so they reach Discord.

- `KaizenIngestStale`: last success older than 20 minutes for 5 minutes. The mirror runs every 5 minutes. The rule takes
  `max by (source)`, so a gateway pod restart or rollout does not reset it.
- `KaizenIngestNoSuccessSeries`: no last-success series for 20 minutes. The gateway is down, cannot read the database, or
  no cycle has reconciled yet. It fires 20 minutes after the first sync unless a mirror cycle has reconciled by then.
  If the mirror and its backfill cannot be done in that time, create an Alertmanager silence for
  `alertname=KaizenIngestNoSuccessSeries` before the sync, and expire it after the first reconciled cycle.
- `KaizenIngestConflict`: a stored line came back with another hash in the last hour.

## Release

1. A merge to `main` that changes `image/` runs `.github/workflows/kaizen-ingest.yaml`. Its summary prints
   `ghcr.io/pragalvaxfrez/kaizen-ingest:sha-<short>@sha256:<digest>`.
2. Put that reference in `deployment.yaml` and `migrate-job.yaml`, in one pull request.
3. After merge, sync the Application. Argo CD runs the migration hook (log ends `applied N migration(s)`) and then rolls
   the Deployment.

## Secrets

The source tokens live outside every repository, in `~/.config/devata/kaizen-ingest/` (mode 600). Seal only their hashes:

```bash
D=~/.config/devata/kaizen-ingest
kubectl create secret generic kaizen-ingest-tokens -n kaizen-ingest --dry-run=client -o yaml \
  --from-file=TOKEN_SHA256_HERMES_LOG=<(tr -d '\n' < "$D/hermes-log.token" | shasum -a 256 | cut -d' ' -f1 | tr -d '\n') \
  --from-file=TOKEN_SHA256_PHONE=<(tr -d '\n' < "$D/phone.token" | shasum -a 256 | cut -d' ' -f1 | tr -d '\n') \
  --from-file=TOKEN_SHA256_HERMES_TELEMETRY=<(tr -d '\n' < "$D/hermes-telemetry.token" | shasum -a 256 | cut -d' ' -f1 | tr -d '\n') \
  | kubeseal --context pragalva@devata --format yaml > sealedsecret-tokens.yaml
```

Each role password (`db-password` for `kaizen_ingest`, `app-db-password` for `kaizen_ingest_app`, both in the same
folder) is sealed twice in one pull request: the `basic-auth` Secret in `postgres` and the `DATABASE_URL` here. Strip the
file's trailing newline the same way for both seals. For example, for the gateway role:

```bash
D=~/.config/devata/kaizen-ingest
umask 077; openssl rand -hex 32 > "$D/app-db-password"
kubectl create secret generic kaizen-ingest-app-role -n postgres --type=kubernetes.io/basic-auth --dry-run=client -o yaml \
  --from-literal=username=kaizen_ingest_app --from-file=password=<(tr -d '\n' < "$D/app-db-password") \
  | kubeseal --context pragalva@devata --format yaml > ../../infra/storage/postgres/sealedsecret-kaizen-ingest-app-role.yaml
kubectl create secret generic kaizen-ingest-app-db -n kaizen-ingest --dry-run=client -o yaml \
  --from-file=DATABASE_URL=<(printf 'postgresql://kaizen_ingest_app:%s@postgres-rw.postgres.svc:5432/kaizen?sslmode=require' "$(tr -d '\n' < "$D/app-db-password")") \
  | kubeseal --context pragalva@devata --format yaml > sealedsecret-app-db.yaml
```

After sealing, bump `kaizen-ingest.pragalva.me/secrets-revision` in `deployment.yaml`.

The dashboard role's password (`grafana-reader-password`, same folder) is sealed twice too: the `basic-auth` Secret in
`postgres`, and Grafana's data source file. Write the file above with the password to a private folder first, and delete
it after sealing:

```bash
D=~/.config/devata/kaizen-ingest
kubectl create secret generic grafana-kaizen-role -n postgres --type=kubernetes.io/basic-auth --dry-run=client -o yaml \
  --from-literal=username=grafana_kaizen --from-file=password=<(tr -d '\n' < "$D/grafana-reader-password") \
  | kubeseal --context pragalva@devata --format yaml > ../../infra/storage/postgres/sealedsecret-grafana-kaizen-role.yaml
kubectl create secret generic grafana-kaizen-datasource -n monitoring --dry-run=client -o yaml \
  --from-file=kaizen-postgres.yaml="$PRIVATE_DIR/kaizen-postgres.yaml" \
  | kubectl label --local -f - grafana_datasource=1 --dry-run=client -o yaml \
  | kubeseal --context pragalva@devata --format yaml > ../../infra/observability/kps/secrets/grafana-kaizen-datasource.yaml
```

Neither needs a `secrets-revision` bump: the operator and Grafana's sidecar both pick the new Secret up.

## Verification

```bash
kubectl --context pragalva@devata -n kaizen-ingest get pods,job,svc
kubectl --context pragalva@devata -n kaizen-ingest logs job/kaizen-ingest-migrate
kubectl --context pragalva@devata -n gateway-system get certificate kaizen-ingest-tls
curl -sS --resolve ingest.lab.pragalva.me:443:192.168.1.244 https://ingest.lab.pragalva.me/readyz
# Must be 401 and write nothing:
curl -sS -o /dev/null -w '%{http_code}\n' --resolve ingest.lab.pragalva.me:443:192.168.1.244 \
  -X POST -H 'Content-Type: application/json' -d '{"source":"hermes-log","file":"x.jsonl","rows":[{"line_no":1,"raw":"x"}]}' \
  https://ingest.lab.pragalva.me/v1/lines
# Must be 404: /metrics is not routed.
curl -sS -o /dev/null -w '%{http_code}\n' --resolve ingest.lab.pragalva.me:443:192.168.1.244 https://ingest.lab.pragalva.me/metrics
```

## Rollback

Revert the pull requests that added the app, the route and the Application. Argo CD then prunes the app (automated sync with prune is on). The `kaizen` database stays: the
`Database` resource has `databaseReclaimPolicy: retain` and Argo CD never prunes it.
