"""Pydantic models for the public evaluation API contract.

Decision models deliberately ignore unknown fields. Raw inputs, outputs, evidence, and
payloads therefore cannot accidentally become part of a CI report.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator

from .security import (
    sanitize_http_url,
    validate_case_id,
    validate_category,
    validate_rule,
    validate_run_id,
)


class ContractModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )


class DatasetPin(ContractModel):
    id: str = Field(min_length=1)
    revision: int = Field(ge=0)


FixtureRef = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class FixtureAdapter(ContractModel):
    type: Literal["fixture"]
    ref: FixtureRef


class HTTPAdapter(ContractModel):
    type: Literal["http"]
    url: str = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def reject_credentials_and_non_http(cls, value: str) -> str:
        return sanitize_http_url(value)


class PayloadApproval(ContractModel):
    approved: Literal[True]
    redaction_state: Literal["redacted"]


class ArmPin(ContractModel):
    app_revision: str = Field(min_length=1)
    prompt_revision: str = Field(min_length=1)
    model: str = Field(min_length=1)
    provider_revision: str = Field(min_length=1)
    tool_fixtures: dict[str, FixtureRef] | None = None
    adapter: Annotated[FixtureAdapter | HTTPAdapter, Field(discriminator="type")]
    payload_approval: PayloadApproval | None = None


class GatePin(ContractModel):
    policy_revision: int = Field(ge=0)
    tolerance_points: FiniteFloat = Field(ge=0)
    mandatory_categories: list[str]

    @field_validator("mandatory_categories")
    @classmethod
    def safe_mandatory_categories(cls, value: list[str]) -> list[str]:
        return [validate_category(category) for category in value]


class EvaluationRequest(ContractModel):
    dataset: DatasetPin
    baseline: ArmPin
    candidate: ArmPin
    rubric_revision: int = Field(ge=0)
    grader_revision: str = Field(min_length=1)
    gate: GatePin

    def canonical_body(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


class ResponseModel(BaseModel):
    model_config = ConfigDict(
        extra="ignore", allow_inf_nan=False, hide_input_in_errors=True
    )


class SubmitResponse(ResponseModel):
    """Only the safe submission metadata is retained."""

    run_id: str = Field(min_length=1)
    state: Literal["queued", "running", "complete", "failed"]
    expected_cases: int = Field(ge=0)

    @field_validator("run_id")
    @classmethod
    def safe_run_id(cls, value: str) -> str:
        return validate_run_id(value)


class FailedRule(ResponseModel):
    rule: str
    threshold: Any = None
    observed: Any = None
    denominator: int | None = Field(default=None, ge=0)
    slice: str | None = None
    example_case_ids: list[str] = Field(default_factory=list)

    @field_validator("rule")
    @classmethod
    def safe_rule(cls, value: str) -> str:
        return validate_rule(value)

    @field_validator("slice")
    @classmethod
    def safe_slice(cls, value: str | None) -> str | None:
        return None if value is None else validate_category(value)

    @field_validator("example_case_ids")
    @classmethod
    def safe_example_case_ids(cls, value: list[str]) -> list[str]:
        return [validate_case_id(case_id) for case_id in value]


class ArmValues(ResponseModel):
    baseline: FiniteFloat | None = None
    candidate: FiniteFloat | None = None


class DecisionResponse(ResponseModel):
    """Allowlisted decision metadata; all other response fields are discarded."""

    run_id: str = Field(min_length=1)
    decision: Literal["pending", "allowed", "blocked", "needs_review"]
    state: str | None = None
    completed: int = Field(ge=0)
    expected: int = Field(ge=0)
    failed_rules: list[FailedRule] = Field(default_factory=list)
    example_case_ids: list[str] = Field(default_factory=list)
    delta_interval_95: tuple[FiniteFloat, FiniteFloat] | None = None
    cost_per_success: ArmValues | None = None
    p95_latency_ms: ArmValues | None = None

    @field_validator("run_id")
    @classmethod
    def safe_run_id(cls, value: str) -> str:
        return validate_run_id(value)

    @field_validator("example_case_ids")
    @classmethod
    def safe_example_case_ids(cls, value: list[str]) -> list[str]:
        return [validate_case_id(case_id) for case_id in value]
