# Fictitious release-demo data

`scripts/demo.py` is the source of truth; no generated JSON is checked in. It creates 200 synthetic, approved, redacted `access` cases and two arm-output fixtures through the real API. No customer data or real policy text is used.

Baseline passes 174 cases and candidate passes 180. Candidate wins `case_174` through `case_180`, but loses `case_042` because it cites forbidden `policy-v2` alongside required `policy-v3`. The expected real decision is therefore `blocked`, despite the net +6 improvement.

Run against the configured service:

```sh
python3 scripts/demo.py
```

The script reads `EVAL_API_URL`, `EVAL_API_KEY`, and optionally `EVAL_REPORT_BASE_URL`. It prints only a sanitized decision summary and report URL. `--print-request PATH` prepares the real fixture and dataset pins, writes the allowlisted evaluation body to `PATH`, and skips evaluation submission.

Run the generator tests without a service:

```sh
python3 -m unittest scripts.test_demo
```
