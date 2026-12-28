# LLM Evaluation & Observability Platform

Decide whether to ship a release: trace waterfall, frozen datasets, paired baseline-vs-candidate comparison, grader calibration, CI gate. Aggregate gains never cancel a critical violation.

## First release
- OTel span ingestion, redaction, dedupe by tenant/trace/span
- Deterministic checks first, blinded model grader second
- Judge calibration vs 100 double-reviewed examples; <85% agreement disables auto-approval
- Paired bootstrap CI for pass-rate change; inconclusive -> human review

## Build order
1. Trace viewer + exact checks
2. Dataset editor + paired comparison + CI status
3. Model grader once human-labelled set exists

---
Private portfolio project. Spec: GenAI Project Specifications (2026-12-29). Build order across portfolio: llm-eval-platform -> ai-sre-agent -> multi-agent-execution (with Aegis) -> llm-gateway.
