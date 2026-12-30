import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionPayload } from "@/lib/session";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn<() => Promise<SessionPayload | null>>(),
}));

vi.mock("server-only", () => ({}));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));
vi.mock("@/components/dataset-forms", () => ({
  FixtureForm: () => null,
  RevisionEditor: () => null,
}));

import DatasetDetailPage from "@/app/datasets/[dataset_id]/page";
import { getDataset } from "@/lib/api";

const originalApiUrl = process.env.API_URL;

function caseRecord(id: string, revision: number) {
  return {
    id,
    dataset_id: "dataset",
    revision,
    dataset_revision: revision,
    category: "revision-test",
    input: { revision },
    expected: {},
    permitted_refs: [],
    redaction_state: "redacted",
    payload_approved: true,
    mandatory: false,
  };
}

function datasetResponse(revision: number) {
  return {
    id: "dataset",
    name: "Revision dataset",
    current_revision: 2,
    selected_revision: revision,
    revisions: [1, 2].map((value) => ({
      revision: value,
      manifest_hash: `sha256:${value}`,
      case_count: 1,
    })),
    cases: [caseRecord(revision === 1 ? "historical-case" : "current-case", revision)],
  };
}

function fetchDatasetRevisions() {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input));
    const requested = url.searchParams.get("revision");
    const revision = requested === null ? 2 : Number(requested);
    const body = revision === 1 || revision === 2
      ? datasetResponse(revision)
      : { error: { code: "not_found", message: "Revision not found" } };
    return new Response(JSON.stringify(body), {
      status: revision === 1 || revision === 2 ? 200 : 404,
      headers: { "Content-Type": "application/json" },
    });
  });
}

describe("dataset revision selection", () => {
  beforeEach(() => {
    process.env.API_URL = "https://api.example.test";
    mocks.getSession.mockResolvedValue({
      apiKey: "reviewer-key",
      identity: {
        tenant_id: "tenant",
        roles: ["reader"],
        reviewer_id: "reviewer",
      },
      expiresAt: Date.now() + 60_000,
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    if (originalApiUrl === undefined) {
      delete process.env.API_URL;
    } else {
      process.env.API_URL = originalApiUrl;
    }
  });

  it("passes the selected revision to the dataset API", async () => {
    const fetchMock = fetchDatasetRevisions();
    vi.stubGlobal("fetch", fetchMock);

    const dataset = await getDataset("dataset", 1);

    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      "https://api.example.test/v1/datasets/dataset?revision=1",
    );
    expect(dataset.selected_revision).toBe(1);
    expect(dataset.cases?.map((item) => item.id)).toEqual(["historical-case"]);
  });

  it("renders only the returned cases for a disjoint historical revision", async () => {
    const fetchMock = fetchDatasetRevisions();
    vi.stubGlobal("fetch", fetchMock);

    const page = await DatasetDetailPage({
      params: Promise.resolve({ dataset_id: "dataset" }),
      searchParams: Promise.resolve({ revision: "1" }),
    });
    const html = renderToStaticMarkup(page);

    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      "https://api.example.test/v1/datasets/dataset?revision=1",
    );
    expect(html).toContain("Cases in revision 1");
    expect(html).toContain("historical-case");
    expect(html).not.toContain("current-case");
    expect(html).not.toContain("No cases reported for this revision");
  });
});
