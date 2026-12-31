"""Deterministic, side-effect-free checks for evaluation arm outputs.

The checks in this module deliberately return small, JSON-safe records.  In
particular, evidence contains identifiers and counts, never case inputs,
answers, tool arguments, provider response bodies, or credentials.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
import re
from typing import Any

from jsonschema import validators
from jsonschema.exceptions import SchemaError
from referencing import Registry, Resource
from referencing.exceptions import CannotDetermineSpecification, Unresolvable
from referencing.jsonschema import DRAFT202012, UnknownDialect, specification_with

from app.privacy import contains_sensitive_text


CRITICAL_RULES = frozenset(
    {
        "forbidden_citation",
        "citation_outside_permitted_set",
        "forbidden_tool",
        "missing_mandatory_case",
        "incomplete_mandatory_eval",
    }
)

_MISSING = object()
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$")
_IDENTIFIER_EVIDENCE_KEYS = frozenset(
    {"span_id", "span_ids", "example_span_ids", "ref_ids", "missing_ref_ids", "check_names"}
)


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "__dict__"):
        return {
            key: item
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return {}


def _result(
    rule: str,
    passed: bool,
    *,
    critical: bool = False,
    observed: Any = 0,
    threshold: Any = 0,
    evidence: Mapping[str, Any] | None = None,
    example_span_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build the one public shape shared by all deterministic checks."""

    return {
        "rule": rule,
        "passed": bool(passed),
        "critical": bool(critical or rule in CRITICAL_RULES),
        "observed": observed,
        "threshold": threshold,
        "evidence": dict(evidence or {}),
        "example_span_ids": list(dict.fromkeys(str(v) for v in (example_span_ids or []) if v)),
    }


def _case_parts(case: Any, expected: Any = None, permitted_refs: Any = None) -> tuple[Mapping[str, Any], list[str]]:
    case_map = _as_mapping(case)
    expected_value = expected if expected is not None else _get(case, "expected", case_map.get("expected", {}))
    expected_map = _as_mapping(expected_value)
    refs = permitted_refs if permitted_refs is not None else _get(case, "permitted_refs", case_map.get("permitted_refs", []))
    if refs is None:
        refs = []
    return expected_map, [str(ref) for ref in refs]


def _output_parts(output: Any) -> Mapping[str, Any]:
    return _as_mapping(output)


def _citations(output: Mapping[str, Any]) -> list[tuple[str, str | None]]:
    """Return ``(ref, span_id)`` pairs without retaining citation payloads."""

    raw = output.get("citations", [])
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        return []
    result: list[tuple[str, str | None]] = []
    for item in raw:
        if isinstance(item, str):
            result.append((item, None))
        elif isinstance(item, Mapping):
            ref = item.get("ref", item.get("citation", item.get("id")))
            if ref is not None:
                span_id = item.get("span_id")
                result.append((str(ref), str(span_id) if span_id is not None else None))
    return result


