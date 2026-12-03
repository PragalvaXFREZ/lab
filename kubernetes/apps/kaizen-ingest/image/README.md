# kaizen-ingest image

Source of the `ghcr.io/pragalvaxfrez/kaizen-ingest` image: an authenticated, append-only HTTP gateway that writes the
Hermes planning log and the phone inbox into the `kaizen` database on devata. The Kubernetes manifests, the wire contract
and the release steps live in `kubernetes/apps/kaizen-ingest/`, one level up.

| Path | Purpose |
| --- | --- |
| `src/kaizen_ingest/main.py` | The FastAPI app (`create_app`), run with `uvicorn --factory`. |
| `src/kaizen_ingest/migrate.py` | `python -m kaizen_ingest.migrate`: applies `migrations/NNN_*.sql` in name order, each once, recorded in `public.kaizen_migrations` with its SHA-256. An applied file that changes stops the run; add a new file instead. |
| `migrations/001_raw.sql` | The append-only `raw` schema. `002_fact.sql` and `003_mart.sql` follow. |
| `tests/` | Behaviour tests against a real PostgreSQL server, with synthetic rows only. |

## Test

The tests need a disposable PostgreSQL 18 server and a superuser URL. They create a role without superuser rights and a
database it owns, so grant checks are real, and drop both at the end.

```bash
uv sync --locked
KAIZEN_TEST_ADMIN_URL=postgresql://postgres:<password>@127.0.0.1:5432/postgres uv run pytest -q
```

CI runs the same against a `postgres:18` service container (`.github/workflows/kaizen-ingest.yaml`), and builds the
image on every pull request. It pushes only on `main`.
