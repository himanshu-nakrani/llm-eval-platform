# Comprehensive Test Plan

## 1. Scope and rules

Baseline: `c42efb0088b17ba4551060a978cbb0b34c9cf202b7621d49188d8091ccb980fa`.

This plan expands the existing suite by risk and measured coverage gaps. It does not replace or weaken existing tests. Production code will not be changed for this task. A product defect exposed by a new test will remain visible as a strict xfail with a local issue ID below; test-harness defects may be fixed.

- **P0:** release decision, privacy, tenant/role isolation, idempotency, data integrity, CI exit, and recovery behavior.
- **P1:** important operator/client workflows, malformed external responses, lifecycle, and complex edge cases.
- **P2:** lower-risk polish and broad hardening. P2 items are follow-ups, not shallow tests written everywhere.
- **Types:** unit = pure/module behavior; integration = real module boundaries with PostgreSQL or a loopback fake; contract = public API/CLI/process compatibility; e2e = a real user workflow; property = seeded invariant checks over many inputs.
- Every new test has one behavior, explicit arrange/act/assert phases, independent fixtures, deterministic clocks/randomness, and no real external service or production data. No snapshots are planned.

## 2. Repository map

| Boundary | Stack and entry points | Integrations and critical behavior |
| --- | --- | --- |
| `backend/app` | Python 3.11+, FastAPI, `create_app()` / `app.main:app`; eight routers and health aliases | SQLAlchemy 2, PostgreSQL JSONB/locks, Alembic, server-resolved API keys, tenant roles, idempotency, background tasks, startup recovery |
| Domain services | `trace_service`, `fixture_service`, `dataset_service`, `checks`, `statistics`, `evaluation_service`, `grader_service`, `review_service`, `calibration_service`, `retention_service` | Privacy, immutable pins, deterministic/trajectory checks, paired bootstrap, blinded grading, append-only reviews, purge/expiry |
| Persistence | `backend/app/models.py`, `backend/alembic/versions/0001`–`0005` | Fourteen tables, composite tenant keys, five linear migrations, disposable-schema migration tests |
| `frontend` | Next.js 16.3.4, React 19.2.8, strict TypeScript, App Router, server actions, `proxy.ts` | Server-only FastAPI client, AES-256-GCM HTTP-only sessions, Zod validation, governed projections, Vitest |
| `cli` | Python `llm-eval-gate`, `python -m llm_eval_ci`; `submit`, `decision`, `run` | HTTPX, Pydantic, evaluation filesystem JSON, bounded polling, exit codes 0–6, optional GitHub PR publishing |
| `sdk/python` | `Instrumentation`, `TraceExporter`, `Span`, span helpers, optional `instrument_fastapi` | Bounded daemon queue, batching/retries/drop statistics, ContextVar tracing, HTTPX collector, optional FastAPI lifespan |
| `.github/actions/eval-gate` | Composite bash action invoking `python3 -m llm_eval_ci run` | Setup-python/pip, evaluation and GitHub credentials, PR event/input forwarding; no repository workflow files |
| `scripts/demo.py` | Standard-library deterministic 200-case worked release and HTTP client | Real API POST/polling workflow, local sanitized JSON output, demo-specific exit 0/1/2 |
| Runtime | `compose.yaml`, backend/frontend Dockerfiles, `retention_worker.py` | Loopback PostgreSQL pgvector:16, Uvicorn, standalone Next server; expiry requires an external scheduler |

Normal evaluation currently routes nuance checks to `needs_review` without calling the gateway. The standalone grader is tested independently. MCP, pgvector near-duplicate warnings, and evidence-backed double-review calibration are not implemented.

## 3. Existing tooling and baseline

### Conventions

- Backend/CLI/SDK: pytest, inline fictitious builders, UUID tenant cleanup, HTTPX `MockTransport`, fake clocks/sleepers, and event-based thread synchronization. Backend integration tests require PostgreSQL; there is no SQLite fallback.
- Frontend: Vitest in a Node environment, `renderToStaticMarkup`, direct server-action calls, `vi.hoisted` mocks, inline `FormData`, and a custom hook/element-tree harness for client state.
- Demo: `unittest`, independent pass calculation, and `tempfile.TemporaryDirectory`.
- There is no repository CI workflow, coverage threshold, JS browser-test provider, Python formatter/linter configuration, or frontend lint/format script. The composite Action has local bash-level tests.

