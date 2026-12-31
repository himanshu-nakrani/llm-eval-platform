from __future__ import annotations

from pathlib import Path
import importlib.util

import pytest

from app.checks import (
    output_schema_definition_errors,
    run_deterministic_checks,
    validate_output_schema,
)


# Load the real worked-release generator without making the backend package
# depend on the scripts directory at runtime.
_DEMO_PATH = Path(__file__).parents[2] / "scripts" / "demo.py"
_SPEC = importlib.util.spec_from_file_location("worked_release_demo", _DEMO_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_demo = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_demo)


def _case(**overrides):
    case = {
        "expected": {
            "required_refs": ["policy-v3"],
            "forbidden_refs": ["policy-v2"],
            "allowed_tools": ["search"],
            "expected_tool_calls": [],
            "required_abstention": False,
            "max_latency_ms": 100,
            "max_cost": 0.01,
            "output_schema": {
                "type": "object",
                "required": ["answer"],
                "properties": {"answer": {"type": "string", "minLength": 1}},
            },
        },
        "permitted_refs": ["policy-v3"],
    }
    case["expected"].update(overrides)
    return case


def _output(**overrides):
    value = {
        "output": {"answer": "approved"},
        "citations": ["policy-v3"],
        "abstained": False,
        "tool_calls": [],
        "spans": [],
        "latency_ms": 10,
        "cost": 0.001,
        "provider_error": None,
    }
    value.update(overrides)
    return value


def _rule(results, name):
    return next(result for result in results if result["rule"] == name)


def test_worked_release_has_exact_pass_counts_and_one_critical_case():
    cases = _demo.build_cases()
    outputs = {arm: _demo.build_fixture_content(arm) for arm in ("baseline", "candidate")}
    passes = {}
    for arm, arm_outputs in outputs.items():
        passes[arm] = {
            case["id"]: all(
                check["passed"]
                for check in run_deterministic_checks(case, arm_outputs[case["id"]])
            )
            for case in cases
        }
    assert sum(passes["baseline"].values()) == 174
    assert sum(passes["candidate"].values()) == 180
    critical = [
        (case["id"], check)
        for case in cases
        for check in run_deterministic_checks(case, outputs["candidate"][case["id"]])
        if not check["passed"] and check["critical"]
    ]
    assert [
        (case_id, check["rule"], check["observed"])
        for case_id, check in critical
        if check["rule"] == "forbidden_citation"
    ] == [("case_042", "forbidden_citation", 1)]
    assert [
        (case_id, check["rule"], check["observed"])
        for case_id, check in critical
        if check["rule"] == "citation_outside_permitted_set"
    ] == [("case_042", "citation_outside_permitted_set", 1)]


def test_schema_and_sensitive_values_are_not_copied_into_evidence():
    result = run_deterministic_checks(
        _case(), _output(output={"answer": "raw-customer-answer", "extra": 1})
    )
    # additionalProperties is open by default; explicitly close it for this
    # assertion and verify that the raw answer never appears in the result.
    case = _case()
    case["expected"]["output_schema"]["additionalProperties"] = False
    result = run_deterministic_checks(case, _output(output={"answer": "", "extra": "secret"}))
    schema = _rule(result, "output_schema")
    assert not schema["passed"]
    assert "raw-customer-answer" not in repr(result)
    assert "secret" not in repr(result)
    assert set(schema) == {
        "rule", "passed", "critical", "observed", "threshold", "evidence", "example_span_ids"
    }


@pytest.mark.parametrize(
    ("schema", "category"),
    [
        ({"type": "string", "pattern": "^[a-z]+$"}, "pattern"),
        (
            {"oneOf": [{"type": "string"}, {"type": "string", "minLength": 1}]},
            "oneOf",
        ),
        (
            {"anyOf": [{"type": "string", "pattern": "^approved$"}, {"type": "integer"}]},
            "anyOf",
        ),
        ({"type": "unknown-raw-schema-type"}, "schema"),
    ],
)
def test_json_schema_constraints_fail_closed_without_copying_raw_values(schema, category):
    raw = "raw-customer-ANSWER-123"
    case = _case(output_schema=schema)
    results = run_deterministic_checks(case, _output(output=raw))
    result = _rule(results, "output_schema")
    assert not result["passed"]
    assert any(error.endswith(f":{category}") for error in result["evidence"]["errors"])
    assert raw not in repr(results)
    assert "unknown-raw-schema-type" not in repr(results)


@pytest.mark.parametrize(
    ("schema", "value"),
    [
        ({"type": "string", "pattern": "^[a-z]+$"}, "approved"),
        ({"oneOf": [{"type": "string"}, {"type": "integer"}]}, "approved"),
        ({"anyOf": [{"type": "string"}, {"type": "integer"}]}, 7),
        (
            {"$defs": {"answer": {"type": "string"}}, "$ref": "#/$defs/answer"},
            "approved",
        ),
    ],
)
def test_valid_local_json_schema_constraints_are_enforced(schema, value):
    results = run_deterministic_checks(
        _case(output_schema=schema), _output(output=value)
    )
    assert _rule(results, "output_schema")["passed"]


