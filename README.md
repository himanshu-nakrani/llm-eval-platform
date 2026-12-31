# LLM Evaluation & Observability Platform

**Release evidence, not aggregate averages.**

A private, self-hosted platform for deciding whether an LLM application change is safe to ship. It connects private trace ingestion, immutable evaluation datasets, paired baseline/candidate runs, deterministic policy checks, historical calibration evidence, append-only human review, and an enforceable CI decision.

A critical violation blocks a release regardless of aggregate improvement. Missing mandatory evidence never counts as a pass.

- [Full product contract](docs/SPEC.md)
- [Fictitious demo data](fixtures/README.md)
- [Local configuration reference](.env.example)

## What it does

| Area | Implementation |
| --- | --- |
| Trace observability | OpenTelemetry-shaped request, retrieval, tool, and model spans; idempotent batch ingest and replay without consuming rate-limit capacity; out-of-order parent handling; explicit partial traces; span waterfall UI. |
| Privacy by default | Operational metadata without raw payloads; explicit reviewer approval and redaction for payload capture; content-addressed fixtures with a seven-day default TTL. |
| Instrumentation SDK | Bounded asynchronous Python export, nested request/retrieval/tool/model helpers, optional FastAPI integration, allowlisted metadata, and drop/retry statistics. |
| Retention enforcement | Configurable payload/trace TTLs, physical expiry batches, reviewer purge, derivative cleanup, non-replayable runs, and content-free tombstones. |
| Frozen evaluations | Immutable dataset revisions and pins for app, prompt, model, provider, tools, rubric, grader, adapters, and gate policy; database-backed execution claims prevent concurrent duplicate adapter calls. |
| Explainable decisions | Deterministic checks with local-only JSON Schema and span/tool trajectory validation, paired pass rates, seeded bootstrap intervals, cost/latency measures, failed-rule evidence, and critical-violation vetoes. |
| Human adjudication | Reason- and reviewer-attributed, append-only reviews. Automated scores remain queryable; reports show pre- and post-adjudication outcomes. |
| Historical calibration reports | Read-only 80/20 split membership, agreement, confusion matrices, and category breakdowns. Bare-label creation is removed and automated approval is disabled pending an evidence-backed double-review workflow. |
| CI enforcement | Python client and composite GitHub Action with stable idempotency keys, bounded polling, explicit exit codes, and payload-free Markdown reports. |

## Worked release

The deterministic demo reproduces the specification's central example using 200 fictitious access-policy cases:

| Measure | Result |
| --- | ---: |
| Submitted cases | 200 |
| Baseline | 174/200 passed (87%) |
| Candidate | 180/200 passed (90%) |
| Aggregate delta | +6 cases (+3 percentage points) |
| Critical violation | Candidate cites forbidden `policy-v2` on `case_042` |
| Decision | **blocked** |

The candidate wins seven cases and loses one. Its aggregate gain does not cancel the `forbidden_citation` rule: threshold `0`, observed `1`, denominator `200`. The decision payload identifies the rule and example case without requiring the UI.

## Architecture

```mermaid
flowchart LR
  App["Instrumented LLM app"] -->|OpenTelemetry-shaped spans| API["FastAPI /v1"]
  Reviewer["Reviewer"] --> Web["Next.js workbench"]
  Web -->|Server-only actions| API
  CI["Python CLI / GitHub Action"] -->|Frozen evaluation pins| API
  API --> DB[("PostgreSQL + pgvector")]
  API -. "Disabled pending evidence workflow" .-> Gateway["External LLM gateway"]
```

PostgreSQL is required; there is no SQLite fallback. Normal evaluations currently route every nuance check to `needs_review` without calling the gateway. A standalone gateway client is retained for the future evidence workflow. Interactive OpenAPI pages are disabled; the HTTP contract lives in the route modules and [specification](docs/SPEC.md).

## Quick start with Docker Compose

### Prerequisites

