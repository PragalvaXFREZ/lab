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

- Its only route is the LAN Gateway at `https://ingest.lab.pragalva.me`, on its own listener and certificate. It has no DNS record; clients pin the address. Git holds no Cloudflare Tunnel route for it, but tunnel routes are set in the Cloudflare dashboard, so this also depends on no dashboard route pointing this hostname at the Gateway.
- The certificate merges first. The listener and the HTTPRoute merge in a second change, after the certificate Secret exists and the app is Healthy, because a listener whose Secret does not exist yet can affect the shared 443 listener.
- Each source has one bearer token: `hermes-log` for the ProBook mirror and `phone` for the phone inbox. The cluster stores only the SHA-256 of each token. A token works only on its own source's endpoints.
- Two database roles. `kaizen_ingest` owns the database, and only the migration job logs in as it. The gateway logs in as `kaizen_ingest_app`, which owns nothing and has SELECT and INSERT on the `raw` tables, plus UPDATE on the one-row-per-source success time, with no grant option. It cannot update, delete, alter or drop a raw table, or grant itself a right.
- `/metrics` is not routed on the Gateway. Only Prometheus can reach it.
- Network policy admits only the Gateway and Prometheus to the gateway pod. A pod in another namespace cannot reach the pod or its Service directly, but it can reach the LAN Gateway address like any LAN client, and there it needs a token.

The ProBook holds exactly one devata credential: the `hermes-log` token, in `/etc/kaizen-mirror/token`, owned by root with mode 600. systemd gives it to the `kaizen-mirror` service user as a credential; the `hermes` user cannot read it. That token can:

- append lines and new document versions for source `hermes-log`, and send its manifest, through `ingest.lab.pragalva.me` only.

It cannot read row contents back, but the manifest reply shows the stored line count and hash of each file and the newest hash of each document. It cannot change or delete a stored row, write as `phone`, or reach the Kubernetes API, the Talos API or PostgreSQL. It works from any host that reaches the LAN Gateway: the LAN, and pods in the cluster. This is the exception to 0005. The ProBook still holds no Kubernetes, Talos or database credential.

## Consequences

- A stolen `hermes-log` token lets a LAN host or a pod in the cluster add rows that look like they came from the mirror, and learn the stored line counts and hashes from the manifest reply. It cannot remove or rewrite what is stored. A changed line is refused and counted (`KaizenIngestConflict`). Rotation is one new SealedSecret and one file on the ProBook.
- The write path depends on the ProBook reaching `192.168.1.244` on the LAN. The ProBook reaches it from its old-subnet address; if MetalLB moves to another subnet, the mirror moves with it or stops, and `KaizenIngestStale` reports it.
- The `kaizen` database adds a role, a `Database` resource and an ingress rule to the shared cluster. The nightly dump covers it with no change.
- Images build only on `main`, so a new gateway version is two pull requests: the image source, then the digest pin.
