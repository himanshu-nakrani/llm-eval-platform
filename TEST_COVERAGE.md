# Coverage Delta

Baseline: `c42efb0088b17ba4551060a978cbb0b34c9cf202b7621d49188d8091ccb980fa`.

Reports compare the complete existing suite before new tests with the complete suite after test generation. Python uses `coverage.py` statement and branch arcs; frontend uses Vitest V8 line and branch summaries. Percentage-point deltas are calculated from the underlying covered/total counts, not from the providers' combined percentage.

## Summary

| Suite | Lines before | Lines after | Δ lines | Branches before | Branches after | Δ branches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Backend | 88.73% | 89.87% | +1.14 pp | 76.57% | 77.81% | +1.24 pp |
| CLI | 88.28% | 91.10% | +2.82 pp | 77.42% | 81.72% | +4.30 pp |
| SDK | 84.72% | 90.74% | +6.02 pp | 60.87% | 79.35% | +18.48 pp |
| Demo | 37.07% | 84.88% | +47.80 pp | 17.24% | 65.52% | +48.28 pp |
| Frontend | 67.57% | 73.63% | +6.06 pp | 77.10% | 78.29% | +1.19 pp |

Negative module deltas are retained. In particular, executing a previously unvisited file can expose additional partially covered branches and lower its branch percentage even while total coverage increases. Provider conventions for zero-total metrics are preserved.

## Backend and Python modules

| Module | Lines before | Lines after | Δ lines | Branches before | Branches after | Δ branches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **backend total** | 88.73% | 89.87% | +1.14 pp | 76.57% | 77.81% | +1.24 pp |
| app/__init__.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/auth.py | 98.11% | 98.11% | +0.00 pp | 93.75% | 93.75% | +0.00 pp |
| app/calibration_routes.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/calibration_service.py | 90.48% | 90.48% | +0.00 pp | 75.00% | 75.00% | +0.00 pp |
| app/checks.py | 87.80% | 87.80% | +0.00 pp | 73.76% | 73.76% | +0.00 pp |
| app/config.py | 89.61% | 89.61% | +0.00 pp | 80.00% | 80.00% | +0.00 pp |
| app/database.py | 82.35% | 82.35% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/dataset_routes.py | 92.59% | 92.59% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/dataset_service.py | 91.19% | 91.19% | +0.00 pp | 85.19% | 85.19% | +0.00 pp |
| app/errors.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/evaluation_routes.py | 91.11% | 91.11% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/evaluation_service.py | 88.29% | 88.29% | +0.00 pp | 80.18% | 80.18% | +0.00 pp |
| app/fixture_routes.py | 94.34% | 94.34% | +0.00 pp | 90.00% | 90.00% | +0.00 pp |
| app/fixture_service.py | 79.17% | 79.17% | +0.00 pp | 59.52% | 59.52% | +0.00 pp |
| app/grader_service.py | 77.62% | 88.81% | +11.19 pp | 58.33% | 76.67% | +18.33 pp |
| app/idempotency.py | 91.57% | 91.57% | +0.00 pp | 70.83% | 70.83% | +0.00 pp |
| app/identity_routes.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/main.py | 85.45% | 96.36% | +10.91 pp | 60.00% | 70.00% | +10.00 pp |
| app/models.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/privacy.py | 94.74% | 94.74% | +0.00 pp | 89.29% | 89.29% | +0.00 pp |
| app/retention_routes.py | 94.44% | 94.44% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/retention_service.py | 92.94% | 93.31% | +0.37 pp | 80.88% | 81.62% | +0.74 pp |
| app/retention_worker.py | 0.00% | 95.83% | +95.83 pp | 0.00% | 75.00% | +75.00 pp |
| app/review_routes.py | 98.00% | 98.00% | +0.00 pp | 83.33% | 83.33% | +0.00 pp |
| app/review_service.py | 93.13% | 93.13% | +0.00 pp | 80.36% | 80.36% | +0.00 pp |
| app/statistics.py | 69.23% | 70.14% | +0.90 pp | 52.78% | 55.56% | +2.78 pp |
| app/trace_routes.py | 95.41% | 95.41% | +0.00 pp | 90.91% | 90.91% | +0.00 pp |
| app/trace_service.py | 95.25% | 95.25% | +0.00 pp | 86.73% | 86.73% | +0.00 pp |