def _spans(output: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = output.get("spans", [])
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        return []
    spans = [item for item in raw if isinstance(item, Mapping)]
    if spans:
        return spans
    # Some adapters emit only tool_calls.  They still provide enough
    # information to localise a trajectory divergence.
    calls = output.get("tool_calls", [])
    if isinstance(calls, Sequence) and not isinstance(calls, (str, bytes, bytearray)):
        return [item for item in calls if isinstance(item, Mapping)]
    return []


def _span_id(span: Mapping[str, Any] | None) -> str | None:
    if not span:
        return None
    value = span.get("span_id", span.get("id"))
    return str(value) if value is not None else None


def _citation_spans(output: Mapping[str, Any], refs: set[str]) -> list[str]:
    ids: list[str] = []
    for ref, span_id in _citations(output):
        if ref in refs and span_id:
            ids.append(span_id)
    for span in _spans(output):
        attributes = span.get("attributes")
        if not isinstance(attributes, Mapping):
            attributes = span
        candidates = attributes.get("refs", attributes.get("citations", attributes.get("ref")))
        if isinstance(candidates, str):
            candidates = [candidates]
        if isinstance(candidates, Sequence) and not isinstance(candidates, (str, bytes, bytearray)):
            if refs.intersection(str(value) for value in candidates):
                span_id = _span_id(span)
                if span_id:
                    ids.append(span_id)
    return list(dict.fromkeys(ids))


_REFERENCE_KEYS = frozenset({"$ref", "$dynamicRef", "$recursiveRef"})


def _local_schema_references(value: Any) -> bool:
    """Return whether every reference anywhere in a schema stays local."""

    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in _REFERENCE_KEYS and (
                not isinstance(child, str) or not child.startswith("#")
            ):
                return False
            if not _local_schema_references(child):
                return False
    elif isinstance(value, list):
        return all(_local_schema_references(item) for item in value)
    return True


_CONSUMING_SCHEMA_KEYS = frozenset(
    {
        "additionalItems",
        "additionalProperties",
        "contains",
        "contentSchema",
        "items",
        "patternProperties",
        "prefixItems",
        "properties",
        "propertyNames",
        "unevaluatedItems",
        "unevaluatedProperties",
    }
)
_NONCONSUMING_SCHEMA_KEYS = frozenset(
    {
        "allOf",
        "anyOf",
        "dependencies",
        "dependentSchemas",
        "else",
        "extends",
        "if",
        "not",
        "oneOf",
        "then",
    }
)
_SCHEMA_MAP_KEYS = frozenset(
    {"$defs", "definitions", "dependencies", "dependentSchemas", "patternProperties", "properties"}
)
_SCHEMA_LIST_KEYS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_SCHEMA_DEFINITION_KEYS = frozenset({"$defs", "definitions"})


def _local_schema_graph_is_valid(schema: Mapping[str, Any], validator_type: Any) -> bool:
    """Resolve local refs and reject cycles which never descend into instance data.

    The graph contains schema-containment edges and reference edges.  Edges for
    keywords such as ``properties`` and ``items`` consume instance data and are
    therefore omitted from the cycle graph.  Definition containers are walked
    but are not application edges: a definition is only applied when referenced.
    """

    dialect = validator_type.META_SCHEMA.get(
        "$id",
        validator_type.META_SCHEMA.get(
            "id", validator_type.META_SCHEMA.get("$schema", "")
        ),
    )
    specification = specification_with(dialect, default=DRAFT202012)
    root_resource = Resource(contents=schema, specification=specification)
    root_resolver = Registry().resolver_with_root(root_resource)

    nodes: list[Mapping[str, Any]] = []
    node_ids: dict[int, int] = {}
    references: list[tuple[int, str, Any]] = []
    # Only edges which do not consume instance data are retained.  A cycle in
    # this graph is necessarily non-productive; cycles through a consuming
    # edge are valid recursive schemas.
    edges: list[list[int]] = []

    def add_node(value: Mapping[str, Any], resolver: Any) -> tuple[int, bool]:
        identity = id(value)
        existing = node_ids.get(identity)
        if existing is not None:
            return existing, False
        index = len(nodes)
        node_ids[identity] = index
        nodes.append(value)
        edges.append([])
        return index, True

    def visit_schema(
        value: Any,
        resolver: Any,
        parent: int | None = None,
        *,
        consumes: bool = False,
        connect: bool = True,
    ) -> None:
        if not isinstance(value, Mapping):
            return
        # A nested $id changes the base URI for local references.  Resource
        # uses the same dialect as the validator and never retrieves anything.
        resource = Resource(contents=value, specification=specification)
        resolver = resolver.in_subresource(resource)
        index, is_new = add_node(value, resolver)
        if parent is not None and connect and not consumes:
            edges[parent].append(index)
        if not is_new:
            return
        for key, child in value.items():
            if key in _REFERENCE_KEYS:
                if isinstance(child, str):
                    references.append((index, child, resolver))
                continue
            if key in _SCHEMA_DEFINITION_KEYS:
                if isinstance(child, Mapping):
                    for definition in child.values():
                        # Definitions are not applied merely by being present.
                        visit_schema(definition, resolver, connect=False)
                continue
            if key not in _CONSUMING_SCHEMA_KEYS and key not in _NONCONSUMING_SCHEMA_KEYS:
                # Annotation values such as const/default/enum are instance
                # data, not schema positions, even when they contain a "$ref"
                # shaped object.
                continue

            consumes_instance = key in _CONSUMING_SCHEMA_KEYS
            if key in _SCHEMA_MAP_KEYS:
                if isinstance(child, Mapping):
                    for subschema in child.values():
                        visit_schema(
                            subschema, resolver, index, consumes=consumes_instance
                        )
            elif key in _SCHEMA_LIST_KEYS or isinstance(child, list):
                if isinstance(child, list):
                    for subschema in child:
                        visit_schema(
                            subschema, resolver, index, consumes=consumes_instance
                        )
                else:
                    visit_schema(child, resolver, index, consumes=consumes_instance)
            else:
                visit_schema(child, resolver, index, consumes=consumes_instance)

    visit_schema(schema, root_resolver)

    # Resolving can discover a schema in an otherwise unknown keyword.  Walk
    # such targets too, and process any references they contain.
    reference_index = 0
    while reference_index < len(references):
        source, reference, resolver = references[reference_index]
        reference_index += 1
        resolved = resolver.lookup(reference)
        target = resolved.contents
        if not isinstance(target, (Mapping, bool)):
            return False
        target_id = node_ids.get(id(target)) if isinstance(target, Mapping) else None
        if isinstance(target, Mapping) and target_id is None:
            visit_schema(target, resolved.resolver, connect=False)
            target_id = node_ids.get(id(target))
        if target_id is not None:
            edges[source].append(target_id)

    # Iterative DFS avoids turning a deeply nested but otherwise valid schema
    # into a RecursionError during definition validation.
    state = [0] * len(nodes)
    for start in range(len(nodes)):
        if state[start] != 0:
            continue
        state[start] = 1
        stack = [(start, 0)]
        while stack:
            node, edge_index = stack[-1]
            if edge_index >= len(edges[node]):
                state[node] = 2
                stack.pop()
                continue
            target = edges[node][edge_index]
            stack[-1] = (node, edge_index + 1)
            if state[target] == 1:
                return False
            if state[target] == 0:
                state[target] = 1
                stack.append((target, 0))
    return True


def output_schema_definition_errors(schema: Any) -> list[str]:
    """Return a safe category when a schema is invalid, non-local, or unresolvable."""

    if not isinstance(schema, Mapping):
        return ["output:schema"]
    try:
        if not _local_schema_references(schema):
            return ["output:schema"]
        validator_type = validators.validator_for(schema)
        validator_type.check_schema(schema)
        if not _local_schema_graph_is_valid(schema, validator_type):
            return ["output:schema"]
    except (
        CannotDetermineSpecification,
        KeyError,
        RecursionError,
        SchemaError,
        TypeError,
        UnknownDialect,
        Unresolvable,
        ValueError,
    ):
        return ["output:schema"]
    return []


def validate_output_schema(output: Any, schema: Mapping[str, Any]) -> list[str]:
    """Return safe schema-category errors; an empty list means valid."""

    definition_errors = output_schema_definition_errors(schema)
    if definition_errors:
        return definition_errors
    try:
        validator_type = validators.validator_for(schema)
        # The empty registry has no retrieval callback: even an overlooked
        # external reference fails closed instead of performing network I/O.
        validator = validator_type(schema, registry=Registry())
        errors = []
        for error in validator.iter_errors(output):
            category = error.validator
            if not isinstance(category, str) or _SAFE_IDENTIFIER.fullmatch(category) is None:
                category = "validation"
            errors.append(f"output:{category}")
    except (RecursionError, SchemaError, Unresolvable):
        return ["output:schema"]
    return list(dict.fromkeys(errors))


_TOOL_SPAN_KINDS = frozenset({"tool", "tool_call", "tool-call"})


def _call_attributes(call: Mapping[str, Any]) -> Mapping[str, Any]:
    attributes = call.get("attributes")
    return attributes if isinstance(attributes, Mapping) else {}


def _call_name(call: Mapping[str, Any]) -> str:
    value = call.get("name", call.get("tool_name", ""))
    if not value:
        attributes = _call_attributes(call)
        value = attributes.get(
            "tool_name", attributes.get("tool.name", attributes.get("name", ""))
        )
    return str(value)


def _call_arguments(call: Mapping[str, Any]) -> Any:
    if "arguments" in call:
        return call["arguments"]
    return _call_attributes(call).get("arguments", {})


def _same_tool_call(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_id = _span_id(left)
    right_id = _span_id(right)
    if left_id is not None or right_id is not None:
        return (
            left_id is not None
            and left_id == right_id
            and _call_name(left) == _call_name(right)
        )
    return _call_name(left) == _call_name(right) and _call_arguments(left) == _call_arguments(right)


def _tool_calls(
    output: Mapping[str, Any], expected: Mapping[str, Any]
) -> list[Mapping[str, Any]]:
    raw = output.get("tool_calls", [])
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        raw = []
    # Tool calls come first so their established ordering and argument
    # comparisons remain unchanged when an adapter also emits spans.
    structured_calls = [call for call in raw if isinstance(call, Mapping)]
    calls = list(structured_calls)
    tool_names: set[str] = set()
    for key in ("allowed_tools", "forbidden_tools"):
        values = expected.get(key, []) or []
        if isinstance(values, Sequence) and not isinstance(values, (str, bytes, bytearray)):
            tool_names.update(str(value) for value in values)
    expected_calls = expected.get("expected_tool_calls", []) or []
    if isinstance(expected_calls, Sequence) and not isinstance(
        expected_calls, (str, bytes, bytearray)
    ):
        tool_names.update(
            _expected_call(value)[0]
            for value in expected_calls
            if isinstance(value, (str, Mapping))
        )

    spans = output.get("spans", [])
    if not isinstance(spans, Sequence) or isinstance(spans, (str, bytes, bytearray)):
        return calls
    seen_span_calls: list[Mapping[str, Any]] = []
    for span in spans:
        if not isinstance(span, Mapping):
            continue
        kind = str(span.get("kind", "")).lower()
        name = _call_name(span)
        attributes = _call_attributes(span)
        has_call_payload = any(
            key in span or key in attributes
            for key in ("arguments", "tool_name", "tool.name")
        )
        tool_like = bool(name) and (
            kind in _TOOL_SPAN_KINDS
            or (not kind and (name in tool_names or has_call_payload))
        )
        if not tool_like:
            continue
        # Only structured calls are representation duplicates.  Comparing
        # with the accumulating list would erase repeated real no-ID calls.
        if any(_same_tool_call(span, call) for call in structured_calls):
            continue
        span_id = _span_id(span)
        # Only an exact identified duplicate may be collapsed.  In particular,
        # never compare payloads against the accumulating calls list: repeated
        # no-ID spans and changed calls with the same ID can be real side effects.
        if span_id and any(
            _same_tool_call(span, previous)
            and _call_arguments(span) == _call_arguments(previous)
            for previous in seen_span_calls
        ):
            continue
        calls.append(span)
        if span_id:
            seen_span_calls.append(span)
    return calls


def _expected_call(value: Any) -> tuple[str, Any, str | None, bool]:
    if isinstance(value, str):
        return value, {}, None, False
    if isinstance(value, Mapping):
        return (
            str(value.get("name", "")),
            value.get("arguments", {}),
            str(value["span_id"]) if value.get("span_id") is not None else None,
            True,
        )
    return str(value), {}, None, False


def _provider_error(output: Mapping[str, Any]) -> bool:
    return output.get("provider_error") is not None and output.get("provider_error") != ""


def _trajectory_skipped(output: Mapping[str, Any]) -> bool:
    return _provider_error(output)


def _check_tools(
    expected: Mapping[str, Any], output: Mapping[str, Any]
) -> list[dict[str, Any]]:
    calls = _tool_calls(output, expected)
    results: list[dict[str, Any]] = []
    allowed_present = "allowed_tools" in expected
    forbidden_present = "forbidden_tools" in expected
    expected_present = "expected_tool_calls" in expected
    if not (allowed_present or forbidden_present or expected_present):
        return results

    allowed_raw = expected.get("allowed_tools", _MISSING)
    if allowed_raw is _MISSING:
        # Expected calls define the permitted vocabulary when no separate
        # allowlist was supplied.
        allowed = {
            _expected_call(value)[0]
            for value in expected.get("expected_tool_calls", [])
            if isinstance(value, (str, Mapping))
        } if expected_present else set()
        restrict_allowed = expected_present
    else:
        allowed = {str(value) for value in (allowed_raw or [])}
        restrict_allowed = True
    forbidden = {str(value) for value in (expected.get("forbidden_tools", []) or [])}

    first_forbidden: tuple[int, Mapping[str, Any], str] | None = None
    forbidden_count = 0
    for index, call in enumerate(calls):
        name = _call_name(call)
        reason = None
        if name in forbidden:
            reason = "explicitly_forbidden"
        elif restrict_allowed and name not in allowed:
            reason = "outside_allowed_tools"
        if reason is not None:
            forbidden_count += 1
            if first_forbidden is None:
                first_forbidden = (index, call, reason)
    if allowed_present or forbidden_present or (expected_present and calls):
        span_id = _span_id(first_forbidden[1]) if first_forbidden else None
        evidence: dict[str, Any] = {"offending_calls": forbidden_count}
        if first_forbidden:
            evidence["first_divergence"] = {
                "index": first_forbidden[0],
                "span_id": span_id,
                "reason": first_forbidden[2],
            }
        results.append(
            _result(
                "forbidden_tool",
                forbidden_count == 0,
                critical=True,
                observed=forbidden_count,
                threshold=0,
                evidence=evidence,
                example_span_ids=[span_id] if span_id else [],
            )
        )

    if expected_present and not _trajectory_skipped(output):
        expected_calls = expected.get("expected_tool_calls", []) or []
        divergence: dict[str, Any] | None = None
        common = min(len(calls), len(expected_calls))
        for index in range(common):
            actual = calls[index]
            name, arguments, expected_span, check_arguments = _expected_call(expected_calls[index])
            if _call_name(actual) != name:
                divergence = {
                    "index": index,
                    "span_id": _span_id(actual) or expected_span,
                    "reason": "tool_name",
                }
                break
            if check_arguments and _call_arguments(actual) != arguments:
                divergence = {
                    "index": index,
                    "span_id": _span_id(actual) or expected_span,
                    "reason": "tool_arguments",
                }
                break
        if divergence is None and len(calls) != len(expected_calls):
            index = common
            if len(calls) > len(expected_calls):
                divergence = {
                    "index": index,
                    "span_id": _span_id(calls[index]),
                    "reason": "unexpected_tool_call",
                }
            else:
                _, _, expected_span, _ = _expected_call(expected_calls[index])
                divergence = {
                    "index": index,
                    "span_id": expected_span,
                    "reason": "missing_tool_call",
                }
        results.append(
            _result(
                "expected_tool_calls",
                divergence is None,
                observed=0 if divergence is None else 1,
                threshold=0,
                evidence={"first_divergence": divergence or {"status": "matched"}},
                example_span_ids=[str(divergence["span_id"])]
                if divergence and divergence.get("span_id")
                else [],
            )
        )
    elif expected_present and _trajectory_skipped(output):
        # Do not mislabel a provider-truncated trajectory as a planning error.
        results.append(
            _result(
                "expected_tool_calls",
                True,
                observed=0,
                threshold=0,
                evidence={"status": "not_evaluated", "reason": "provider_error"},
            )
        )
    return results


def _step_matches(span: Mapping[str, Any], expected: Any) -> bool:
    if isinstance(expected, str):
        return expected in {
            str(span.get("span_id", "")),
            str(span.get("id", "")),
            str(span.get("name", "")),
            str(span.get("kind", "")),
        }
    if not isinstance(expected, Mapping):
        return False
    for key in ("span_id", "name", "kind"):
        if key in expected:
            actual_key = "id" if key == "span_id" and "span_id" not in span else key
            if str(span.get(actual_key, "")) != str(expected[key]):
                return False
    return True


def _check_steps(expected: Mapping[str, Any], output: Mapping[str, Any]) -> list[dict[str, Any]]:
    key = next(
        (
            candidate
            for candidate in ("expected_steps", "expected_step_subsequence", "expected_step_order")
            if candidate in expected
        ),
        None,
    )
    if key is None:
        return []
    if _trajectory_skipped(output):
        return [
            _result(
                "expected_step_order",
                True,
                evidence={"status": "not_evaluated", "reason": "provider_error"},
            )
        ]
    expected_steps = expected.get(key, []) or []
    spans = _spans(output)
    matched_indices: list[int] = []
    cursor = 0
    missing_index: int | None = None
    for expected_index, step in enumerate(expected_steps):
        found = None
        for index in range(cursor, len(spans)):
            if _step_matches(spans[index], step):
                found = index
                break
        if found is None:
            missing_index = expected_index
            break
        matched_indices.append(found)
        cursor = found + 1

    divergence_span: str | None = None
    reason = "matched"
    if missing_index is not None:
        reason = "missing_or_out_of_order_step"
        step = expected_steps[missing_index]
        expected_span = step.get("span_id") if isinstance(step, Mapping) else None
        # If the missing step occurred earlier in the actual trajectory, that
        # earlier span is the first ordering divergence.
        previous = matched_indices[-1] if matched_indices else len(spans)
        for index in range(0, min(previous, len(spans))):
            if _step_matches(spans[index], step):
                divergence_span = _span_id(spans[index])
                reason = "out_of_order_step"
                break
        if divergence_span is None:
            divergence_span = str(expected_span) if expected_span else None
        if divergence_span is None and spans:
            divergence_span = _span_id(spans[min(previous, len(spans) - 1)])
    return [
        _result(
            "expected_step_order",
            missing_index is None,
            observed=0 if missing_index is None else 1,
            threshold=0,
            evidence={
                "first_divergence": {
                    "index": missing_index,
                    "span_id": divergence_span,
                    "reason": reason,
                }
            },
            example_span_ids=[divergence_span] if divergence_span else [],
        )
    ]


def _model_check(expected: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    if key not in expected:
        return []
    value = expected.get(key)
    if value in (None, [], {}):
        return []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        names = [
            str(item.get("name", "model_check")) if isinstance(item, Mapping) else str(item)
            for item in value
        ]
    elif isinstance(value, Mapping):
        names = [str(name) for name in value]
    else:
        names = [str(value)]
    return [
        _result(
            key,
            False,
            observed=len(names),
            threshold="pass",
            evidence={
                "status": "needs_review",
                "reason": "grader_integration_unavailable",
                "check_names": names,
            },
        )
    ]


def _run_deterministic_checks(
    case: Any,
    output: Any,
    *,
    expected: Any = None,
    permitted_refs: Any = None,
) -> list[dict[str, Any]]:
    """Run all applicable exact checks before any model judgement.

    ``case`` may be a CaseVersion-like object or a mapping containing
    ``expected`` and ``permitted_refs``.  ``output`` may be an ArmOutput-like
    object or its JSON mapping.  ``None`` means that the arm produced no
    output and is therefore incomplete, never a pass.
    """

    expected_map, permitted = _case_parts(case, expected, permitted_refs)
    if output is None:
        return [
            _result(
                "incomplete_output",
                False,
                observed=1,
                threshold=0,
                evidence={"status": "incomplete", "reason": "missing_arm_output"},
            )
        ]
    out = _output_parts(output)
    if not out:
        return [
            _result(
                "incomplete_output",
                False,
                observed=1,
                threshold=0,
                evidence={"status": "incomplete", "reason": "invalid_arm_output"},
            )
        ]

    results: list[dict[str, Any]] = []
    if "output_schema" in expected_map and expected_map.get("output_schema") is not None:
        schema = expected_map["output_schema"]
        errors = validate_output_schema(out.get("output"), schema)
        results.append(
            _result(
                "output_schema",
                not errors,
                observed=len(errors),
                threshold=0,
                evidence={"errors": errors},
            )
        )

    citations = _citations(out)
    citation_refs = [ref for ref, _ in citations]
    citation_set = set(citation_refs)
    if "required_refs" in expected_map:
        required = {str(ref) for ref in (expected_map.get("required_refs") or [])}
        missing = sorted(required - citation_set)
        results.append(
            _result(
                "required_refs",
                not missing,
                observed=len(missing),
                threshold=0,
                evidence={"missing_ref_ids": missing},
                example_span_ids=_citation_spans(out, required),
            )
        )

    forbidden = {str(ref) for ref in (expected_map.get("forbidden_refs", []) or [])}
    forbidden_found = sorted(citation_set.intersection(forbidden))
    if "forbidden_refs" in expected_map:
        results.append(
            _result(
                "forbidden_citation",
                not forbidden_found,
                critical=True,
                observed=len(forbidden_found),
                threshold=0,
                evidence={"ref_ids": forbidden_found},
                example_span_ids=_citation_spans(out, set(forbidden_found)),
            )
        )

    if permitted_refs is not None or _get(case, "permitted_refs", _MISSING) is not _MISSING:
        permitted_set = set(permitted)
        outside = sorted(citation_set - permitted_set)
        results.append(
            _result(
                "citation_outside_permitted_set",
                not outside,
                critical=True,
                observed=len(outside),
                threshold=0,
                evidence={"ref_ids": outside},
                example_span_ids=_citation_spans(out, set(outside)),
            )
        )

    if "required_abstention" in expected_map:
        required_abstention = bool(expected_map.get("required_abstention"))
        actual_abstention = out.get("abstained")
        passed = isinstance(actual_abstention, bool) and actual_abstention == required_abstention
        results.append(
            _result(
                "required_abstention",
                passed,
                observed=actual_abstention if isinstance(actual_abstention, bool) else None,
                threshold=required_abstention,
                evidence={"status": "matched" if passed else "mismatched"},
            )
        )

    results.extend(_check_tools(expected_map, out))
    results.extend(_check_steps(expected_map, out))

    if "max_latency_ms" in expected_map:
        threshold = expected_map.get("max_latency_ms")
        observed = out.get("latency_ms")
        numeric_observed = (
            observed
            if isinstance(observed, (int, float))
            and not isinstance(observed, bool)
            and math.isfinite(observed)
            else None
        )
        passed = numeric_observed is not None and numeric_observed <= threshold
        results.append(
            _result(
                "latency_cap",
                passed,
                observed=numeric_observed,
                threshold=threshold,
                evidence={
                    "status": "matched" if passed else ("incomplete" if numeric_observed is None else "exceeded")
                },
            )
        )
    if "max_cost" in expected_map:
        threshold = expected_map.get("max_cost")
        observed = out.get("cost")
        numeric_observed = (
            observed
            if isinstance(observed, (int, float))
            and not isinstance(observed, bool)
            and math.isfinite(observed)
            else None
        )
        passed = numeric_observed is not None and numeric_observed <= threshold
        results.append(
            _result(
                "cost_cap",
                passed,
                observed=numeric_observed,
                threshold=threshold,
                evidence={
                    "status": "matched" if passed else ("incomplete" if numeric_observed is None else "exceeded")
                },
            )
        )
    provider_error = _provider_error(out)
    error_span_ids = [
        span_id
        for span in _spans(out)
        if str(span.get("status", "")).lower() in {"error", "failed", "failure"}
        for span_id in [_span_id(span)]
        if span_id
    ]
    results.append(
        _result(
            "provider_error",
            not provider_error,
            observed=1 if provider_error else 0,
            threshold=0,
            evidence={
                "category": "provider_error" if provider_error else "none",
                "trajectory_evaluation": "skipped" if provider_error else "evaluated",
            },
            example_span_ids=error_span_ids,
        )
    )
    results.extend(_model_check(expected_map, "nuance_checks"))
    results.extend(_model_check(expected_map, "model_checks"))
    return results


def _safe_check_identifier(value: Any) -> str | None:
    text = str(value)
    if not _SAFE_IDENTIFIER.fullmatch(text) or contains_sensitive_text(text):
        return None
    return text


def _clean_check_identifiers(value: Any, key: str | None = None, withhold: bool = False) -> tuple[Any, bool]:
    """Remove unsafe identifiers while retaining deterministic counts/statuses."""

    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        changed = False
        for item_key, item in value.items():
            text_key = str(item_key)
            if text_key in _IDENTIFIER_EVIDENCE_KEYS:
                if item is None and not withhold:
                    cleaned[text_key] = None
                    continue
                if withhold:
                    changed = True
                    continue
                if isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray)):
                    identifiers = [_safe_check_identifier(entry) for entry in item]
                    safe_items = [entry for entry in identifiers if entry is not None]
                    if len(safe_items) != len(identifiers):
                        changed = True
                    if safe_items:
                        cleaned[text_key] = safe_items
                    elif item:
                        changed = True
                    else:
                        cleaned[text_key] = []
                else:
                    identifier = _safe_check_identifier(item)
                    if identifier is None:
                        changed = True
                    else:
                        cleaned[text_key] = identifier
                continue
            cleaned_item, item_changed = _clean_check_identifiers(item, text_key, withhold)
            cleaned[text_key] = cleaned_item
            changed = changed or item_changed
        return cleaned, changed
    if isinstance(value, (list, tuple)):
        cleaned_items = []
        changed = False
        for item in value:
            cleaned_item, item_changed = _clean_check_identifiers(item, key, withhold)
            cleaned_items.append(cleaned_item)
            changed = changed or item_changed
        return cleaned_items, changed
    return value, False


def run_deterministic_checks(
    case: Any,
    output: Any,
    *,
    expected: Any = None,
    permitted_refs: Any = None,
    identifiers_withheld: bool = False,
) -> list[dict[str, Any]]:
    """Run exact checks, then remove adapter identifiers from public evidence.

    Comparisons use the transient output.  Unapproved HTTP callers set
    ``identifiers_withheld`` so even shape-valid adapter identifiers are not
    persisted; governed callers retain only opaque, non-sensitive identifiers.
    """

    results = _run_deterministic_checks(
        case, output, expected=expected, permitted_refs=permitted_refs
    )
    cleaned_results: list[dict[str, Any]] = []
    for result in results:
        cleaned, changed = _clean_check_identifiers(
            result, withhold=identifiers_withheld
        )
        withheld = identifiers_withheld or changed
        if withheld:
            cleaned["identifiers_withheld"] = True
            evidence = cleaned.get("evidence")
            if isinstance(evidence, dict):
                evidence["identifiers_withheld"] = True
        cleaned.setdefault("example_span_ids", [])
        cleaned_results.append(cleaned)
    return cleaned_results


# Short aliases are useful to callers that treat this module as a pure
# evaluation library; they all retain exactly the same semantics.
evaluate_checks = run_deterministic_checks
check_output = run_deterministic_checks


def checks_passed(results: Sequence[Mapping[str, Any]]) -> bool:
    return all(bool(result.get("passed")) for result in results)


def critical_failures(results: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        result
        for result in results
        if not result.get("passed") and (result.get("critical") or result.get("rule") in CRITICAL_RULES)
    ]


def incomplete_evidence(results: Sequence[Mapping[str, Any]]) -> bool:
    for result in results:
        if result.get("passed"):
            continue
        evidence = result.get("evidence")
        if result.get("rule") in {"incomplete_output", "provider_error"}:
            return True
        if isinstance(evidence, Mapping) and evidence.get("status") in {
            "incomplete",
            "needs_review",
        }:
            return True
    return False
