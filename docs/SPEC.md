# LLM Evaluation & Observability Platform — Specification

Status: Draft v1 · Owner: Himanshu Nakrani (solo builder) · Repo: `llm-eval-platform` (private)
Stack: FastAPI · Next.js · Postgres + pgvector · Google ADK · MCP · OpenTelemetry
Clients: Aegis (visual agent workbench), Sourceful (RAG Q&A), ai-sre-agent; complements
`multi-agent-execution` and `llm-gateway`. This is the shared eval substrate for those systems,
not another standalone dashboard. All numbers below are targets / worked examples, not measured results.

## 1. Problem and users

A prompt change can look faster and score higher on average while citing the wrong policy more
often — or citing a document the requester was never allowed to see. Aggregate scores hide that.
Teams then cannot answer the only questions that matter at release time:

1. Which exact model, prompt, tool-fixture, dataset, rubric, grader, and app revisions produced this result?
2. Which individual failed request justifies blocking (or allowing) this release?
3. Can that failure become a permanent, repeatable regression test instead of a Slack anecdote?

This platform connects those three: **individual failed request → release decision → exact
revisions → repeatable regression test.** It captures traces from one instrumented app, lets a
reviewer turn a de-identified failure into a versioned eval case, runs a frozen candidate-vs-baseline
comparison on identical cases, and emits an explainable allow/block/review decision that CI can enforce.

### Users

| User | Job | Primary surface |
|---|---|---|
| App / agent developer (Himanshu, solo) | Instrument once; see why a run failed; add regression cases | SDK helpers, trace viewer, CI check |
| Reviewer / adjudicator | Label expected behaviour, resolve grader disputes with a reason | Case editor, review queue |
| Release owner | Compare candidate vs deployed baseline; defend allow/block | Evaluation report, decision API |
| CI system | Block merge/promotion on critical violation or incomplete mandatory eval | `GET /v1/evaluations/{id}/decision`, exit codes |

### Worked release (illustrative, not measured)

200 questions. Baseline passes 174, candidate passes 180. The candidate also exposes **one
forbidden citation** — a document outside the requester's permitted set. Decision: **blocked**,
regardless of the +6 aggregate gain. The report links the failing input, the permitted document
set, and the retrieval step that surfaced the forbidden document. Aggregate gains never cancel a
critical violation. This single scenario is the product in miniature; the demo, tests, and
portfolio evidence all reproduce it deterministically.

## 2. Non-goals

- No automatic prompt generation / optimisation. The platform judges changes; it does not author them.
- No online experiments (A/B traffic splitting, bandits) in v1. Offline, frozen comparisons only.
- No general-purpose APM replacement. Spans cover request / retrieval / tool / model steps of LLM apps.
- No training, fine-tuning, or model hosting. Graders call models via `llm-gateway` / provider APIs.
- No multi-region, no billing, no public multi-tenant SaaS. Tenant isolation is enforced, but
  deployment is single-operator (self-hosted) until a client needs otherwise.
- No storing raw customer content by default (see §9). Payload capture is opt-in, redacted, short-lived.
- Not a Langfuse/Phoenix clone: no prompt-management UI, no session replay, no annotation marketplace.

## 3. User scenarios

**S1 — Failure to regression test.** A Sourceful answer cites a superseded policy. In the trace
waterfall the reviewer sees retrieval returned both versions and the model picked the old one.
They select the de-identified failure, write expected behaviour ("cite policy v3 §2; never cite v2"),
attach the permitted-doc fixture, and save it as case `case_…` revision 1 in dataset `sourceful-rag`.
It now runs on every future comparison.

**S2 — Release gate.** Developer opens a PR changing a prompt. CI submits an evaluation pinning
dataset, baseline (deployed), candidate (PR), rubric, and gate policy. The report shows per-case
disagreements, cost, latency, and the exact rule that allowed or blocked. CI fails on `blocked`,
passes on `allowed`, and surfaces `needs_review` as a required human check — never as a pass.

**S3 — Agent trajectory review (Aegis / SRE agent).** An agent reaches the right final answer via
a forbidden tool call with wrong arguments. Final-answer scoring would pass it; trajectory scoring
fails it on tool choice + argument correctness and localises the first diverging step.