| Module | Lines before | Lines after | Δ lines | Branches before | Branches after | Δ branches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **cli total** | 88.28% | 91.10% | +2.82 pp | 77.42% | 81.72% | +4.30 pp |
| src/llm_eval_ci/__init__.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| src/llm_eval_ci/__main__.py | 0.00% | 100.00% | +100.00 pp | 0.00% | 50.00% | +50.00 pp |
| src/llm_eval_ci/cli.py | 78.90% | 93.58% | +14.68 pp | 61.11% | 94.44% | +33.33 pp |
| src/llm_eval_ci/client.py | 83.53% | 83.92% | +0.39 pp | 71.59% | 72.73% | +1.14 pp |
| src/llm_eval_ci/errors.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| src/llm_eval_ci/github.py | 85.00% | 85.00% | +0.00 pp | 75.00% | 75.00% | +0.00 pp |
| src/llm_eval_ci/models.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| src/llm_eval_ci/report.py | 95.54% | 95.54% | +0.00 pp | 94.44% | 94.44% | +0.00 pp |
| src/llm_eval_ci/security.py | 92.31% | 92.31% | +0.00 pp | 87.50% | 87.50% | +0.00 pp |

| Module | Lines before | Lines after | Δ lines | Branches before | Branches after | Δ branches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **sdk total** | 84.72% | 90.74% | +6.02 pp | 60.87% | 79.35% | +18.48 pp |
| src/llm_eval_instrumentation/__init__.py | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| src/llm_eval_instrumentation/exporter.py | 81.44% | 88.14% | +6.70 pp | 63.16% | 81.58% | +18.42 pp |
| src/llm_eval_instrumentation/fastapi.py | 92.86% | 92.86% | +0.00 pp | 50.00% | 50.00% | +0.00 pp |
| src/llm_eval_instrumentation/instrumentation.py | 87.50% | 87.50% | +0.00 pp | 50.00% | 50.00% | +0.00 pp |
| src/llm_eval_instrumentation/privacy.py | 94.23% | 94.23% | +0.00 pp | 85.00% | 85.00% | +0.00 pp |
| src/llm_eval_instrumentation/spans.py | 78.67% | 96.00% | +17.33 pp | 40.91% | 86.36% | +45.45 pp |

| Module | Lines before | Lines after | Δ lines | Branches before | Branches after | Δ branches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **demo total** | 37.07% | 84.88% | +47.80 pp | 17.24% | 65.52% | +48.28 pp |
| scripts/demo.py | 37.07% | 84.88% | +47.80 pp | 17.24% | 65.52% | +48.28 pp |

## Frontend modules

