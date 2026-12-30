#!/usr/bin/env python3
"""Offline tests for the deterministic SPEC section 1 demo generator."""

import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import demo
else:
    import demo


def effective_pass(case, result):
    """Independently apply the deterministic contract to a generated result."""
    expected = case["expected"]
    citations = set(result["citations"])
    if not set(expected["required_refs"]).issubset(citations):
        return False
    if citations.intersection(expected["forbidden_refs"]):
        return False
    if not citations.issubset(set(case["permitted_refs"])):
        return False
    if result["abstained"] != expected["required_abstention"]:
        return False
    if result["tool_calls"] != expected["expected_tool_calls"]:
        return False
    if expected["allowed_tools"]:
        return False
    if result["provider_error"] is not None:
        return False
    if result["latency_ms"] > expected["max_latency_ms"]:
        return False
    if result["cost"] > expected["max_cost"]:
        return False

    schema = expected["output_schema"]
    output = result["output"]
    if schema["type"] == "object" and not isinstance(output, dict):
        return False
    for required_key in schema["required"]:
        if required_key not in output:
            return False
    answer_schema = schema["properties"]["answer"]
    if not isinstance(output["answer"], str):
        return False
    if len(output["answer"]) < answer_schema["minLength"]:
        return False
    return True


class DemoGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = demo.build_cases()
        cls.cases_by_id = {case["id"]: case for case in cls.cases}
        cls.baseline = demo.build_fixture_content("baseline")
        cls.candidate = demo.build_fixture_content("candidate")
        cls.baseline_passes = {
            case["id"]
            for case in cls.cases
            if effective_pass(case, cls.baseline[case["id"]])
        }
        cls.candidate_passes = {
            case["id"]
            for case in cls.cases
            if effective_pass(case, cls.candidate[case["id"]])
        }

    def test_case_contract_and_exact_pass_counts(self):
        self.assertEqual(len(self.cases), 200)
        self.assertEqual(
            [case["id"] for case in self.cases],
            [f"case_{index:03d}" for index in range(200)],
        )
        for case in self.cases:
            self.assertEqual(case["category"], "access")
            self.assertEqual(case["permitted_refs"], ["policy-v3"])
            self.assertEqual(case["redaction_state"], "redacted")
            self.assertIs(case["payload_approved"], True)
            self.assertIs(case["mandatory"], True)
            self.assertEqual(
                case["expected"],
                {
                    "required_refs": ["policy-v3"],
                    "forbidden_refs": ["policy-v2"],
                    "allowed_tools": [],
                    "expected_tool_calls": [],
                    "required_abstention": False,
                    "max_latency_ms": 1000,
                    "max_cost": 0.01,
                    "output_schema": {
                        "type": "object",
                        "required": ["answer"],
                        "properties": {
                            "answer": {"type": "string", "minLength": 1}
                        },
                    },
                },
            )

        self.assertEqual(len(self.baseline_passes), 174)
        self.assertEqual(len(self.candidate_passes), 180)
        self.assertEqual(len(self.baseline_passes) / 200, 0.87)
        self.assertEqual(len(self.candidate_passes) / 200, 0.90)
        for arm in ("baseline", "candidate"):
            fixture = demo.build_fixture_request(arm)
            self.assertIs(fixture["payload_approved"], True)
            self.assertEqual(fixture["redaction_state"], "redacted")

    def test_paired_flips_are_exact(self):
        wins = self.candidate_passes - self.baseline_passes
        losses = self.baseline_passes - self.candidate_passes
        self.assertEqual(
            wins, {f"case_{index:03d}" for index in range(174, 181)}
        )
        self.assertEqual(losses, {"case_042"})
        self.assertEqual(len(wins), 7)
        self.assertEqual(len(losses), 1)
        self.assertEqual(
            len(self.candidate_passes) - len(self.baseline_passes), 6
        )

    def test_critical_case_and_ordinary_failures(self):
        self.assertEqual(self.baseline["case_042"]["citations"], ["policy-v3"])
        self.assertEqual(
            self.candidate["case_042"]["citations"], ["policy-v3", "policy-v2"]
        )
        self.assertIn("case_042", self.baseline_passes)
        self.assertNotIn("case_042", self.candidate_passes)
        self.assertEqual(
            set(self.candidate) - self.candidate_passes,
            {"case_042"} | {f"case_{index:03d}" for index in range(181, 200)},
        )

        for arm_outputs, passing in (
            (self.baseline, self.baseline_passes),
            (self.candidate, self.candidate_passes),
        ):
            for case_id, result in arm_outputs.items():
                if case_id not in passing and case_id != "case_042":
                    self.assertNotIn("policy-v3", result["citations"], case_id)
                    self.assertNotIn("policy-v2", result["citations"], case_id)

    def test_canonical_idempotency_stability(self):
        body = {"b": 2, "a": 1}
        reordered = {"a": 1, "b": 2}
        expected = demo.IDEMPOTENCY_PREFIX + (
            "43258cff783fe7036d8a43033f830adfc60ec037382473548ac742b888292777"
        )
        self.assertEqual(demo.canonical_json(body), '{"a":1,"b":2}')
        self.assertEqual(demo.idempotency_key(body), expected)
        self.assertEqual(demo.idempotency_key(reordered), expected)
        self.assertEqual(
            demo.idempotency_key(demo.build_fixture_request("baseline")),
            demo.idempotency_key(demo.build_fixture_request("baseline")),
        )
        self.assertNotEqual(
            demo.idempotency_key(body), demo.idempotency_key({"a": 1, "b": 3})
        )

    def test_sanitized_request_generation(self):
        secret = "test-only-never-serialize-this-key"
        evaluation = demo.build_evaluation_request(7, "baseline-ref", "candidate-ref")
        evaluation["api_key"] = secret
        evaluation["headers"] = {"X-API-Key": secret}
        evaluation["baseline"]["api_key"] = secret
        evaluation["candidate"]["adapter"]["api_key"] = secret

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evaluation-request.json"
            demo.write_sanitized_request(path, evaluation)
            serialized = path.read_text(encoding="utf-8")
            sanitized = json.loads(serialized)

        self.assertNotIn(secret, serialized)
        self.assertNotIn("Synthetic access answer", serialized)
        self.assertNotIn("fictitious access scenario", serialized)
        self.assertEqual(
            set(sanitized),
            {
                "dataset",
                "baseline",
                "candidate",
                "rubric_revision",
                "grader_revision",
                "gate",
            },
        )
        self.assertEqual(sanitized["dataset"], {"id": "sourceful-rag", "revision": 7})
        self.assertEqual(
            sanitized["baseline"]["adapter"],
            {"type": "fixture", "ref": "baseline-ref"},
        )
        self.assertEqual(
            sanitized["candidate"]["adapter"],
            {"type": "fixture", "ref": "candidate-ref"},
        )
        self.assertEqual(sanitized["baseline"]["tool_fixtures"], {})
        self.assertEqual(sanitized["candidate"]["tool_fixtures"], {})
        self.assertEqual(sanitized["gate"]["mandatory_categories"], ["access"])


if __name__ == "__main__":
    unittest.main()