### Baseline before new tests

| Suite | Tests | Line coverage | Branch coverage | Notes |
| --- | ---: | ---: | ---: | --- |
| Backend | 246 passed | 3749/4225 = **88.73%** | 1170/1528 = **76.57%** | 86% combined; full run 220.12s |
| CLI | 110 passed | 625/708 = **88.28%** | 144/186 = **77.42%** | 86% combined |
| SDK | 12 passed | 366/432 = **84.72%** | 56/92 = **60.87%** | 81% combined |
| Demo | 5 passed | 76/205 = **37.07%** | 10/58 = **17.24%** | Production `scripts/demo.py` only |
| Frontend | 190 passed | 2788/4126 = **67.57%** | 549/712 = **77.10%** | Measured with `@vitest/coverage-v8@3.2.7` before new frontend tests |

Raw baseline reports are stored outside the repository in `/tmp/testgen-*-before.json`. Line/branch percentages above are calculated independently; pytest-cov's combined percentage is not their average.

Largest measured gaps: backend `retention_worker` 0%, `statistics` 64%, `grader_service` 72%, `fixture_service` 75%; CLI `__main__` 0%, `cli` 76%, `client` 80%; SDK `spans` 70%, `exporter` 78%; demo HTTP/polling/CLI paths are largely uncovered.

## 4. Module and surface test matrix