| Module | Lines before | Lines after | Δ lines | Branches before | Branches after | Δ branches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **frontend total** | 67.57% | 73.63% | +6.06 pp | 77.10% | 78.29% | +1.19 pp |
| app/calibrations/[calibration_id]/loading.tsx | 0.00% | 0.00% | +0.00 pp | 0.00% | 0.00% | +0.00 pp |
| app/calibrations/[calibration_id]/page.tsx | 0.00% | 0.00% | +0.00 pp | 0.00% | 0.00% | +0.00 pp |
| app/calibrations/page.tsx | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/datasets/[dataset_id]/page.tsx | 82.94% | 82.94% | +0.00 pp | 29.62% | 29.62% | +0.00 pp |
| app/datasets/page.tsx | 0.00% | 0.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/error.tsx | 0.00% | 100.00% | +100.00 pp | 100.00% | 50.00% | -50.00 pp |
| app/evaluations/[run_id]/page.tsx | 0.00% | 0.00% | +0.00 pp | 0.00% | 0.00% | +0.00 pp |
| app/evaluations/page.tsx | 0.00% | 93.93% | +93.93 pp | 100.00% | 62.50% | -37.50 pp |
| app/layout.tsx | 80.76% | 80.76% | +0.00 pp | 50.00% | 50.00% | +0.00 pp |
| app/loading.tsx | 0.00% | 100.00% | +100.00 pp | 0.00% | 100.00% | +100.00 pp |
| app/login/page.tsx | 0.00% | 100.00% | +100.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/not-found.tsx | 0.00% | 100.00% | +100.00 pp | 0.00% | 100.00% | +100.00 pp |
| app/page.tsx | 0.00% | 96.92% | +96.92 pp | 0.00% | 64.28% | +64.28 pp |
| app/retention/loading.tsx | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/retention/page.tsx | 94.33% | 94.33% | +0.00 pp | 73.33% | 73.33% | +0.00 pp |
| app/reviews/page.tsx | 0.00% | 0.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| app/traces/[trace_id]/page.tsx | 0.00% | 0.00% | +0.00 pp | 0.00% | 0.00% | +0.00 pp |
| app/traces/page.tsx | 0.00% | 0.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/arm-pin-card.tsx | 0.00% | 0.00% | +0.00 pp | 0.00% | 0.00% | +0.00 pp |
| components/calibration-form.tsx | 100.00% | 100.00% | +0.00 pp | 66.66% | 66.66% | +0.00 pp |
| components/calibration-report.tsx | 99.41% | 99.41% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/calibration-validation.tsx | 90.24% | 90.24% | +0.00 pp | 85.71% | 85.71% | +0.00 pp |
| components/case-results.tsx | 76.08% | 76.08% | +0.00 pp | 41.93% | 41.93% | +0.00 pp |
| components/dataset-forms.tsx | 77.36% | 77.36% | +0.00 pp | 81.57% | 81.57% | +0.00 pp |
| components/decision-badge.tsx | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/decision-panel.tsx | 86.17% | 86.17% | +0.00 pp | 30.76% | 30.76% | +0.00 pp |
| components/evaluation-form.tsx | 0.00% | 0.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/evaluation-history.tsx | 100.00% | 100.00% | +0.00 pp | 92.68% | 93.02% | +0.34 pp |
| components/evaluation-table.tsx | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/form-shared.ts | 36.36% | 36.36% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/login-form.tsx | 100.00% | 100.00% | +0.00 pp | 50.00% | 50.00% | +0.00 pp |
| components/main-navigation.tsx | 94.11% | 94.11% | +0.00 pp | 92.85% | 92.85% | +0.00 pp |
| components/purge-retention-form.tsx | 100.00% | 100.00% | +0.00 pp | 50.00% | 50.00% | +0.00 pp |
| components/release-outcomes.tsx | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/retention-tombstones.tsx | 97.77% | 97.77% | +0.00 pp | 75.00% | 75.00% | +0.00 pp |
| components/retention-warning.tsx | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/review-form.tsx | 96.55% | 96.55% | +0.00 pp | 66.66% | 66.66% | +0.00 pp |
| components/score-evidence.tsx | 33.33% | 33.33% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/trace-waterfall.tsx | 0.00% | 0.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| components/ui.tsx | 89.32% | 94.17% | +4.85 pp | 70.27% | 76.92% | +6.65 pp |
| lib/actions.ts | 82.95% | 92.61% | +9.66 pp | 83.82% | 87.50% | +3.68 pp |
| lib/api.ts | 61.22% | 61.22% | +0.00 pp | 75.00% | 75.00% | +0.00 pp |
| lib/arm-validation.ts | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| lib/auth-actions.ts | 100.00% | 100.00% | +0.00 pp | 66.66% | 66.66% | +0.00 pp |
| lib/auth-constants.ts | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| lib/calibration-constants.ts | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| lib/decision.ts | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| lib/errors.ts | 75.00% | 100.00% | +25.00 pp | 75.00% | 100.00% | +25.00 pp |
| lib/evaluation.ts | 71.83% | 71.83% | +0.00 pp | 52.63% | 52.63% | +0.00 pp |
| lib/format.ts | 88.00% | 88.00% | +0.00 pp | 82.35% | 82.35% | +0.00 pp |
| lib/governed.ts | 90.09% | 90.09% | +0.00 pp | 87.50% | 87.50% | +0.00 pp |
| lib/identity.ts | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| lib/json.ts | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
| lib/privacy.ts | 92.30% | 92.30% | +0.00 pp | 94.44% | 94.44% | +0.00 pp |
| lib/retention-actions.ts | 98.09% | 98.09% | +0.00 pp | 88.88% | 88.88% | +0.00 pp |
| lib/retention.ts | 96.96% | 96.96% | +0.00 pp | 90.90% | 90.90% | +0.00 pp |
| lib/session.ts | 58.62% | 97.24% | +38.62 pp | 81.25% | 91.66% | +10.41 pp |
| lib/trace.ts | 100.00% | 100.00% | +0.00 pp | 91.42% | 91.42% | +0.00 pp |
| lib/types.ts | 100.00% | 100.00% | +0.00 pp | 100.00% | 100.00% | +0.00 pp |