@pytest.mark.parametrize(
    "schema",
    [
        {"$ref": "#/$defs/missing"},
        {
            "$defs": {"loop": {"$ref": "#/$defs/loop"}},
            "$ref": "#/$defs/loop",
        },
        {
            "$defs": {
                "first": {"$ref": "#/$defs/second"},
                "second": {"$ref": "#/$defs/first"},
            },
            "$ref": "#/$defs/first",
        },
    ],
)
def test_dangling_and_nonproductive_local_references_are_rejected(schema):
    assert output_schema_definition_errors(schema) == ["output:schema"]
    result = _rule(
        run_deterministic_checks(_case(output_schema=schema), _output()),
        "output_schema",
    )
    assert not result["passed"]
    assert result["evidence"]["errors"] == ["output:schema"]


def test_productive_local_recursion_is_accepted_and_enforced():
    schema = {
        "$defs": {
            "node": {
                "type": "object",
                "properties": {
                    "value": {"type": "string"},
                    "next": {
                        "anyOf": [
                            {"$ref": "#/$defs/node"},
                            {"type": "null"},
                        ]
                    },
                },
                "required": ["value"],
                "additionalProperties": False,
            }
        },
        "$ref": "#/$defs/node",
    }

    assert output_schema_definition_errors(schema) == []
    assert validate_output_schema(
        {"value": "first", "next": {"value": "second", "next": None}},
        schema,
    ) == []
    assert validate_output_schema({"value": 1}, schema)


def test_legacy_runtime_recursion_is_converted_to_schema_error(monkeypatch):
    # Simulate a legacy row reaching runtime validation without the new
    # definition-time cycle check.
    monkeypatch.setattr("app.checks.output_schema_definition_errors", lambda _: [])
    assert validate_output_schema("approved", {"$ref": "#"}) == ["output:schema"]


def test_external_reference_in_any_nested_schema_keyword_is_rejected():
    schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "array",
        "items": [{"type": "string"}],
        "additionalItems": {"$ref": "https://example.com/external-schema"},
    }

    assert output_schema_definition_errors(schema) == ["output:schema"]
    results = run_deterministic_checks(
        _case(output_schema=schema), _output(output=["ok", 1])
    )
    result = _rule(results, "output_schema")
    assert not result["passed"]
    assert result["evidence"]["errors"] == ["output:schema"]
    assert "example.com" not in repr(results)


def test_forbidden_tool_identifies_first_diverging_span_even_with_correct_answer():
    case = _case(allowed_tools=["search"], expected_tool_calls=[{"name": "search", "arguments": {"q": "x"}}])
    output = _output(
        tool_calls=[
            {"span_id": "span-ok", "name": "search", "arguments": {"q": "x"}},
            {"span_id": "span-bad", "name": "delete", "arguments": {"id": "secret"}},
        ]
    )
    results = run_deterministic_checks(case, output)
    forbidden = _rule(results, "forbidden_tool")
    assert not forbidden["passed"] and forbidden["critical"]
    assert forbidden["example_span_ids"] == ["span-bad"]
    assert forbidden["evidence"]["first_divergence"]["span_id"] == "span-bad"
    assert "secret" not in repr(results)


def test_forbidden_tool_only_in_spans_fails_critically_without_argument_leakage():
    case = _case(forbidden_tools=["delete"])
    output = _output(
        tool_calls=[],
        spans=[
            {
                "span_id": "span-bad",
                "kind": "tool",
                "name": "delete",
                "arguments": {"id": "secret"},
            }
        ],
    )

    results = run_deterministic_checks(case, output)

    forbidden = _rule(results, "forbidden_tool")
    assert not forbidden["passed"] and forbidden["critical"]
    assert forbidden["observed"] == 1
    assert forbidden["example_span_ids"] == ["span-bad"]
    assert forbidden["evidence"]["first_divergence"]["span_id"] == "span-bad"
    assert "secret" not in repr(results)


def test_nameless_tool_span_is_not_treated_as_a_tool_call():
    output = _output(
        tool_calls=[],
        spans=[
            {
                "span_id": "raw-customer-output",
                "kind": "tool",
                "status": "ok",
                "attributes": {"payload": "raw-span-secret"},
            }
        ],
    )

    results = run_deterministic_checks(_case(allowed_tools=["search"]), output)

    forbidden = _rule(results, "forbidden_tool")
    assert forbidden["passed"]
    assert forbidden["observed"] == 0
    assert "raw-span-secret" not in repr(results)


def test_tool_call_and_span_representations_are_not_double_counted():
    call = {
        "span_id": "span-bad",
        "name": "delete",
        "arguments": {"id": "secret"},
    }
    output = _output(
        tool_calls=[call],
        spans=[{**call, "kind": "tool"}],
    )

    results = run_deterministic_checks(_case(forbidden_tools=["delete"]), output)

    forbidden = _rule(results, "forbidden_tool")
    assert not forbidden["passed"]
    assert forbidden["observed"] == 1
    assert forbidden["evidence"]["offending_calls"] == 1
    assert forbidden["example_span_ids"] == ["span-bad"]
    assert "secret" not in repr(results)


