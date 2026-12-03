# apps

The workloads that run on top of the platform. Each app is its own folder, with its manifests and any encrypted secrets it needs co-located inside it.

New workloads are added as new folders here, which is what lets the cluster grow without touching the platform layer.

- [`infra-portal/`](./infra-portal) member profiles and blogs at `infra.pragalva.me`, built from the [infra-portal](https://github.com/PragalvaXFREZ/infra-portal) repository.
- [`kaizen-ingest/`](./kaizen-ingest) write gateway behind the LAN Gateway that mirrors the Hermes planning log into the `kaizen` database. The image is built from `kaizen-ingest/image/`.
- [`showcase/`](./showcase) public evidence producers, including durable snapshots and aggregate traffic streams.
