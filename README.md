# LLM Evaluation & Observability Platform

Decide whether to ship a release from evidence, not aggregate averages: private trace ingestion, frozen datasets, paired baseline/candidate runs, deterministic checks, calibrated model grading, append-only adjudication, and a CI gate. A critical violation blocks regardless of aggregate gain.

The full product contract is in [`docs/SPEC.md`](docs/SPEC.md).

## Stack

- FastAPI, SQLAlchemy, PostgreSQL + pgvector, Alembic
- Next.js 16, strict TypeScript, server-only API actions
- Encrypted HTTP-only per-reviewer workbench sessions
- Python CI client and GitHub Action

## Run locally

Docker Compose binds every published port to loopback. On a fresh Docker volume, its initialization script creates the non-superuser `llm_eval_app` role, application/test databases, and pgvector extension.

```sh
docker compose up --build
```

- Workbench: <http://127.0.0.1:3000/login>
- API: <http://127.0.0.1:8000/v1/health>
- Local demo API key: `local-demo-key` (loopback demo only)

Each workbench user signs in with their own key from `LLM_EVAL_API_KEYS`; the backend resolves tenant, roles, and reviewer identity. The browser never receives a service API key. Set a strong `AUTH_SESSION_SECRET` and use `AUTH_COOKIE_SECURE=true` behind HTTPS outside the loopback demo.

The backend container applies Alembic migrations at startup. Fixture payloads require explicit reviewer approval and redaction, receive content-addressed refs, and expire after seven days. Ingest-only identities cannot approve their own payloads. Metadata checks detect credential/email patterns and enforce opaque shapes; they do not classify arbitrary prose as sensitive.

## Reproduce the worked release

With the stack running:

```sh
python3 scripts/demo.py \
  --api-url http://127.0.0.1:8000 \
  --api-key local-demo-key
```

The script creates 200 fictitious approved/redacted cases and two governed output fixtures through the real API. The observed gate result is `blocked`: baseline pass rate `0.87`, candidate `0.90`, and one `forbidden_citation` on `case_042` with observed `1/200`. The candidate's seven wins and one loss produce the net +6; the critical citation veto wins.

## Verify

Backend and CLI tests require PostgreSQL. With the Compose database running:

```sh
python3 -m venv .venv
.venv/bin/pip install -e './backend[test]' -e './cli[test]'
export DATABASE_URL='postgresql+psycopg://llm_eval_app:llm_eval_app@127.0.0.1:5432/llm_eval_test'
export LLM_EVAL_TEST_DATABASE_URL="$DATABASE_URL"
export LLM_EVAL_API_KEYS='{"local-demo-key":{"tenant_id":"demo","roles":["reviewer","reader"]}}'
(cd backend && ../.venv/bin/alembic upgrade head)
.venv/bin/pytest backend/tests cli/tests
python3 -m unittest scripts.test_demo
```

Frontend verification:

```sh
cd frontend
npm ci
npm run typecheck
npm test
npm run build
```

The trace acceptance fixture delivers 10,000 unique spans plus 1,000 duplicates in seeded random order and verifies exactly 10,000 rows with correct parent links. The migration test requires `LLM_EVAL_TEST_DATABASE_URL` and creates and drops only a unique temporary schema; it never drops the `public` schema.

## CI gate

```sh
export LLM_EVAL_API_URL='http://127.0.0.1:8000'
export LLM_EVAL_API_KEY='local-demo-key'
.venv/bin/llm-eval-gate run evaluation.json --timeout 900 --review-exit-code 2
```

`allowed` exits 0, `blocked` 1, `needs_review` 2 (configurable to 1), and timeout/incomplete evidence 3. The client uses stable content-derived idempotency keys and bounded polling. PR Markdown contains only decision metadata, failed rules, example IDs, intervals, cost, and latency—never raw payloads.

## Current boundary

Single-operator, PostgreSQL-backed deployment. Model nuance grading requires `LLM_GATEWAY_URL`/`LLM_GATEWAY_API_KEY`, governed output approval, and a pinned calibration with held-out agreement of at least 85%; missing evidence routes to `needs_review`. Instrumentation SDKs and the 20-rps overhead benchmark, MCP, retention purge/tombstones, and pgvector near-duplicate warnings are not implemented in this slice.

Private portfolio project. Portfolio order: llm-eval-platform → ai-sre-agent → multi-agent-execution (with Aegis) → llm-gateway.