- Docker with Compose v2
- Python 3.11+ for the demo script and CI client

### Start the stack

```sh
docker compose up --build
```

| Surface | URL |
| --- | --- |
| Workbench login | <http://127.0.0.1:3000/login> |
| API health | <http://127.0.0.1:8000/v1/health> |
| PostgreSQL | `127.0.0.1:5432` |

The loopback demo API key is `local-demo-key`, mapped to tenant `demo` with `reviewer` and `reader` roles. Each workbench user should sign in with their own key from `LLM_EVAL_API_KEYS`; identity, tenant, roles, and reviewer ID are resolved by the backend.

On a fresh Docker volume, `docker/postgres/init.sql` creates the non-superuser application role, application/test databases, and pgvector extension. The backend container applies Alembic migrations before starting Uvicorn.

Stop the stack with:

```sh
docker compose down
```

> [!WARNING]
> Compose publishes ports only on loopback and uses explicit demo credentials. Do not expose this configuration to a network or reuse it in deployment.

## Reproduce the worked release

With the stack running:

```sh
python3 scripts/demo.py \
  --api-url http://127.0.0.1:8000 \
  --api-key local-demo-key \
  --report-base-url http://127.0.0.1:3000/evaluations
```

The script uses only Python's standard library. It creates approved, redacted, fictitious fixtures and dataset cases through the real API, submits the frozen evaluation, polls for a decision, prints a sanitized JSON summary, and returns a nonzero status if the observed decision differs from the worked example.

To create a request for the CI client without submitting the evaluation:

```sh
python3 scripts/demo.py \
  --api-url http://127.0.0.1:8000 \
  --api-key local-demo-key \
  --print-request evaluation.json
```

This prepares the real fixture and dataset pins through the API, writes the allowlisted evaluation body to `evaluation.json`, and skips evaluation submission.

## Configuration

`.env.example` documents local values, and the backend reads a local `.env` file. Compose currently supplies its loopback demo environment directly in `compose.yaml`. Inject real credentials through a deployment secret manager; `.env` is gitignored.

| Variable | Consumer | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | Backend, migrations | Explicit PostgreSQL connection URL; required when connecting or migrating. |
| `LLM_EVAL_API_KEYS` | Backend | JSON object mapping API keys to `{ "tenant_id": "...", "roles": ["..."] }`. |
| `PAYLOAD_TTL_DAYS` | Backend | Approved payload-fixture lifetime; default `7`. |
| `TRACE_TTL_DAYS` | Backend | Trace metadata lifetime and source-replay window; default `30`. Existing rows keep their original expiry. |
| `TRACE_PARTIAL_AFTER_SECONDS` | Backend | Missing-parent grace period before a trace is partial; default `120`. |
| `LLM_GATEWAY_URL`, `LLM_GATEWAY_API_KEY`, `LLM_GATEWAY_TIMEOUT_SECONDS` | Standalone grader client | Retained for the future evidence workflow; normal evaluations do not call the gateway while evidence-backed calibration is disabled. |
| `API_URL` | Next.js server | Backend base URL used by server-only actions. |
| `AUTH_SESSION_SECRET` | Next.js server | Secret of at least 32 bytes used to derive the session-encryption key. |
| `AUTH_COOKIE_SECURE` | Next.js server | Set `true` behind HTTPS; `false` is only for a loopback HTTP demo. |
| `LLM_EVAL_TEST_DATABASE_URL` | Backend tests | Explicit PostgreSQL test database; migration tests create disposable schemas. |
| `LLM_EVAL_API_URL` | CI client | Evaluation server URL, with or without `/v1`. |
| `LLM_EVAL_API_KEY` | CI client | Evaluation API credential; prefer the environment over process arguments. |
| `LLM_EVAL_REPORT_URL` | CI client | Optional report URL template; `{run_id}` is replaced or the ID is appended. |
| `EVAL_API_URL`, `EVAL_API_KEY` | Demo script | Demo-specific server and credential settings; these are distinct from the CI variables. |
| `EVAL_REPORT_BASE_URL` | Demo script | Base URL used for the printed workbench report link. |

