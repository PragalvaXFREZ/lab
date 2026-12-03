# 0010 - kaizen-ingest gateway and a scoped token on the ProBook

- Status: accepted
- Date: 2026-12-04
- Amends: the last consequence of [0005](./0005-probook-leaves-the-cluster.md), "It holds no devata credentials"

## Context

Hermes writes its daily planning log on the ProBook, a host outside devata ([0005](./0005-probook-leaves-the-cluster.md)). The log is a set of append-only `.jsonl` files and a few files that Hermes rewrites whole. A copy in PostgreSQL on devata lets the weekly numbers be computed and checked away from the ProBook, and the nightly logical backup ([0008](./0008-alerting-and-a-postgres-foundation.md)) then covers it.

The copy must travel from the ProBook to devata. The ProBook must not hold a credential that can reach the Kubernetes API, the Talos API, or the database directly.

Three routes were open:

- The LAN Gateway at `192.168.1.244`, with a new `.lab` hostname. All of it is in Git. The ProBook already reaches this address over HTTPS.
- A Cloudflare Tunnel hostname. That makes a write endpoint public, and its route is set in the Cloudflare dashboard, not in Git.
- Tailscale. The tailnet admits only the Talos and Kubernetes API ports to the nodes ([0009](./0009-tailscale-remote-access.md)), and 0009 forbids an operator, so no pod is reachable on the tailnet.

A small Python gateway and a small Go gateway were built and measured side by side before this choice. Both met the need by a wide margin. The Python one was chosen because it matches infra-portal: the same FastAPI, psycopg, uv and pytest tooling.

## Decision

Run `kaizen-ingest`, a small HTTP gateway in its own namespace, in front of a `kaizen` database in the shared `postgres` cluster.

- It is reachable only through the LAN Gateway at `https://ingest.lab.pragalva.me`, on its own listener and certificate. It has no Cloudflare route and no DNS record; clients pin the address.
- Each source has one bearer token: `hermes-log` for the ProBook mirror and `phone` for the phone inbox. The cluster stores only the SHA-256 of each token. A token works only on its own source's endpoints.
- The gateway writes `raw` tables that are append-only for its role: insert and select, no update or delete, except the one-row-per-source success time.
- `/metrics` is not routed on the Gateway. Only Prometheus can reach it.

The ProBook holds exactly one devata credential: the `hermes-log` token, in a file readable only by the `hermes` user. That token can:

- append lines and new document versions for source `hermes-log`, and send its manifest, through `ingest.lab.pragalva.me` only.

It cannot read rows back, change or delete a stored row, write as `phone`, reach the Kubernetes API, the Talos API or PostgreSQL, or be used from outside the LAN. This is the exception to 0005. The ProBook still holds no Kubernetes, Talos or database credential.

## Consequences

- A stolen `hermes-log` token lets a LAN host add rows that look like they came from the mirror. It cannot remove or rewrite what is stored. A changed line is refused and counted (`KaizenIngestConflict`). Rotation is one new SealedSecret and one file on the ProBook.
- The write path depends on the ProBook reaching `192.168.1.244` on the LAN. The ProBook reaches it from its old-subnet address; if MetalLB moves to another subnet, the mirror moves with it or stops, and `KaizenIngestStale` reports it.
- The `kaizen` database adds a role, a `Database` resource and an ingress rule to the shared cluster. The nightly dump covers it with no change.
- Images build only on `main`, so a new gateway version is two pull requests: the image source, then the digest pin.