**S4 — Grader dispute.** The model grader marks a correct-but-terse answer as fail. A reviewer
overrides with a reason. The automated score and the adjudication remain separate records; the
override feeds grader calibration, it does not silently rewrite history.

**S5 — Incomplete evidence.** The grader provider is unavailable mid-run, or mandatory cases are
missing. The decision is `blocked`/`needs_review` with the missing denominator stated — never a
pass computed over whatever happened to finish.

## 4. Functional requirements and acceptance criteria

### EV-01 — Capture traces idempotently, tolerate disorder
- Ingest OpenTelemetry-shaped spans for `request`, `retrieval`, `tool`, `model` (extensible kinds).
- Replaying the same span IDs yields exactly one trace; a child arriving before its parent attaches
  when the parent arrives; a trace with missing parents is explicitly `partial` after 2 minutes.
- Dedupe key: `(tenant_id, trace_id, span_id)`. Duplicate delivery is a no-op success, not an error.
- Acceptance: 10,000 unique spans + 1,000 duplicates in random order → exactly 10,000 stored,
  correct parent links; late/missing parents produce `partial`, never a silently truncated "complete".

### EV-02 — Protect content by default
- Default persisted fields: timings, route/step kind, token/cost usage, result codes, pseudonymous IDs.
- Only approved, redacted payloads may become eval cases. Unapproved payloads are discarded
  pre-persistence, not stored-then-hidden.
- Acceptance: a trace submitted with raw customer text and no payload approval stores no raw text
  anywhere (spans, logs, case fixtures); the redaction/approval state is visible on the trace.

### EV-03 — Freeze experiments
- Every evaluation pins: dataset revision, prompt revision, model ID + provider revision,
  tool fixtures, rubric revision, grader revision, app revision (git SHA), gate policy revision.
- Editing any pinned input creates a new run; a completed run is immutable and re-runnable to the
  same inputs (modulo grader nondeterminism, which is recorded per score).
- Acceptance: mutating a dataset after a run starts does not change that run's cases, denominator,
  or decision; the report shows every pinned revision.

### EV-04 — Explain the decision
- Every failed check reports: threshold, denominator, observed value, slice (category/tenant/arm),
  and example trace/case IDs. Missing mandatory cases block promotion.
- Decision ∈ {`allowed`, `blocked`, `needs_review`} with machine-readable `failed_rules[]`.
- Acceptance: for the §1 worked release, the decision payload alone (no UI) is sufficient to state
  why it blocked, on which case, under which rule, at what threshold.

### EV-05 — Disputes keep both records
- Human override requires `reason` + reviewer identity (server-resolved). Automated score and
  adjudication are separate, append-only records; effective outcome is derived, never overwritten.
- Acceptance: overriding a score leaves the original score queryable; reports can show
  pre- and post-adjudication pass rates side by side.

### EV-06 — Deterministic checks before model judgement
- Exact checks first: output schema validity, exact/allowed/forbidden tool calls, forbidden
  references/citations, citation existence in the permitted set, required abstention, latency/cost caps.
- Model grading only for nuance deterministic checks cannot decide (faithfulness, completeness, tone).
- Acceptance: a forbidden citation fails even if the model grader is down; grader outage degrades
  nuance checks to `needs_review`, never to pass.

### EV-07 — Paired comparison with honest uncertainty
- Candidate and baseline run on identical cases; report matched per-case differences
  (win/loss/tie per case), not just two independent averages.
- Bootstrap: resample paired case IDs 2,000× for a 95% interval on pass-rate change; multiple
  attempts on one case stay together in resampling (cluster by case).
- A 2-point non-inferiority tolerance requires interval lower bound ≥ −2 points; otherwise
  `needs_review` (inconclusive), not allowed. Critical violations block irrespective of interval.
- Acceptance: seeded fixtures reproduce known intervals; a +3pt average with interval [−4, +9]
  does not pass a 2pt tolerance gate.