| Module / surface | What to test | Type | Priority | Risk covered / planned expansion |
| --- | --- | --- | --- | --- |
| Auth, config, errors | Missing/invalid keys, every role family, cross-tenant 404, safe correlation envelopes, explicit DB URL and API-key parsing | Unit + HTTP integration + contract | P0/P1 | Auth bypass, existence leaks, secret echo, accidental SQLite fallback. Add real-route admin/ingest denial matrix; retain existing allowed-role tests |
| Idempotency | Same/different body under one key, first-writer races, cross-tenant key independence, exact response replay | PostgreSQL integration + concurrency | P0/P1 | Duplicate resources, loser writes, incorrect 409. Add real concurrent dataset first-writer tests |
| Trace ingest/graph | Dedupe, disorder, missing/late parents, self/multi-node cycles, multiple roots, conflicting duplicates, batch/rate boundaries | Unit + PostgreSQL integration + property | P0/P1 | Silent complete traces, duplicate payload fixtures, graph corruption. Add public ingest/read cycle and multiple-root regressions |
| Privacy and fixtures | Approval/redaction, second-pass sanitization, canonical Unicode JSON, nonfinite/cyclic content, exact expiry, purged refs, tenant isolation | Unit + integration + contract | P0 | Raw persistence, hash instability, expired/purged content reuse. Fill direct service boundaries not covered by route fakes |
| Datasets/revisions | Immutable manifests, sequential/concurrent revisions, invalid IDs/cases/schemas, historical pin stability | Integration + property | P0/P1 | Denominator/run mutation and route-unsafe identifiers. Existing coverage is strong; add only uncovered boundary cases |
| Deterministic and trajectory checks | Citations, tools/arguments/order, provider errors, local schema graph, evidence withholding | Unit + property | P0 | Critical veto bypass and sensitive evidence leakage. Existing worked-release/schema/cycle coverage is extensive |
| Statistics and gate | Empty/missing pairs, attempt clusters, nonfinite/inconsistent inputs, seed/Unicode stability, percentile boundaries, veto precedence | Unit + seeded property | P0 | Pass rates above 100%, NaN treated as success, incorrect uncertainty or allow decision. Add confirmed-bug xfails plus valid-boundary tests |
| Evaluation execution/adapters | Frozen inputs, output governance, non-2xx/timeout/invalid JSON/redirects, restart and concurrent claims | Integration + contract | P0/P1 | Duplicate adapter calls, unapproved output persistence, double counting. Add outbound failure matrix where policy is defined; SSRF destination policy remains a reported open risk |
| Grader/calibration/reviews | Blinded mapping, malformed/missing scores/evidence, invalid config, exact four pins, disabled approval, append-only adjudication | Unit + HTTP contract + integration | P0/P1 | Fail-open grading, credential/query leakage, overwritten history. Add malformed-response matrix and calibration-pin security regressions |
| Retention | `--once`, batch bounds, disposal, counts-only logs, expiry/purge closure, non-replayable finalization, creation/ingest/adapter races | Unit + PostgreSQL integration + concurrency | P0/P1 | Incomplete erasure, sensitive tombstones, recovery loops, dangling derivatives. Add worker entry/lifecycle tests; existing race suite remains authoritative |
| Migrations | Fresh head, selected upgrade/downgrade/backfill, actual defaults/constraints, missing test URL | PostgreSQL integration | P1/P2 | Schema drift and destructive test setup. Full base→head→base/schema-diff is P2 unless time permits |
| Frontend auth/API/actions | Session tamper/expiry/cookie attributes, missing secrets, redirect refusal, malformed API errors, role-checked mutations, sensitive unexpected errors | Unit + server-action contract | P0/P1 | Credential leakage, invalid session acceptance, unsafe mutation retries/logging. Add cookie-boundary and unexpected-error tests |
| Frontend pages/components | Fail-closed decisions, missing/malformed fields, filters, active navigation, historical drafts, empty/error/loading states, long Unicode IDs | Unit + component contract | P1 | Misleading release state, data loss, inaccessible/off-screen workflows. Add recent-filter/navigation and route-state edges; no visual snapshots |
| CLI client/report | URL/header validation, canonical JSON, transient failures, deadlines, contradictory decisions, Markdown escaping/truncation | Unit + HTTP contract + seeded property | P0 | Wrong gate exit, credential/payload leak, unbounded retry. Add malformed response/retry and large-Unicode report cases |
| CLI process and Action | Actual module/console-script exits 0–6, JSON file failures, cross-process key stability, real Action `run` argument/path forwarding | Process contract + loopback integration + e2e | P0/P1 | CI false success, bypassed argument parsing, duplicate logical runs, secret process output. Use a loopback scripted API, never GitHub or a real evaluation service |
| SDK spans/instrumentation | ID/kind/status/time/elapsed validation, payload stripping, nested/root/context reset, interleaved tasks, exporter failure | Unit + seeded property + contract | P0/P1 | Credential-shaped metadata export, wrong parentage, application outcome changes. Reuse backend rejection corpus and existing `make_span` |
| SDK exporter/FastAPI | Constructor bounds, exact batches, retry status/Retry-After matrix, close/flush timeout, concurrent emit, HTTP 500/unmatched routes/lifespan close | Unit + integration with events/fake clock | P0/P1 | Unbounded work, stranded waiters, credential redirect, missing shutdown. No real collector |
| Demo | HTTP error sanitization, invalid responses, polling deadline/backoff, request sequence, `--print-request`, summary and exit 0/1/2 | Unit + loopback/fake-urlopen contract | P1 | Misleading demo result, secret response-body echo, wrong request file or exit. Add direct `ApiClient`/`poll_decision`/`main` tests |
| Cross-client contracts | Shared accept/reject corpus for revisions, fixture refs, URLs, metadata, timestamps and decision JSON | Contract + seeded property | P1 | Independent validators drift and certify incompatible inputs. Report drift; do not silently choose a new production contract |
| Benchmark | Nearest-rank calculation, alternating order, argument validation, drop/export accounting | Unit + manual performance | P2 | Incorrect p95 or host-dependent flaky threshold. Automate calculations only; keep 20-RPS timing manual |

## 5. Required edge-case matrix

- **Empty/null/boundaries:** no spans/cases/runs/scores; missing decisions and parents; zero/negative/max batch and queue sizes; revision 0/1; exact TTL expiry; exact 85% calibration threshold; queue full; 20+ report rows; 100/101 purge refs; 1,000/1,001 spans and cases.
- **Invalid types and numbers:** booleans where integers are required, strings/objects/arrays in scalar fields, NaN/Infinity/overflow, negative elapsed/cost, nonfinite timeout/backoff, wrong JSON top level, malformed UTF-8 and schema references.
- **Large inputs:** existing 10,000+1,000 trace acceptance test remains authoritative; new tests use capped report lists, long pins/reasons, and batch boundaries without creating another slow scale fixture.
- **Unicode/time:** canonical Unicode JSON and idempotency keys, valid/invalid Unicode identifiers, markdown escaping, naive/aware/`Z` datetimes, exact expiration instants, HTTP-date `Retry-After`, and deterministic seeds across processes.
- **Retries/timeouts/partial failure:** transient versus permanent statuses, malformed retry headers, overall deadlines, one invalid arm/score, collector outage, adapter failure, one frontend list failure, and purge derivative cleanup. Non-idempotent grader calls must not retry.
- ** races:** real PostgreSQL idempotency first writers, existing execution/purge races, concurrent SDK emit/flush/close, and two expiry workers if added. Synchronization uses barriers/events/fake clocks, never sleeps.
- **Permissions:** missing/invalid/ingest/reader/reviewer/admin/combined roles, cross-tenant IDs, reviewer-only payload approval, server-resolved reviewer identity, and UI server-action role checks.