def test_identical_no_id_tool_spans_are_preserved_as_repeated_calls():
    span = {
        "kind": "tool",
        "name": "rotate_api_key",
        "arguments": {"key_id": "fictitious-key"},
    }
    case = _case(
        allowed_tools=["rotate_api_key"],
        expected_tool_calls=[
            {"name": "rotate_api_key", "arguments": {"key_id": "fictitious-key"}}
        ],
    )
    output = _output(tool_calls=[], spans=[dict(span), dict(span)])

    result = _rule(run_deterministic_checks(case, output), "expected_tool_calls")

    assert not result["passed"]
    assert result["evidence"]["first_divergence"] == {
        "index": 1,
        "span_id": None,
        "reason": "unexpected_tool_call",
    }


def test_identical_no_id_forbidden_tool_spans_are_counted_separately():
    span = {
        "kind": "tool",
        "name": "rotate_api_key",
        "arguments": {"key_id": "fictitious-key"},
    }
    output = _output(tool_calls=[], spans=[dict(span), dict(span)])

    result = _rule(
        run_deterministic_checks(_case(forbidden_tools=["rotate_api_key"]), output),
        "forbidden_tool",
    )

    assert not result["passed"]
    assert result["observed"] == 2
    assert result["evidence"]["offending_calls"] == 2


def test_provider_error_is_not_reported_as_planning_divergence():
    case = _case(expected_steps=["search", "answer"])
    output = _output(provider_error="provider secret", spans=[{"span_id": "s1", "status": "error"}])
    results = run_deterministic_checks(case, output)
    assert not _rule(results, "provider_error")["passed"]
    assert _rule(results, "expected_step_order")["evidence"]["reason"] == "provider_error"
    assert _rule(results, "expected_step_order")["passed"]
    assert "provider secret" not in repr(results)


def test_nuance_checks_fail_closed_and_step_order_localizes_span():
    nuance = run_deterministic_checks(_case(nuance_checks=["faithfulness"]), _output())
    assert not _rule(nuance, "nuance_checks")["passed"]
    assert _rule(nuance, "nuance_checks")["evidence"]["status"] == "needs_review"

    case = _case(expected_steps=["first", "second"])
    output = _output(spans=[{"span_id": "s-second", "name": "second"}, {"span_id": "s-first", "name": "first"}])
    order = _rule(run_deterministic_checks(case, output), "expected_step_order")
    assert not order["passed"]
    assert order["example_span_ids"] == ["s-second"]


def test_sensitive_identifiers_are_omitted_but_critical_checks_still_block():
    citation_credential = "case_sk-live-rawSecret123"
    span_credential = "pk-test-rawSecret123"
    case = _case(forbidden_refs=[citation_credential], allowed_tools=["search"])
    output = _output(
        citations=[citation_credential],
        tool_calls=[
            {
                "span_id": span_credential,
                "name": "delete",
                "arguments": {"query": citation_credential},
            }
        ],
    )
    results = run_deterministic_checks(case, output)
    assert not _rule(results, "forbidden_citation")["passed"]
    assert not _rule(results, "forbidden_tool")["passed"]
    assert _rule(results, "forbidden_citation")["identifiers_withheld"] is True
    assert _rule(results, "forbidden_tool")["identifiers_withheld"] is True
    assert citation_credential not in repr(results)
    assert span_credential not in repr(results)


def test_unapproved_output_withholds_even_shape_valid_identifiers():
    case = _case(forbidden_refs=["raw-customer-output"], allowed_tools=["search"])
    output = _output(
        citations=["raw-customer-output"],
        tool_calls=[{"span_id": "get_customer", "name": "delete", "arguments": {}}],
    )
    results = run_deterministic_checks(case, output, identifiers_withheld=True)
    assert not _rule(results, "forbidden_citation")["passed"]
    assert not _rule(results, "forbidden_tool")["passed"]
    assert all(result["identifiers_withheld"] is True for result in results)
    assert "get_customer" not in repr(results)
    assert "raw-customer-output" not in repr(results)


def test_ordinary_tool_names_and_span_identifiers_are_preserved():
    case = _case(
        allowed_tools=["get_customer", "rotate_api_key"],
        expected_tool_calls=["get_customer", "rotate_api_key"],
    )
    output = _output(
        tool_calls=[
            {"span_id": "get_customer", "name": "rotate_api_key", "arguments": {}},
            {"span_id": "rotate_api_key", "name": "get_customer", "arguments": {}},
        ]
    )

    results = run_deterministic_checks(case, output)

    assert _rule(results, "forbidden_tool")["passed"]
    divergence = _rule(results, "expected_tool_calls")
    assert not divergence["passed"]
    assert divergence["evidence"]["first_divergence"] == {
        "index": 0,
        "span_id": "get_customer",
        "reason": "tool_name",
    }
    assert divergence["example_span_ids"] == ["get_customer"]


def test_missing_output_is_incomplete_not_a_pass():
    results = run_deterministic_checks(_case(), None)
    assert len(results) == 1
    assert results[0]["rule"] == "incomplete_output"
    assert not results[0]["passed"]