### EV-08 — Grader calibration gate
- Calibrate the model grader on 100 double-reviewed examples; split calibration vs held-out agreement.
- Report raw agreement, confusion matrix, and per-category agreement.
- Held-out agreement < 85% disables automated quality approval (nuance checks route to humans;
  deterministic checks still gate).
- Acceptance: with a deliberately degraded grader fixture, automated approval turns itself off and
  the report states the held-out agreement that caused it.

### EV-09 — Trajectory evaluation for agents
- Score the path, not only the answer: tool selection, argument correctness, step order/plan
  adherence, forbidden actions, recovery after tool error, and first-divergence localisation.
- Acceptance: correct answer via forbidden tool = fail with the offending span identified;
  wrong answer with correct trajectory up to a provider error is distinguishable from a planning error.

### EV-10 — CI integration
- CI submits an evaluation, polls the decision, and maps it to exit codes: allowed=0, blocked=1,
  needs_review=2 (configurable to fail), timeout/incomplete=3. Incomplete mandatory eval cannot pass.
- Acceptance: runner restart at half the cases resumes without double-counting; CI sees one decision.

## 5. Architecture

### Components

| Component | Tech | Responsibility |
|---|---|---|
| Instrumentation helpers | Python (FastAPI apps), TS (Next.js) | Emit OTel spans; strip content at app boundary; async export |
| Collector / ingest API | FastAPI | Auth, allowlist attributes, sensitive-data filter (second pass), dedupe, persist |
| Store | Postgres (+pgvector for case similarity/dedup search) | Spans, datasets, cases, runs, scores, decisions, reviews |
| Eval runner | FastAPI worker (async jobs) | Execute baseline/candidate arms, deterministic checks, grader calls |
| Grader service | FastAPI + `llm-gateway` | Blinded, order-randomised model comparison; rubric scoring with cited evidence |
| Web UI | Next.js | Trace waterfall, dataset/case editor, paired comparison report, review queue |
| CI client | Thin CLI / GitHub Action wrapper | Submit evaluation, poll decision, set exit code / PR comment |
| MCP server | MCP (Python) | Expose traces, cases, decisions as tools for Aegis / agent clients |

Boundary for v1: **one instrumented RAG app (Sourceful), the offline runner, and the CI check.**
Aegis and ai-sre-agent integrate as clients once trajectory scoring (EV-09) lands; they are not
v1 blockers. Google ADK agents emit the same span kinds, so ADK vs hand-rolled agents need no
separate pipeline.

### Data flow

```mermaid
flowchart LR
  App[Instrumented app<br/>Sourceful / Aegis / SRE agent] -->|OTel spans, content stripped| Ingest[Ingest API<br/>allowlist + filter + dedupe]
  Ingest --> PG[(Postgres<br/>spans, cases, runs, scores, decisions)]
  UI[Next.js UI<br/>waterfall, case editor, report] --> PG
  CI[CI] -->|POST evaluation| Runner[Eval runner]
  Runner -->|baseline + candidate arms| App2[App under test<br/>pinned revisions]
  Runner --> Checks[Deterministic checks]
  Runner --> Grader[Model grader<br/>blinded, randomised order]
  Checks --> Decision[Gate policy<br/>allow / block / review]
  Grader --> Decision
  Decision --> PG
  CI -->|GET decision| PG
  Reviewer[Reviewer] -->|adjudication + reason| PG
```

### Key design choices (summary; alternatives in §7)

- **Postgres first** for spans + metadata. Queue + ClickHouse only if ingestion demonstrably hurts
  query latency — measured, not assumed. Dataset manifests and decision history stay transactional
  in Postgres regardless.
- **Async export** from apps with bounded buffering and a drop counter; eval must never take down
  or materially slow the product (target p95 overhead < 10 ms at 20 rps).
- **Append-only** scores, reviews, and decisions. Corrections are new records with reasons.
- **Server-resolved tenant and roles** on every request; client-supplied tenant IDs are ignored.

## 6. Data model

Core tables (Postgres; `tenant_id` on every table, enforced by row-level checks in the API layer):