## 6. Fixtures, dependencies, and execution

- Reuse backend `settings`/`client`, unique-tenant cleanup, SDK `make_span`/`accepted`, CLI `httpx.MockTransport`/fake clocks, and frontend inline form/component builders.
- Add explicit builders only where at least two new modules benefit. New PostgreSQL tests use unique tenants and delete only their own rows; no shared-table `TRUNCATE` and no production database.
- Add a CLI loopback scripted-HTTP-server fixture for real subprocess and Action tests. It is a fake boundary on an ephemeral local port, not an external service.
- Use seeded `random.Random` loops for property checks; do not add Hypothesis solely for this task.
- **One test-only dependency is justified:** `@vitest/coverage-v8@3.2.7`, matching the installed Vitest, is needed to measure the currently unmeasured frontend line/branch baseline and delta. It is a dev dependency only. No browser runner, property framework, formatter, or testcontainer dependency will be added.
- Python coverage uses the already installed `pytest-cov`/`coverage`. Frontend baseline coverage will be captured after installing the provider and before any new frontend test is written.

Planned commands:

```sh
# Python suites; use only a disposable PostgreSQL database
(cd backend && ../.venv/bin/pytest)
(cd cli && ../.venv/bin/pytest)
(cd sdk/python && ../../.venv/bin/pytest)
python3 -m unittest scripts.test_demo

# Frontend
(cd frontend && npm run typecheck && npm test && npm run build)

# Coverage (reports directed outside the repository where supported)
(cd backend && ../.venv/bin/pytest --cov=app --cov-branch --cov-report=json:/tmp/testgen-backend-after.json)
(cd cli && ../.venv/bin/pytest --cov=llm_eval_ci --cov-branch --cov-report=json:/tmp/testgen-cli-after.json)
(cd sdk/python && ../../.venv/bin/pytest --cov=llm_eval_instrumentation --cov-branch --cov-report=json:/tmp/testgen-sdk-after.json)
(cd frontend && npx vitest run --coverage --coverage.reporter=text --coverage.reporter=json-summary)
```

New tests will run twice. Pytest has no random-order plugin configured; if no supported option is present, collected node IDs will be shuffled with a fixed seed and passed back to pytest. Vitest's built-in sequence shuffle/seed will be used if supported. Duration reporting will flag every new test over ~1s; existing PostgreSQL scale/race tests are expected to dominate the 220s backend suite.

## 7. Deliberate exclusions and contract decisions

1. **No production feature implementation:** enabled evidence-backed calibration/double review, MCP, pgvector near-duplicate warnings, and a bundled gateway are absent. Tests will pin the current fail-closed boundary, not invent a passing enabled path.
2. **No real external services or production data:** no real GitHub, LLM gateway, collector, hosted Action runner, or production PostgreSQL. Loopback fakes and disposable PostgreSQL only.
3. **No Docker/hosted-runner verification:** Docker is unavailable. Compose/action syntax and local process behavior may be tested, but image builds and hosted runners are not claimed.
4. **No new real-browser E2E or visual/accessibility snapshot suite:** adding Playwright/jsdom and snapshot infrastructure would be heavy and duplicate recent manual Chromium verification. Node/component contracts remain the automated boundary.
5. **No host-dependent performance gate:** the 20-RPS benchmark remains a manual microbenchmark, not a flaky unit-test threshold.
6. **No arbitrary-prose sensitivity classifier:** credential/email/shape patterns are tested; arbitrary customer-prose detection is a documented limitation and a SPEC delta, not silently claimed.
7. **No undefined SSRF policy assertion:** private/loopback/link-local/DNS-rebinding behavior needs a product decision before expected results can be written. It remains a risk, not a guessed test.
8. **No broad chaos/load/failover suite:** existing 10k ingest and targeted database races are retained; multi-region failover and sustained load are P2 operational tests.
9. **No snapshot tests:** decision/report/UI behavior is asserted structurally and semantically.