## Workbench guide

| Page | Purpose |
| --- | --- |
| Overview | Current workbench counts and recent evaluation activity. |
| Traces | Tenant-scoped trace list and request/retrieval/tool/model waterfall with timing and partial-state evidence. |
| Datasets | Dataset details, immutable revisions, and case editing. |
| Evaluations | Frozen arm/gate pins, paired metrics, uncertainty intervals, failed rules, and example cases. |
| Reviews | Append a reasoned adjudication without overwriting the automated score. |
| Calibrations | Find a historical report by exact grader, rubric, baseline-prompt, and candidate-prompt pins; inspect read-only metrics and disabled approval. |
| Retention | Inspect content-free tombstones and non-replayable warnings; reviewers can purge fixture refs or trace IDs using fixed reason codes. |

Sessions are encrypted with AES-256-GCM, stored in HTTP-only `SameSite=Strict` cookies, and expire after eight hours. API keys are used only by server actions and stored in encrypted sessions; they are not exposed as browser-readable configuration.

## HTTP API quick reference

Authenticate API requests with the `X-API-Key` header:

```sh
curl -H 'X-API-Key: local-demo-key' \
  http://127.0.0.1:8000/v1/whoami
```

Write endpoints require an `Idempotency-Key` header. Replaying the same key and request returns the original result; reusing the key with a different request produces a conflict.

| Endpoint group | Purpose |
| --- | --- |
| `POST /v1/trace-batches`; `GET /v1/traces`; `GET /v1/traces/{trace_id}` | Ingest spans and inspect tenant-scoped traces. |
| `POST /v1/fixtures`; `GET /v1/fixtures/{ref}` | Store approved/redacted content and retrieve it by `sha256:` reference. |
| `POST /v1/datasets`; `POST /v1/datasets/{dataset_id}/revisions`; `GET /v1/datasets/{dataset_id}` | Create datasets and immutable case revisions. |
| `POST /v1/evaluations`; `GET /v1/evaluations/{run_id}`; `GET /v1/evaluations/{run_id}/decision` | Submit frozen runs and retrieve reports or enforceable decisions. |
| `POST /v1/cases/{case_id}/reviews`; `GET /v1/reviews` | Append and list human adjudications. |
| `GET /v1/calibrations`; `GET /v1/calibrations/{calibration_id}` | Inspect read-only historical calibration reports. `POST /v1/calibrations` is removed and returns 405; automated approval is disabled. |
| `POST /v1/retention/purge`; `GET /v1/retention/tombstones` | Purge governed diagnostic refs and inspect content-free audit records. Purge reasons are fixed codes, never free text. |
| `GET /v1/whoami`; `GET /v1/health` | Resolve the current identity or check service health. |

## Instrumentation SDK

Install the Python 3.11+ package, optionally with its FastAPI integration:

```sh
python3 -m pip install './sdk/python[fastapi]'
```

```python
import os
from llm_eval_instrumentation import Instrumentation

telemetry = Instrumentation(
    api_key=os.environ["LLM_EVAL_API_KEY"],
    base_url="http://127.0.0.1:8000/v1",  # /v1 is optional
    queue_size=1_024,
    batch_size=100,
)

with telemetry.request_span("checkout", attributes={"route": "/checkout"}):
    with telemetry.model_span("answer"):
        pass  # application work

telemetry.close()  # flush bounded pending work during shutdown
```

`emit` performs no network I/O. A daemon worker exports bounded batches with idempotent retries; a full queue or exhausted retries increments drop statistics instead of blocking the application. Span helpers discard payload arguments at the app boundary and export only allowlisted operational metadata. `instrument_fastapi(app, telemetry)` adds route-template request spans and closes the exporter during lifespan shutdown.