```sql
span(tenant_id, trace_id, span_id, parent_id, kind, name, started_at, elapsed_ms,
     status, attributes jsonb, payload_ref null, payload_approved bool,
     PRIMARY KEY (tenant_id, trace_id, span_id))
  -- indexes: (tenant_id, trace_id, started_at), (tenant_id, kind, started_at)
trace(tenant_id, trace_id, root_span_id, state /*open|complete|partial*/, first_seen_at,
      completed_at, app_revision, pseudonymous_actor_id, PRIMARY KEY (tenant_id, trace_id))
dataset(tenant_id, id, name, current_revision, PRIMARY KEY (tenant_id, id))
dataset_revision(tenant_id, dataset_id, revision, manifest_hash, created_by, created_at,
                 PRIMARY KEY (tenant_id, dataset_id, revision))
case_version(tenant_id, id, revision, dataset_id, category, fixture_ref, expected jsonb,
             permitted_refs jsonb, source_trace_id null, redaction_state,
             PRIMARY KEY (tenant_id, id, revision))
eval_run(tenant_id, id, dataset_id, dataset_revision, baseline jsonb, candidate jsonb,
         rubric_revision, grader_revision, gate_policy_revision, app_revision,
         state /*queued|running|complete|failed*/, created_at, PRIMARY KEY (tenant_id, id))
score(tenant_id, run_id, case_id, case_revision, arm /*baseline|candidate*/, attempt,
      grader_revision, check_kind /*deterministic|model|human*/, value, evidence jsonb,
      PRIMARY KEY (tenant_id, run_id, case_id, arm, attempt, check_kind))
review(tenant_id, id, run_id, case_id, reviewer_id, reason, adjudicated_value, created_at)
decision(tenant_id, run_id, policy_revision, decision, failed_rules jsonb,
         example_case_ids jsonb, completed, expected, created_at,
         PRIMARY KEY (tenant_id, run_id))
```