## 8. Bugs found during read-only exploration

Local issue IDs are used because the repository has no configured issue tracker. Strict xfails will be added only for reproduced product defects; each reason references this section. No production fix is included.

### Confirmed product defects

- **TESTGEN-STAT-001 — pass rate can exceed 100%.** `pass_rate([True, True], expected=1)` returned `2.0`. An inconsistent expected counter can therefore inflate a release metric. Planned strict-xfail behavior: the rate remains within `[0,1]` and the submitted denominator is not undercounted.
- **TESTGEN-STAT-002 — NaN counts as a pass.** `pass_rate([float("nan")], expected=1)` returned `1.0`. Planned strict-xfail behavior: nonfinite evidence is missing/invalid, never a pass.
- **TESTGEN-STAT-003 — nonfinite latency is not rejected honestly.** `p95([1.0, float("nan"), 3.0])` returned `3.0`, making the result input-order dependent. Planned strict-xfail behavior: nonfinite measurements are rejected or explicitly excluded with deterministic metadata.
- **TESTGEN-STAT-004 — nonfinite cost propagates.** `cost_per_success(float("nan"), 1)` returned `nan`. Planned strict-xfail behavior: invalid cost never produces a valid-looking success metric.
- **TESTGEN-TRACE-001 — cyclic graphs become complete.** Self-parent and multi-node cyclic components alongside a request root were both marked `complete`. Planned strict-xfail behavior: cyclic graphs are `partial`/invalid, never complete.
- **TESTGEN-TRACE-002 — multiple request roots become complete.** Two request roots were marked `complete`, with the first selected as root. Planned strict-xfail behavior: ambiguous roots are explicitly partial/invalid rather than silently choosing one.
- **TESTGEN-CALIB-001 — credential-shaped calibration pins reach lookup.** Backend direct-route probes returned 404 after a query instead of 422 before query; frontend API/action tests also reached fetch/API mocks. Nine backend and seven frontend cases are strict expected failures.
- **TESTGEN-LOG-001 — unexpected mutation errors are logged with original content.** Five frontend action cases reached the generic error branch and called `console.error` with marker-bearing errors. They are strict expected failures; the safe `ApiError` control passes without logging.
- **TESTGEN-SDK-001 — credential-shaped envelope metadata is exported.** Six SDK fields accepted `sk-live-rawSecret123` and emitted it instead of dropping locally. All six are strict xfails.
- **TESTGEN-SDK-002 — exporter accepts booleans and non-finite options.** Eleven constructor cases covering queue, batch, retries, backoff, and timeout were accepted instead of raising synchronous `ValueError`. All eleven are strict xfails.

### Contract drift requiring a product decision

- **TESTGEN-CONTRACT-001:** frontend/CLI/backend disagree on revision-zero and fixture-adapter-ref acceptance. This needs a contract decision; it will be reported as drift rather than silently assigning a winner.

## 9. Known contract deltas and initial residual risks

- SPEC EV-06/EV-08 enabled model grading and evidence-backed calibration are not implemented; current tests intentionally require zero gateway calls and disabled historical approval.
- SPEC EV-02 arbitrary raw-text guarantees exceed the implemented pattern/shape filter.
- Grader-only regrade/append recovery, per-run spend caps, multi-process rate limiting, and explicit outbound destination restrictions are not demonstrated.
- Several core PostgreSQL suites skip on login failure, and review tests use shared-table `TRUNCATE`; new tests will not copy those patterns.
- Frontend successful API JSON is mostly cast rather than runtime-validated, and server fetch has no explicit timeout. These remain P1 contract risks unless a safe expected behavior is defined.

## 10. Generation and verification results

### Test inventory

No production source file was changed. Existing assertions were not deleted, weakened, or rewritten; `backend/tests/test_grader_service.py` was only extended with new cases. Test-harness errors found during verification were fixed separately from product defects.

