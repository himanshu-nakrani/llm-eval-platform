from __future__ import annotations

import json

from app.privacy import contains_sensitive_text, sanitize_sensitive_data


def test_second_pass_recursively_drops_secrets_and_preserves_usage() -> None:
    original = {
        "headers": {"Authorization": "Bearer raw-header"},
        "cookies": ["session=raw-cookie"],
        "authorization": "Bearer raw-authorization",
        "credentials": {"password": "raw-credential"},
        "apiKey": "raw-api-key",
        "nested": [
            {
                "password": "raw-nested-password",
                "tokens_in": 11,
                "tokens_out": 7,
                "message": (
                    "Contact alice@example.com; Bearer raw-bearer; "
                    "api_key=raw-string-key"
                ),
            }
        ],
        "tokens_in": 100,
        "tokens_out": 50,
        "benign": "hello",
    }

    result = sanitize_sensitive_data(original)

    assert result.dropped_fields == 6
    assert result.redacted_fields == 1
    assert result.content["tokens_in"] == 100
    assert result.content["tokens_out"] == 50
    assert result.content["nested"][0]["tokens_in"] == 11
    assert result.content["nested"][0]["tokens_out"] == 7
    assert result.content["benign"] == "hello"
    assert "headers" not in result.content
    assert "cookies" not in result.content
    assert "authorization" not in result.content
    assert "credentials" not in result.content
    assert "apiKey" not in result.content
    assert "password" not in result.content["nested"][0]

    serialized = json.dumps(result.content)
    for raw in (
        "raw-header",
        "raw-cookie",
        "raw-authorization",
        "raw-credential",
        "raw-api-key",
        "raw-nested-password",
        "alice@example.com",
        "raw-bearer",
        "raw-string-key",
    ):
        assert raw not in serialized
    # Filtering is a second pass over a copy, not a mutation of caller data.
    assert original["nested"][0]["password"] == "raw-nested-password"


def test_common_string_patterns_are_redacted_without_token_usage_false_positives() -> None:
    result = sanitize_sensitive_data(
        {
            "text": (
                "Bearer abcdef123456 api_key='quoted secret' "
                "sk-live-abcdef123 user@example.com "
                "API KEY: spaced-secret key=generic-secret"
            ),
            "usage": {"tokens_in": 3, "tokens_out": 4, "total_tokens": 7},
            "token": "raw-token-field",
        }
    )

    assert result.content["usage"] == {
        "tokens_in": 3,
        "tokens_out": 4,
        "total_tokens": 7,
    }
    assert "token" not in result.content
    assert result.dropped_fields == 1
    assert result.redacted_fields == 1
    assert "abcdef123456" not in result.content["text"]
    assert "quoted secret" not in result.content["text"]
    assert "sk-live-abcdef123" not in result.content["text"]
    assert "user@example.com" not in result.content["text"]
    assert "spaced-secret" not in result.content["text"]
    assert "generic-secret" not in result.content["text"]


def test_acronym_and_camel_case_keys_follow_the_same_privacy_rules() -> None:
    result = sanitize_sensitive_data(
        {
            "HTTPHeaders": {"X-API-Key": "raw-header-key"},
            "tokensIn": 2,
            "tokensOut": 3,
            "maxTokens": 10,
        }
    )

    assert result.content == {"tokensIn": 2, "tokensOut": 3, "maxTokens": 10}
    assert result.dropped_fields == 1


def test_sensitive_text_detection_uses_patterns_instead_of_word_lists() -> None:
    for value in (
        "case_042",
        "case-1",
        "span_request",
        "policy-v3",
        "access",
        "/ask",
        "api",
        "auth",
        "customer",
        "raw",
        "pii",
        "confidential",
        "raw-customer-output",
        "session-token-value",
        "https://api.example.com/api/v1",
        "https://example.com/api",
        "/api/v1",
        "/auth/callback",
        "get_customer",
        "rotate_api_key",
        "customer_support",
        "pii_leakage",
    ):
        assert not contains_sensitive_text(value), value
    for value in (
        "case_sk-live-rawSecret123",
        "sk-live-rawSecret123",
        "api_key=raw-string-key",
        "person@example.com",
        "Bearer abcdef123456",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.signature",
        "https://user:password@example.com/api",
    ):
        assert contains_sensitive_text(value), value


def test_sanitizing_already_sanitized_content_is_stable() -> None:
    first = sanitize_sensitive_data(
        {"message": "email me at person@example.com", "api_key": "secret"}
    )
    second = sanitize_sensitive_data(first.content)

    assert second.content == first.content
    assert second.dropped_fields == 0
    assert second.redacted_fields == 0
