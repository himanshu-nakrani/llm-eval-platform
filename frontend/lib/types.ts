import { CALIBRATION_EVIDENCE_REQUIRED } from "@/lib/calibration-constants";

export type { WorkbenchIdentity } from "@/lib/identity";

export type JsonObject = Record<string, unknown>;
export type RunState = "queued" | "running" | "complete" | "failed";
export type DecisionValue = "pending" | "allowed" | "blocked" | "needs_review";
export type TraceState = "open" | "complete" | "partial";

export interface SpanAttributes extends JsonObject {
  route?: string;
  step?: string;
  model?: string;
  provider_revision?: string;
  tokens_in?: number;
  tokens_out?: number;
  cost?: number;
  app_revision?: string;
  pseudonymous_actor_id?: string;
}

export interface Span {
  trace_id: string;
  span_id: string;
  parent_id: string | null;
  kind: string;
  name: string;
  started_at: string;
  elapsed_ms: number;
  status: string;
  attributes: SpanAttributes;
  payload?: unknown;
  payload_approved?: boolean;
  redaction_state?: string;
}

export interface TraceBatchRequest {
  spans: Span[];
}

export interface TraceBatchResponse {
  accepted: number;
  duplicates: number;
  dropped_attributes: number;
  discarded_payloads: number;
  trace_ids: string[];
}

export interface TraceSummary {
  trace_id: string;
  state: TraceState;
  root_span_id?: string | null;
  first_seen_at: string;
  completed_at?: string | null;
  app_revision?: string | null;
  pseudonymous_actor_id?: string | null;
  span_count?: number;
  redaction_state?: string;
  payload_approved?: boolean;
}

export interface TraceListResponse {
  traces: TraceSummary[];
}

export interface TraceDetailResponse {
  trace: TraceSummary;
  spans: Span[];
}

export interface Dataset {
  id: string;
  name: string;
  current_revision: number;
  created_at?: string;
}

export interface DatasetListResponse {
  datasets: Dataset[];
}

export interface ExpectedToolCall {
  name: string;
  arguments?: JsonObject;
}

export interface CaseExpected extends JsonObject {
  required_refs?: string[];
  forbidden_refs?: string[];
  allowed_tools?: string[];
  expected_tool_calls?: Array<ExpectedToolCall | string>;
  required_abstention?: boolean;
  max_latency_ms?: number;
  max_cost?: number;
  output_schema?: JsonObject;
}

export interface CaseInput {
  id: string;
  category: string;
  input: JsonObject;
  expected: CaseExpected;
  permitted_refs: string[];
  fixture_ref?: string;
  source_trace_id?: string;
  redaction_state: "redacted";
  payload_approved: true;
  mandatory: boolean;
}

export interface CaseRecord extends CaseInput {
  dataset_id?: string;
  revision?: number;
  created_at?: string;
}

export interface DatasetRevision {
  revision: number;
  manifest_hash: string;
  created_by?: string;
  created_at?: string;
  case_count?: number;
  cases?: CaseRecord[];
}

export interface DatasetDetail extends Dataset {
  selected_revision?: number;
  revisions: DatasetRevision[];
  cases?: CaseRecord[];
}

export interface DatasetRevisionResponse extends DatasetRevision {
  dataset_id?: string;
}

export interface FixtureRequest {
  content: JsonObject;
  payload_approved: true;
  redaction_state: "redacted";
}

export interface FixtureResponse {
  ref: string;
  redaction_state: string;
  expires_at: string;
}

export type ArmAdapter =
  | { type: "fixture"; ref: string }
  | { type: "http"; url: string };

export interface PayloadApproval {
  approved: true;
  redaction_state: "redacted";
}

export interface ArmPin {
  app_revision: string;
  prompt_revision: string;
  model: string;
  provider_revision: string;
  tool_fixtures?: Record<string, `sha256:${string}`>;
  adapter: ArmAdapter;
  payload_approval?: PayloadApproval;
}

export interface ToolCall {
  span_id: string;
  name: string;
  arguments: JsonObject;
}

export interface ArmOutput {
  output?: unknown;
  citations?: string[];
  abstained?: boolean;
  tool_calls?: ToolCall[];
  spans?: Span[];
  latency_ms: number;
  cost: number;
  tokens_in?: number;
  tokens_out?: number;
  provider_error?: string;
}

export interface DatasetPin {
  id: string;
  revision: number;
}

export interface Gate {
  policy_revision: number;
  tolerance_points: number;
  mandatory_categories: string[];
}

export interface EvaluationRequest {
  dataset: DatasetPin;
  baseline: ArmPin;
  candidate: ArmPin;
  rubric_revision: number;
  grader_revision: string;
  gate: Gate;
}

export interface EvaluationAccepted {
  run_id: string;
  state: "queued";
  expected_cases: number;
}

export interface EvaluationSummary {
  run_id: string;
  state: RunState;
  non_replayable?: boolean;
  dataset?: DatasetPin;
  dataset_id?: string;
  dataset_revision?: number;
  created_at?: string;
  decision?: DecisionValue;
  expected_cases?: number;
  completed_cases?: number;
}

export interface EvaluationListResponse {
  evaluations: EvaluationSummary[];
}

export interface Score {
  case_id?: string;
  arm: "baseline" | "candidate";
  attempt?: number;
  grader_revision?: string;
  check_kind: "deterministic" | "model" | "human" | string;
  value: boolean | number | string | null;
  evidence?: JsonObject;
}