| File / group | New cases | Priority and type |
| --- | ---: | --- |
| `backend/tests/test_statistics_boundaries.py` | 7 | P0 unit / seeded boundary checks; 4 strict xfails |
| `backend/tests/test_trace_graph_edges.py` | 5 | P0 public HTTP + PostgreSQL integration; 3 strict xfails |
| `backend/tests/test_calibration_security.py` | 10 | P0 route contract; 9 strict xfails |
| `backend/tests/test_idempotency_postgres.py` | 3 | P1 real PostgreSQL concurrency |
| `backend/tests/test_retention_worker.py` | 10 | P1 worker unit/lifecycle |
| `backend/tests/test_authorization_matrix.py` | 43 | P1 real-route HTTP authorization contracts |
| `backend/tests/test_grader_service.py` | +17 | P1 grader HTTP contracts; existing file extended only |
| `cli/tests/test_process_contract.py` | 9 | P0 real module/console process contracts |
| `cli/tests/test_action_process.py` | 1 | P0 real Action-to-CLI loopback e2e |
| `cli/tests/conftest.py` | Fixtures | Loopback server, sanitized environments, launchers, explicit bodies |
| `sdk/python/tests/test_span_boundaries.py` | 48 | P0/P1 span unit and exporter contracts; 6 strict xfails |
| `sdk/python/tests/test_exporter_boundaries.py` | 30 | P0/P1 worker/configuration contracts; 11 strict xfails |
| `frontend/tests/calibration-api-security.test.ts` | 5 | P0 API contract; 4 strict expected failures |
| `frontend/tests/calibration-action-security.test.ts` | 4 | P0 server-action contract; 3 strict expected failures |
| `frontend/tests/mutation-error-logging.test.ts` | 6 | P0 mutation confidentiality; 5 strict expected failures |
| `frontend/tests/session-cookie.test.ts` | 6 | P1 session module/cookie contracts |
| `frontend/tests/app-states.test.tsx` | 6 | P1 route/error/loading/login contracts |
| `frontend/tests/overview-page.test.tsx` | 2 | P1 page integration and partial failure |
| `frontend/tests/evaluations-page.test.tsx` | 2 | P1 page/filter integration and failure state |
| `scripts/test_demo_http.py` | 8 | P1 mocked HTTP, polling, filesystem, and CLI contracts |
| **Total** | **222** | **64 P0 + 158 P1** |

Counts by mutually exclusive type include expected product failures:

| Type | P0 | P1 | Total |
| --- | ---: | ---: | ---: |
| Pure unit and seeded property/boundary checks | 7 | 64 | 71 |
| Service, HTTP, component, and server-action contracts | 42 | 91 | 133 |
| PostgreSQL integration and concurrency | 5 | 3 | 8 |
| Real process / loopback e2e | 10 | 0 | 10 |
| **Total** | **64** | **158** | **222** |

All 45 expected product failures are in P0: 19 P0 cases pass and 45 are strict expected failures. All 158 P1 cases pass. Vitest reports expected failures as passing tests, so its raw total is also broken out below.

### Full-suite results

| Suite | Normal passing tests | Strict expected product failures | Total |
| --- | ---: | ---: | ---: |
| Backend | 325 | 16 xfailed | 341 |
| CLI | 120 | 0 | 120 |
| SDK | 73 | 17 xfailed | 90 |
| Frontend | 209 | 12 expected failures | 221 |
| Demo | 13 | 0 | 13 |
| **Total** | **740** | **45** | **785** |

The baseline had 563 cases; 222 were added. There are no unexpected failing tests in the final runs. Strict expected failures remain for the product defects in section 8 and must be removed only when the corresponding production behavior is fixed.

### Coverage delta

Full per-module line and branch tables are in [TEST_COVERAGE.md](TEST_COVERAGE.md).

| Suite | Lines before → after | Δ | Branches before → after | Δ |
| --- | ---: | ---: | ---: | ---: |
| Backend | 88.73% → 89.87% | +1.14 pp | 76.57% → 77.81% | +1.24 pp |
| CLI | 88.28% → 91.10% | +2.82 pp | 77.42% → 81.72% | +4.30 pp |
| SDK | 84.72% → 90.74% | +6.02 pp | 60.87% → 79.35% | +18.48 pp |
| Demo | 37.07% → 84.88% | +47.80 pp | 17.24% → 65.52% | +48.28 pp |
| Frontend | 67.57% → 73.63% | +6.06 pp | 77.10% → 78.29% | +1.19 pp |

