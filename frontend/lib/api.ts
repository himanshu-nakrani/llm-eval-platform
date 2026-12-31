import "server-only";

import { randomUUID } from "node:crypto";

import { ApiError } from "@/lib/errors";
import {
  workbenchIdentitySchema,
  type WorkbenchIdentity,
} from "@/lib/identity";
import { getSession } from "@/lib/session";
import { containsNonFiniteNumber } from "@/lib/json";
import { projectRetentionTombstone } from "@/lib/retention";
import type {
  Calibration,
  CaseInput,
  Dataset,
  DatasetDetail,
  DatasetListResponse,
  DatasetRevision,
  DatasetRevisionResponse,
  EvaluationAccepted,
  EvaluationDecision,
  EvaluationDetail,
  EvaluationListResponse,
  EvaluationRequest,
  FixtureRequest,
  FixtureResponse,
  RetentionPurgeRequest,
  RetentionPurgeResponse,
  RetentionTombstoneListResponse,
  Review,
  ReviewListResponse,
  ReviewRequest,
  TraceBatchRequest,
  TraceBatchResponse,
  TraceDetailResponse,
  TraceListResponse,
} from "@/lib/types";

interface ApiRequestInit extends RequestInit {
  idempotencyKey?: string;
}

function requiredEnv(name: "API_URL"): string {
  const value = process.env[name];
  if (!value) {
    throw new ApiError(
      0,
      "server_configuration_error",
      `${name} is not configured on the workbench server.`,
      null,
    );
  }
  return value;
}

function apiUrl(path: string): string {
  const base = requiredEnv("API_URL").replace(/\/+$/, "");
  const root = base.endsWith("/v1") ? base : `${base}/v1`;
  return `${root}${path.startsWith("/") ? path : `/${path}`}`;
}

function errorBody(body: unknown): {
  code: string;
  message: string;
  correlationId: string | null;
} {
  if (!body || typeof body !== "object") {
    return { code: "api_error", message: "The API request failed.", correlationId: null };
  }

  const envelope = body as Record<string, unknown>;
  const error = envelope.error;
  if (!error || typeof error !== "object") {
    return { code: "api_error", message: "The API request failed.", correlationId: null };
  }

  const detail = error as Record<string, unknown>;
  return {
    code: typeof detail.code === "string" ? detail.code : "api_error",
    message: typeof detail.message === "string" ? detail.message : "The API request failed.",
    correlationId:
      typeof detail.correlation_id === "string" ? detail.correlation_id : null,
  };
}