export interface Review {
  id: string;
  run_id: string;
  case_id: string;
  reviewer_id: string;
  reason: string;
  adjudicated_value: "pass" | "fail";
  created_at: string;
}

export interface CaseArmResult {
  pass?: boolean;
  passed?: boolean;
  value?: boolean | number | string | null;
  output?: unknown;
  latency_ms?: number;
  cost?: number;
  provider_error?: string;
  scores?: Score[];
}

export type PairedOutcome = "win" | "loss" | "tie" | "pending" | "needs_review";

export interface EvaluationCaseResult {
  case_id: string;
  category?: string;
  case_revision?: number;
  revision?: number;
  outcome?: PairedOutcome;
  baseline_pass?: boolean;
  candidate_pass?: boolean;
  baseline?: CaseArmResult;
  candidate?: CaseArmResult;
  scores?: Score[];
  reviews?: Review[];
}

export interface ArmValues<T> {
  baseline: T;
  candidate: T;
}

export interface EvaluationDetail {
  run_id: string;
  state: RunState;
  non_replayable?: boolean;
  dataset: DatasetPin;
  baseline: ArmPin;
  candidate: ArmPin;
  rubric_revision: number;
  grader_revision: string;
  gate: Gate;
  created_at?: string;
  cases?: EvaluationCaseResult[];
  results?: EvaluationCaseResult[];
  reviews?: Review[];
  pass_rate?: ArmValues<number>;
  pre_adjudication_pass_rate?: ArmValues<number>;
  post_adjudication_pass_rate?: ArmValues<number>;
  cost_per_success?: ArmValues<number>;
  p95_latency_ms?: ArmValues<number>;
}

export type SafeDecisionScalar =
  | boolean
  | number
  | null
  | "pass"
  | "fail"
  | "needs_review"
  | "available";

export interface FailedRule {
  rule: string;
  threshold: SafeDecisionScalar;
  observed: SafeDecisionScalar;
  denominator: number;
  slice: string;
  example_case_ids?: string[];
}

export interface EvaluationDecision {
  run_id: string;
  decision: DecisionValue;
  state?: RunState;
  non_replayable?: boolean;
  completed: number;
  expected: number;
  failed_rules: FailedRule[];
  example_case_ids: string[];
  pass_rate?: ArmValues<number>;
  pre_adjudication_pass_rate?: ArmValues<number>;
  post_adjudication_pass_rate?: ArmValues<number>;
  delta_interval_95?: [number, number] | null;
  cost_per_success?: ArmValues<number>;
  p95_latency_ms?: ArmValues<number>;
}

export interface ReviewListResponse {
  reviews: Review[];
}

export interface ReviewRequest {
  run_id: string;
  adjudicated_value: "pass" | "fail";
  reason: string;
}

export type RetentionResourceType = "fixture" | "trace" | "redacted";
export type RetentionReasonCode =
  | "reviewer_request"
  | "privacy_incident"
  | "legal_erasure"
  | "expired"
  | "redacted";
export type RetentionPurgeReasonCode = Exclude<
  RetentionReasonCode,
  "expired" | "redacted"
>;

export interface RetentionTombstone {
  resource_type: RetentionResourceType;
  resource_id: string;
  reason: RetentionReasonCode;
  actor: string;
  created_at: string;
  dependent_run_ids: string[];
}

export interface RetentionTombstoneListResponse {
  tombstones: RetentionTombstone[];
}

export interface RetentionPurgeRequest {
  reason: RetentionPurgeReasonCode;
  fixture_refs: string[];
  trace_ids: string[];
}

export interface RetentionPurgedResource {
  resource_type: RetentionResourceType;
  resource_id: string;
}

export interface RetentionPurgeResponse {
  purged: RetentionPurgedResource[];
  dependent_run_ids: string[];
}

export type CalibrationOutcome = "pass" | "fail";

export interface CalibrationConfusionMatrix {
  expected_pass: {
    predicted_pass: number;
    predicted_fail: number;
  };
  expected_fail: {
    predicted_pass: number;
    predicted_fail: number;
  };
}

export interface CalibrationCategoryMetrics {
  agreement: number;
  agreements: number;
  count: number;
}

export interface CalibrationMetrics {
  overall_agreement: number;
  calibration_agreement: number;
  held_out_agreement: number;
  overall_count: number;
  calibration_count: number;
  held_out_count: number;
  confusion_matrix: CalibrationConfusionMatrix;
  per_category: Record<string, CalibrationCategoryMetrics>;
  split_ids: {
    calibration: string[];
    held_out: string[];
  };
  automated_quality_approval: boolean;
}

export interface Calibration {
  id: string;
  grader_revision: string;
  rubric_revision: number;
  baseline_prompt_revision: string | null;
  candidate_prompt_revision: string | null;
  sample_size: number;
  held_out_agreement: number;
  metrics: CalibrationMetrics;
  automated_quality_approval: boolean;
  approval_reason: typeof CALIBRATION_EVIDENCE_REQUIRED;
  created_by: string;
  created_at: string | null;
}

export interface RevisionLoadState extends ActionState {
  cases?: CaseInput[];
  revision?: number;
}

export interface ActionState {
  status: "idle" | "success" | "error";
  message?: string;
  correlationId?: string;
  href?: string;
}

export type ServerAction = (
  previousState: ActionState,
  formData: FormData,
) => Promise<ActionState>;