Notable module gains include `retention_worker` +95.83 pp lines/+75.00 pp branches, `grader_service` +11.19/+18.33 pp, SDK `spans` +17.33/+45.45 pp, CLI `__main__` +100.00/+50.00 pp, frontend `session.ts` +38.62/+10.41 pp, and overview `app/page.tsx` +96.92/+64.28 pp. Negative module branch deltas are preserved in the full table when newly executed files expose more partial branches.

### Repeat and random-order verification

- Backend: all 102 new/extended nodes ran in fixed-shuffled order with seed `20261231`: **86 passed + 16 xfailed** (the 102 include seven pre-existing grader cases). The final full suite then passed independently.
- CLI: all 10 new process/Action cases passed in fixed-shuffled order; the full 120-case suite also passed.
- SDK: all 78 new cases ran in fixed-shuffled order: **61 passed + 17 xfailed**; the full 90-case suite also completed with the same expected failures.
- Frontend: all 31 new cases passed Vitest shuffle with seed `20261231`; the full 221-case suite and all-file coverage run also passed.
- Demo: all eight new cases passed a fixed-shuffled `unittest` suite; the complete 13-case suite passed.
- New tests therefore ran at least twice, including random order where supported. Synchronization uses events, barriers, fake clocks/sleepers, and subprocess watchdogs—not sleeps.

### Slow tests and static checks

| Group | Slowest observed | Reason |
| --- | ---: | --- |
| New CLI process/Action cases | 1.12–5.55s each across runs | Real interpreter startup and loopback HTTP are required to test actual process exits and the Action. The 20s timeout is only a watchdog; terminal first responses avoid polling sleeps |
| New backend ASGI cases | 1.18s setup; 1.06s in the full run | Real application/PostgreSQL setup. Other new backend phases were below 1s in the final shuffled run |
| Existing backend acceptance workloads | 61.82s worked demo; 47.32s 10k trace scale; 6.70s worked checks | Intentional full-domain and scale verification, not new shallow tests |
| Existing CLI/SDK integration cases | 4.91s Action publisher; 4.28s FastAPI; 3.91s backend-contract check | Observed during parallel coverage runs; these are pre-existing integration tests |

No new SDK, demo, or frontend test exceeded ~1s. Python `compileall`, `git diff --check`, and frontend strict TypeScript checks passed. The production build passed on a bounded retry in 457.37s after an initial build-trace timeout under memory pressure; `@vitest/coverage-v8@3.2.7` was verified. No Ruff, Black, isort, frontend lint, or frontend format script is configured, so no new formatter dependency was added; new code follows the surrounding style manually.

Warnings are limited to the external Starlette `TestClient` deprecation, a Pydantic `X-API-Key` alias warning during concurrent schema creation, and npm's transitive `glob@10.5.0` deprecation notice during coverage-provider installation. They are not suppressed or treated as product failures.

### Top five remaining risk areas

1. **Confirmed product defects remain unfixed:** statistic denominator/nonfinite handling, cyclic/multiple-root trace completeness, calibration-pin credential leakage, unexpected mutation logging, and SDK envelope/constructor validation account for all 45 strict expected failures.
2. **Privacy and outbound-network policy:** arbitrary customer-prose detection exceeds the implemented pattern filter, and private/loopback/link-local/DNS-rebinding adapter policy is undefined. Frontend fetch also lacks an explicit timeout.
3. **Model-grading evidence and recovery:** enabled evidence-backed calibration, blinded double review, grader-only regrade/append recovery, and per-run spend caps remain unimplemented contract gaps.
4. **Cross-client contract drift:** revision-zero and fixture-ref acceptance differ, frontend successful JSON is mostly cast rather than runtime-validated, and URL/retry/privacy validators are independent.
5. **Operational proof gaps:** multi-process rate limiting, full base→head→base migration/schema-diff checks, concurrent production-lifespan recovery, real browser/hosted Action/Docker runs, and host-independent performance guarantees remain unverified.

### P2 follow-ups deliberately not written as shallow tests

- Direct fixture-service fault injection for cyclic/nonfinite content and additional owner/expiry conflicts.
- Full migration-chain and actual schema-constraint/index/default comparison.
- Production-lifespan and outbound adapter fault-injection matrices after destination policy is decided.
- Multi-process ingest-limit and concurrent expiry-worker tests.
- Real Next action/browser E2E, hosted Action/Docker verification, accessibility automation, and benchmark calculation tests.