async function fetchWithApiKey<T>(
  path: string,
  apiKey: string,
  init: ApiRequestInit = {},
): Promise<T> {
  const { idempotencyKey, headers: suppliedHeaders, ...requestInit } = init;
  const method = (requestInit.method ?? "GET").toUpperCase();
  const headers = new Headers(suppliedHeaders);
  headers.set("Accept", "application/json");
  headers.set("X-API-Key", apiKey);
  if (requestInit.body != null && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (method === "POST") {
    headers.set("Idempotency-Key", idempotencyKey ?? randomUUID());
  }

  let response: Response;
  try {
    response = await fetch(apiUrl(path), {
      ...requestInit,
      method,
      headers,
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    throw new ApiError(
      0,
      "api_unavailable",
      "The evaluation API is unreachable. Verify the record before retrying a mutation.",
      null,
    );
  }

  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }

  if (!response.ok) {
    const detail = errorBody(body);
    throw new ApiError(
      response.status,
      detail.code,
      detail.message,
      response.headers.get("x-correlation-id") ?? detail.correlationId,
    );
  }

  if (body == null) {
    throw new ApiError(
      0,
      "invalid_api_response",
      "The API returned an unreadable response.",
      response.headers.get("x-correlation-id"),
    );
  }

  return body as T;
}

export async function apiFetch<T>(
  path: string,
  init: ApiRequestInit = {},
): Promise<T> {
  const session = await getSession();
  if (!session) {
    throw new ApiError(
      401,
      "unauthorized",
      "Your workbench session is missing, invalid, or expired. Sign in again.",
      null,
    );
  }
  return fetchWithApiKey<T>(path, session.apiKey, init);
}

export async function verifyApiKey(apiKey: string): Promise<WorkbenchIdentity> {
  const body = await fetchWithApiKey<unknown>("/whoami", apiKey);
  return workbenchIdentitySchema.parse(body);
}

async function post<T>(path: string, body: unknown, idempotencyKey?: string): Promise<T> {
  if (containsNonFiniteNumber(body)) {
    throw new ApiError(
      0,
      "invalid_request",
      "The request must contain only finite JSON numbers.",
      null,
    );
  }
  return apiFetch<T>(path, {
    method: "POST",
    body: JSON.stringify(body),
    idempotencyKey,
  });
}

export function ingestTraceBatch(
  request: TraceBatchRequest,
  idempotencyKey?: string,
): Promise<TraceBatchResponse> {
  return post("/trace-batches", request, idempotencyKey);
}

export function getTraces(): Promise<TraceListResponse> {
  return apiFetch("/traces");
}

export function getTrace(traceId: string): Promise<TraceDetailResponse> {
  return apiFetch(`/traces/${encodeURIComponent(traceId)}`);
}

export function getDatasets(): Promise<DatasetListResponse> {
  return apiFetch("/datasets");
}

type DatasetDetailWire =
  | DatasetDetail
  | {
      dataset: Dataset;
      revisions: DatasetRevision[];
      cases?: DatasetDetail["cases"];
    };

export async function getDataset(datasetId: string, revision?: number): Promise<DatasetDetail> {
  const query = revision === undefined ? "" : `?revision=${encodeURIComponent(String(revision))}`;
  const response = await apiFetch<DatasetDetailWire>(
    `/datasets/${encodeURIComponent(datasetId)}${query}`,
  );
  if ("dataset" in response) {
    return {
      ...response.dataset,
      revisions: response.revisions,
      cases: response.cases,
    };
  }
  return response;
}

export function createDataset(
  request: Pick<Dataset, "id" | "name">,
  idempotencyKey?: string,
): Promise<Dataset> {
  return post("/datasets", request, idempotencyKey);
}

export function createDatasetRevision(
  datasetId: string,
  cases: CaseInput[],
  idempotencyKey?: string,
): Promise<DatasetRevisionResponse> {
  return post(
    `/datasets/${encodeURIComponent(datasetId)}/revisions`,
    { cases },
    idempotencyKey,
  );
}

export function createFixture(
  request: FixtureRequest,
  idempotencyKey?: string,
): Promise<FixtureResponse> {
  return post("/fixtures", request, idempotencyKey);
}

export function getLatestCalibration(
  graderRevision: string,
  rubricRevision: number,
  baselinePromptRevision: string,
  candidatePromptRevision: string,
): Promise<Calibration> {
  const query = new URLSearchParams({
    grader_revision: graderRevision,
    rubric_revision: String(rubricRevision),
    baseline_prompt_revision: baselinePromptRevision,
    candidate_prompt_revision: candidatePromptRevision,
  });
  return apiFetch(`/calibrations?${query.toString()}`);
}

export function getCalibration(calibrationId: string): Promise<Calibration> {
  return apiFetch(`/calibrations/${encodeURIComponent(calibrationId)}`);
}

export function getEvaluations(): Promise<EvaluationListResponse> {
  return apiFetch("/evaluations");
}

export function getEvaluation(runId: string): Promise<EvaluationDetail> {
  return apiFetch(`/evaluations/${encodeURIComponent(runId)}`);
}

export function getEvaluationDecision(
  runId: string,
): Promise<EvaluationDecision> {
  return apiFetch(`/evaluations/${encodeURIComponent(runId)}/decision`);
}

export function createEvaluation(
  request: EvaluationRequest,
  idempotencyKey?: string,
): Promise<EvaluationAccepted> {
  return post("/evaluations", request, idempotencyKey);
}

export async function getRetentionTombstones(): Promise<RetentionTombstoneListResponse> {
  const response = await apiFetch<RetentionTombstoneListResponse>("/retention/tombstones");
  return {
    tombstones: response.tombstones.map(projectRetentionTombstone),
  };
}

export function purgeRetention(
  request: RetentionPurgeRequest,
  idempotencyKey?: string,
): Promise<RetentionPurgeResponse> {
  return post("/retention/purge", request, idempotencyKey);
}

export function getReviews(): Promise<ReviewListResponse> {
  return apiFetch("/reviews");
}

export function createReview(
  caseId: string,
  request: ReviewRequest,
  idempotencyKey?: string,
): Promise<Review> {
  return post(`/cases/${encodeURIComponent(caseId)}/reviews`, request, idempotencyKey);
}