Run the host-dependent 20-RPS paired microbenchmark against the specification's `<10 ms` p95 overhead target:

```sh
python3 sdk/python/benchmarks/overhead_20rps.py --requests 40 --rps 20
```

## Retention operations

Approved payload fixtures default to seven days and traces to 30 days. Changing TTL settings does not rewrite existing expiry timestamps. Run one bounded expiry pass with:

```sh
docker compose exec backend python -m app.retention_worker --once
```

Schedule that command with the deployment's cron or job runner; no daemon is bundled. Reviewer/admin purge accepts up to 100 fixture refs and 100 trace IDs per request, with reason code `reviewer_request`, `privacy_incident`, or `legal_erasure`. The worker uses `expired`.

Purge takes exclusive per-tenant administrative locks in dataset → revision → run → trace → fixture order, then removes payload rows and derivative links. Dependent runs become non-replayable and receive terminal decisions in the same transaction; existing decisions and human reviews remain immutable. Tombstones contain only validated resource metadata, a fixed reason code, actor, timestamp, and safe dependent run IDs. Legacy unsafe fields are redacted at the API boundary.

## CI release gate

### Install and run locally

```sh
python3 -m venv .venv
.venv/bin/pip install ./cli

export LLM_EVAL_API_URL='http://127.0.0.1:8000'
export LLM_EVAL_API_KEY='local-demo-key'

.venv/bin/llm-eval-gate run evaluation.json \
  --timeout 900 \
  --review-exit-code 2
```

The client also provides `submit` and `decision` commands. `run` submits, polls with bounded exponential backoff and jitter, renders a report, and enforces the terminal decision. Semantically identical JSON produces the same content-derived idempotency key across retries.

| Exit code | Meaning |
| ---: | --- |
| `0` | Decision is `allowed`. |
| `1` | Decision is `blocked`. |
| `2` | Decision is `needs_review` by default; `--review-exit-code 1` maps it to `1`. |
| `3` | Evidence is incomplete or submission/polling timed out. |
| `4` | An idempotency key was reused with a different request. |
| `5` | API or optional PR-publishing failure. |
| `6` | Command-line or evaluation-contract usage error. |

`needs_review` is never treated as a successful gate. PR Markdown contains only allowlisted decision metadata and is redacted per field; raw inputs, outputs, fixture payloads, and credentials are excluded.

### GitHub Action

From a checkout of this repository, with an `evaluation.json` produced by the release workflow:

```yaml
name: evaluation-gate
on: pull_request
jobs:
  evaluate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/eval-gate
        with:
          evaluation: evaluation.json
          api-url: ${{ vars.LLM_EVAL_API_URL }}
          api-key: ${{ secrets.LLM_EVAL_API_KEY }}
          timeout: "900"
          review-exit-code: "2"
          report-url: https://evals.example.com/evaluations/{run_id}
```

The composite action installs Python 3.11 and the local CLI, masks the API key, and supports timeout, polling, request-timeout, review-exit-code, and report-URL inputs. See [`.github/actions/eval-gate/action.yml`](.github/actions/eval-gate/action.yml) for all inputs.

## Development and verification

### Backend and CLI

Start the Compose database, then install the test dependencies and point both database variables at the disposable test database:

```sh
docker compose up -d db

python3 -m venv .venv
.venv/bin/pip install -e './backend[test]' -e './cli[test]' -e './sdk/python[test]'

export DATABASE_URL='postgresql+psycopg://llm_eval_app:llm_eval_app@127.0.0.1:5432/llm_eval_test'
export LLM_EVAL_TEST_DATABASE_URL="$DATABASE_URL"
export LLM_EVAL_API_KEYS='{"local-demo-key":{"tenant_id":"demo","roles":["reviewer","reader"]}}'

(cd backend && ../.venv/bin/alembic upgrade head)
(cd backend && ../.venv/bin/pytest)
(cd cli && ../.venv/bin/pytest)
(cd sdk/python && ../../.venv/bin/pytest)
python3 -m unittest scripts.test_demo
python3 sdk/python/benchmarks/overhead_20rps.py --requests 40 --rps 20
```