- Fixtures/payloads: object storage or `fixture_ref` to a content-addressed blob; the DB stores
  hashes + redaction state, so purge is verifiable. pgvector embedding on `case_version` supports
  near-duplicate case detection when adding failures (warn, don't silently merge).
- Retention: diagnostic payloads 7 days, trace metadata 30 days, datasets/decisions/reviews
  retained until explicitly deleted (they are the audit record). Purge deletes derived copies and
  marks dependent evaluations `non-replayable` rather than pretending they can still rerun.
- Reviewer permissions are tenant-isolated; a reviewer sees only their tenant's cases and only
  payloads approved for review.

## 7. Key algorithms, decisions, and alternatives

### Build vs buy (Langfuse / Phoenix / Braintrust)
Those tools are strong at tracing UI and prompt management. Building is justified here only because
the differentiator is the **gate semantics**: frozen paired comparisons, critical-violation veto,
bootstrap non-inferiority, grader-calibration kill-switch, and trajectory scoring shared across
Aegis/Sourceful/SRE-agent with one decision API for CI. If the need were "see my traces", adopting
Langfuse/Phoenix would be correct and this repo should not exist. Mitigation: keep span format
OTel-compatible so traces can also export to Phoenix/Langfuse; do not build prompt-management UI.

### Postgres vs ClickHouse
Postgres handles the v1 envelope (one app, offline evals, 30-day metadata) with transactional
manifests/decisions and far less operational surface for a solo builder. ClickHouse + queue is the
documented escape hatch if span ingestion measurably degrades report queries; the span schema is
append-only and partition-friendly to make that migration mechanical. Decision trigger is a measured
query/ingest conflict, not a round-number scale guess.

### Deterministic checks vs model judge
Deterministic first, always: schema, exact tool/argument match, forbidden refs, citation existence
in the permitted set, abstention rules. They are cheap, explainable, and cannot be sweet-talked.
Model grading handles nuance via **blinded, order-randomised** pairwise/rubric scoring that must
cite evidence spans; ties, contradictions, or missing evidence route to a human. A judge score
without cited evidence is treated as missing evidence, not as a pass.

### Bootstrap vs naive difference
Two averages (174/200 vs 180/200) say nothing about whether the change is real or which cases
flipped. Paired per-case differences + cluster bootstrap (2,000 resamples, 95% interval) quantify
uncertainty on the same cases; the gate uses the interval lower bound against an explicit tolerance.
Naive diff is shown for readability but never gates.

### Trajectory evaluation (agents)
Final-answer scoring passes lucky/forbidden paths. Trajectory scoring checks, per step: tool choice
∈ allowed set, argument correctness (exact for IDs/enums, semantic for free text), plan adherence
(expected step subsequence), forbidden actions, and recovery behaviour. Failure localisation reports
the first diverging span so the fix targets planning vs tool-use vs provider error. This is the
shared mechanism behind Aegis trajectory evals and SRE-agent scoring; Sourceful uses the retrieval/
citation subset (permitted set, citation existence, abstention).

### Grader calibration
100 double-reviewed examples, split calibration vs held-out. Report raw agreement, confusion matrix,
per-category agreement. Held-out < 85% ⇒ automated quality approval disabled. Calibration is
re-run whenever grader model, rubric, or prompt revision changes; the calibration result is pinned
to the grader revision used in each run.

## 8. API contracts

Shared conventions: server-resolved tenant/roles; `Idempotency-Key` on all POSTs (same key + same
body ⇒ same resource; same key + different body ⇒ 409); long work returns `202` with a job/run ID;
errors `400/401/403/404/409/422/429/503` with a correlation ID in body and header; events carry
stable ID, schema version, sequence, and trace ID.

### `POST /v1/trace-batches`
```json
{ "spans": [ { "trace_id": "…", "span_id": "…", "parent_id": null, "kind": "retrieval",
               "started_at": "…", "elapsed_ms": 42, "status": "ok",
               "attributes": { "route": "/ask", "model": "…", "tokens_in": 812 },
               "payload": null } ] }
```
→ `202 { "accepted": n, "duplicates": m, "trace_ids": ["…"] }`. Non-allowlisted attributes are
dropped (counted in response), unapproved payloads discarded pre-persistence. `429` with
`Retry-After` under overload; clients buffer boundedly and count drops.

### `POST /v1/evaluations`
```json
{ "dataset": {"id": "sourceful-rag", "revision": 7},
  "baseline":  {"app_revision": "…", "prompt_revision": "…", "model": "…"},
  "candidate": {"app_revision": "…", "prompt_revision": "…", "model": "…"},
  "rubric_revision": 3, "grader_revision": "…",
  "gate": {"policy_revision": 2, "tolerance_points": 2, "mandatory_categories": ["access"]} }
```
→ `202 { "run_id": "…", "state": "queued", "expected_cases": 200 }`.
`422` if any pinned revision does not exist; `409` on idempotency-key body mismatch.

### `GET /v1/evaluations/{id}/decision`
```json
{ "run_id": "…", "decision": "blocked", "completed": 200, "expected": 200,
  "failed_rules": [ { "rule": "forbidden_citation", "threshold": 0, "observed": 1,
                      "denominator": 200, "slice": "access" } ],
  "example_case_ids": ["case_…"], "pass_rate": {"baseline": 0.87, "candidate": 0.90},
  "delta_interval_95": [-0.01, 0.07], "cost_per_success": {"baseline": 0.0, "candidate": 0.0},
  "p95_latency_ms": {"baseline": 0, "candidate": 0} }
```
While running: `decision: "pending"` with `completed/expected`; CI must not treat pending as pass.

### `POST /v1/cases/{id}/reviews`
```json
{ "run_id": "…", "adjudicated_value": "pass", "reason": "Terse but cites permitted policy v3 §2." }
```
→ `201` review record; reviewer identity is server-resolved, never taken from the body.
Appends an adjudication; the automated score is unchanged (EV-05).

### CI integration
GitHub Action / CLI: submit → poll decision (backoff, overall timeout) → exit code per EV-10 →
PR comment with failed rules, example cases, delta interval, cost/latency. The comment links the
report; it never contains raw payloads.

## 9. Security and privacy

- **Redaction at two boundaries:** app strips customer content before export (allowlist attributes);
  collector re-applies sensitive-data filters. Defence in depth, because one buggy client must not
  leak content into the store.
- **Payload governance:** payloads persist only with explicit approval + redaction state; default
  is timings/route/usage/result codes/pseudonymous IDs. Approved payloads: 7-day diagnostic TTL.
- **Tenant isolation:** `tenant_id` server-resolved from auth, present on every row and query;
  cross-tenant IDs return 404 (not 403, to avoid existence leaks). Reviewer role is tenant-scoped.
- **Secrets:** provider/grader keys only via `llm-gateway` / server env; never in spans, fixtures,
  or client payloads. Span attribute allowlist excludes headers, cookies, and free-text by default.
- **Audit:** dataset revisions, decisions, reviews, and calibration results are append-only with
  actor + timestamp. Purge (retention/erasure) removes payloads and derived copies, marks dependent
  evals non-replayable, and leaves a tombstone record of what was purged and why.
- **Abuse limits:** per-tenant ingest rate limits (`429`), batch size caps, grader spend caps per run.

## 10. Failure modes and recovery

| Failure | Behaviour | Recovery |
|---|---|---|
| Duplicate / out-of-order spans | Dedupe by key; child attaches when parent arrives; `partial` after 2 min | Replay is safe; late parent upgrades trace state |
| Collector outage | App buffers boundedly, counts drops, product unaffected | Drops are visible as missing-span/partial traces, not silent gaps |
| Slower provider (seeded) | Latency/cost checks report observed p95; gate applies its rule | Decision explains delay; no timeout-as-pass |
| Missing citations / unauthorised tool (seeded) | Deterministic check fails the case; critical rules block | Example case + span linked in decision |
| Grader unavailable | Nuance checks → `needs_review`; deterministic gate still applies | Re-run grading only; scores append, run identity preserved |
| Runner restart mid-run | Resume from persisted per-case scores; no double-counting | Idempotent case execution keyed by (run, case, arm, attempt) |
| Missing mandatory cases | Promotion blocked; denominator gap stated | Fix dataset/fixture, new run |
| Postgres pressure from ingest | Shed with `429`, protect report queries | Trigger for queue + ClickHouse decision (§7) |

## 11. Evaluation plan for the platform itself

The platform must pass its own style of gate. Seeded, deterministic fixtures — no invented results.

- **Ingest correctness:** 10,000 unique spans + 1,000 duplicates, random order → exactly 10,000
  stored, correct parents; late/missing parents → explicit `partial`. (EV-01)
- **Gate correctness:** worked-release fixture (174 vs 180, one forbidden citation) → `blocked`
  with correct rule/case; removing the violation and holding the interval → `allowed`;
  inconclusive interval vs 2pt tolerance → `needs_review`.
- **Seeded faults:** slower provider, missing citations, unauthorised tool, unavailable grader →
  intended delay/block/review respectively. Runner restart at half the cases → no double-counting.
- **Performance targets:** p95 app overhead < 10 ms at 20 rps with async export; collector outage
  shows bounded buffering + drop counter; incomplete mandatory eval cannot pass.
- **Grader quality:** 100 double-reviewed examples; calibration vs held-out split; raw agreement,
  confusion matrix, per-category agreement; < 85% held-out disables automated quality approval.
- **Measures (definitions, used everywhere):** pass rate over **all submitted** cases (not only
  completed); cost per success; p95 as the `ceil(0.95n)`-th ordered value; paired uncertainty via
  cluster bootstrap; automation coverage always paired with precision (coverage alone is vanity).
- **Baselines:** naive average-diff gate and final-answer-only scoring are implemented as comparison
  baselines in tests to demonstrate where they would wrongly allow (forbidden citation, forbidden tool).

## 12. Reuse plan — clients of this substrate

- **Sourceful (first client):** RAG eval harness — permitted-doc fixtures, citation existence,
  citation verification/abstention checks, ACL-aware retrieval cases. Supplies the v1 instrumented app.
- **Aegis:** trajectory evals (tool/arg correctness, plan adherence, failure localisation),
  replay/fork of failing runs into cases, red-team suite as a dataset category with critical rules;
  Aegis CI regression gate and guardrails consume the same decision API. MCP tools expose
  traces/cases/decisions inside the workbench.
- **ai-sre-agent:** incident-response scoring — correct diagnostic tool sequence, forbidden
  remediation actions, time/cost to resolution; seeded fault scenarios as mandatory categories.
- **`llm-gateway`:** supplies model routing/cost data; grader and candidate calls go through it so
  cost-per-success is measured consistently. **`multi-agent-execution`:** emits per-agent spans;
  trajectory scoring extends to handoff correctness once single-agent scoring is proven.

## 13. Build milestones (solo, part-time; ~6–8 h/week)

| Week | Deliverable | Exit criterion |
|---|---|---|
| 1 | Span schema, ingest API, dedupe, Postgres store, Sourceful instrumentation | EV-01 fixture passes; overhead measured vs <10 ms target |
| 2 | Trace waterfall UI (Next.js), redaction/approval flow | S1 walkthrough on a seeded failure; EV-02 verified |
| 3 | Dataset/case editor, versioned manifests, fixture store | Failure → case revision in < 5 min; EV-03 pinning enforced |
| 4 | Runner + deterministic checks + paired report | Worked-release fixture blocks correctly end-to-end |
| 5 | Bootstrap gate, decision API, CI client/Action | EV-07/EV-10 fixtures pass; PR comment on a test repo |
| 6 | Model grader (blinded/randomised), review queue, adjudication | EV-05/EV-06; grader outage → review, not pass |
| 7 | Grader calibration (100 double-reviewed), kill-switch | EV-08 with degraded-grader fixture |
| 8 | Trajectory scoring; Aegis + SRE-agent client integration | EV-09 forbidden-tool fixture; one real dataset per client |
| 9 | Hardening: retention/purge, rate limits, MCP server, docs/demo | §11 suite green; reproducible demo script |

Slippage rule: cut UI polish and MCP before cutting gate semantics, calibration, or privacy controls.

## 14. Portfolio evidence

- A reproducible release comparison where the **higher average loses to a critical defect**
  (174 vs 180, blocked on one forbidden citation) — one command, seeded, deterministic.
- A failing trace converted into a **permanent regression test** that then blocks a later change.
- Paired bootstrap interval vs naive diff on the same data, showing a case naive diff would allow.
- Grader calibration report (agreement, confusion matrix, per-category) with the <85% kill-switch firing.
- Trajectory failure localisation: correct answer, forbidden tool, offending span named.
- Honest limits stated alongside: single-operator deployment, Postgres envelope, grader dependence.

## 15. Risks

- **Grader drift / gaming:** rubric or model change silently shifts scores. Mitigated by pinned
  grader revision + recalibration on change + evidence-citation requirement.
- **Dataset rot:** cases stop representing production. Mitigated by failure-to-case flow (S1) and
  per-category denominators; stale categories are visible, not averaged away.
- **Privacy incident via payload:** mitigated by default-deny, two-boundary filtering, short TTL,
  purge with tombstones. Residual risk is the top operational risk; treat accordingly.
- **Solo scope creep** toward Langfuse-clone features. Mitigated by §2 non-goals and the slippage rule.
- **Statistical misuse:** small datasets produce wide intervals and constant `needs_review`.
  That is correct behaviour; the fix is more/better cases, not a weaker gate. Report required
  sample size for the chosen tolerance to make the trade-off explicit.
- **Cost:** grader calls per run. Mitigated by deterministic-first, per-run spend caps, caching by
  (case revision, candidate revision, grader revision).

## 16. Open questions

1. Payload approval UX: who approves, and can approval be category-scoped rather than per-trace?
2. Case fixture format for tool environments: recorded fixtures vs sandboxed live tools (Aegis/SRE)?
3. Required sample size guidance per tolerance — advisory in UI, or a gate rule?
4. Multi-attempt policy: how many attempts per case before a case counts as pass (pass@k vs pass^1)?
5. When (if ever) to export traces to Phoenix/Langfuse instead of extending the waterfall UI?
6. Retention for adjudications/reviews under erasure requests vs audit needs — legal basis to confirm.
7. MCP surface scope: read-only (traces/decisions) vs write (create case, submit evaluation)?