The suites cover tenant isolation, replay and conflict behavior, privacy approval boundaries, out-of-order traces, immutable revisions, deterministic scoring, standalone grader-client behavior, fail-closed nuance routing, restart recovery, historical calibration reports, adjudication, decision explanations, CI reporting, SDK export, and retention dependency/race behavior. The trace acceptance fixture delivers 10,000 unique spans plus 1,000 duplicates in seeded random order and verifies exactly 10,000 stored spans with correct parent links.

Migration tests require `LLM_EVAL_TEST_DATABASE_URL`. They create and remove a unique temporary schema for upgrade, backfill, default, and downgrade checks; they never drop or recreate the `public` schema. Missing test configuration is an error, not a skip.

### Frontend

```sh
cd frontend
npm ci
npm run typecheck
npm test
npm run build
```

The frontend uses Next.js 16, strict TypeScript, server-only API actions, and Vitest. The production build uses the standalone output configured in `frontend/next.config.ts` and `frontend/Dockerfile`.

## Project layout

| Path | Contents |
| --- | --- |
| `backend/app/` | FastAPI routes, identity, privacy, evaluation, grading, review, and calibration services. |
| `backend/alembic/` | Versioned PostgreSQL migrations. |
| `frontend/app/` | Workbench pages and dynamic report routes. |
| `frontend/lib/` | Server-only API client, encrypted sessions, validation, and governed evidence projections. |
| `cli/src/llm_eval_ci/` | Evaluation contract, HTTP client, polling, exit codes, and safe report rendering. |
| `sdk/python/` | Asynchronous instrumentation SDK, optional FastAPI integration, tests, and 20-RPS overhead benchmark. |
| `.github/actions/eval-gate/` | Composite GitHub Action. |
| `scripts/demo.py` | Deterministic 200-case worked-release generator. |
| `docker/postgres/init.sql` | Fresh-volume local role, database, and pgvector initialization. |
| `docs/SPEC.md` | Full functional and acceptance contract. |
| `fixtures/README.md` | Demo-data provenance and generation commands. |

## Security and deployment boundary

- Use unique API keys, a strong random `AUTH_SESSION_SECRET`, HTTPS with `AUTH_COOKIE_SECURE=true`, and a non-superuser database role outside the loopback demo.
- Tenant and reviewer identity come from server configuration, not client-supplied identity fields. Cross-tenant object lookups return not found.
- Unapproved payloads are discarded before persistence. Approved payloads must be explicitly marked redacted; ingest-only identities cannot approve their own payloads.
- Metadata validation detects credential/email patterns and enforces opaque identifier shapes. It is not a classifier for arbitrary sensitive prose.
- Automated nuance grading is disabled pending evidence-backed calibration collection. Normal runs route nuance checks to `needs_review` with zero gateway calls; deterministic checks still gate. Historical calibration rows are read-only and cannot enable approval.
- Automated scores and human adjudications are separate append-only records. Reports derive effective outcomes without rewriting history.

## Current boundaries

This is a single-operator, self-hosted implementation slice, not a public multi-tenant SaaS or a general-purpose APM. Evidence-backed calibration runs and blinded double-review collection are not implemented: bare-label creation is removed, historical approval is disabled, and nuance checks fail closed. MCP and pgvector near-duplicate warnings remain unimplemented, and the external `llm-gateway` is not bundled. Retention expiry is a one-shot worker that requires an external schedule; purge uses exclusive per-tenant administrative locks. SDK benchmark results are host-dependent microbenchmarks, not production latency guarantees.

The full target contract and non-goals are in [docs/SPEC.md](docs/SPEC.md). Private portfolio project; specification status: Draft v1.
