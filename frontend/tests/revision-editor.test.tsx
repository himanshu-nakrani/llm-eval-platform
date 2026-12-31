import {
  isValidElement,
  type ReactElement,
  type ReactNode,
} from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  createDatasetAction: vi.fn(),
  createFixtureAction: vi.fn(),
  createRevisionAction: vi.fn(),
  loadDatasetRevisionAction: vi.fn(),
}));

const hooks = vi.hoisted(() => ({
  values: [] as unknown[],
  cursor: 0,
}));

vi.mock("react", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    useActionState: () => [{ status: "idle" }, vi.fn(), false],
    useState: (initial: unknown) => {
      const index = hooks.cursor++;
      if (!(index in hooks.values)) {
        hooks.values[index] = typeof initial === "function" ? initial() : initial;
      }
      const setValue = (next: unknown) => {
        hooks.values[index] = typeof next === "function"
          ? next(hooks.values[index])
          : next;
      };
      return [hooks.values[index], setValue];
    },
  };
});

vi.mock("@/lib/actions", () => mocks);
vi.mock("@/components/form-shared", () => ({
  initialActionState: { status: "idle" },
  useRefreshOnSuccess: vi.fn(),
}));
vi.mock("@/components/ui", () => ({ ActionFeedback: () => null }));

import { RevisionEditor } from "@/components/dataset-forms";
import type { CaseRecord, DatasetRevision } from "@/lib/types";

type TestElement = ReactElement<Record<string, any>>;

function caseRecord(id: string, revision: number): CaseRecord {
  return {
    id,
    revision,
    category: "revision-test",
    input: { revision },
    expected: {},
    permitted_refs: [],
    redaction_state: "redacted",
    payload_approved: true,
    mandatory: false,
  };
}

const revisions: DatasetRevision[] = [
  { revision: 1, manifest_hash: "sha256:one" },
  { revision: 2, manifest_hash: "sha256:two" },
];

function renderEditor() {
  hooks.cursor = 0;
  return RevisionEditor({
    datasetId: "dataset",
    currentRevision: 2,
    revisions,
    cases: [caseRecord("current-case", 2)],
  }) as TestElement;
}

function findElement(
  node: ReactNode,
  predicate: (element: TestElement) => boolean,
): TestElement | null {
  if (Array.isArray(node)) {
    for (const child of node) {
      const match = findElement(child, predicate);
      if (match) return match;
    }
    return null;
  }
  if (!isValidElement<Record<string, any>>(node)) return null;
  if (predicate(node)) return node;
  return findElement(node.props.children, predicate);
}

function elementProps(element: TestElement | null): Record<string, any> {
  if (!element) throw new Error("Expected element was not rendered");
  return element.props;
}

function currentDrafts(): Array<{ id: string; inputText: string }> {
  const drafts = hooks.values.find((value) =>
    Array.isArray(value) && value.every((item) =>
      item && typeof item === "object" && "inputText" in item && "id" in item
    ),
  );
  if (!Array.isArray(drafts)) throw new Error("Expected draft state was not found");
  return drafts as Array<{ id: string; inputText: string }>;
}

async function chooseRevisionAndLoad(revision: number) {
  let tree = renderEditor();
  const select = findElement(tree, (element) => element.props.id === "base-revision");
  elementProps(select).onChange({ target: { value: String(revision) } });
  tree = renderEditor();
  const load = findElement(
    tree,
    (element) => element.type === "button" && element.props.children === "Load as editable copy",
  );
  await elementProps(load).onClick();
}

describe("RevisionEditor server-backed historical copies", () => {
  beforeEach(() => {
    hooks.values = [];
    hooks.cursor = 0;
    vi.clearAllMocks();
  });

  it("starts with r2 drafts and loads disjoint r1 cases from the server", async () => {
    expect(currentDraftsAfterRender().map((draft) => draft.id)).toEqual(["current-case"]);
    mocks.loadDatasetRevisionAction.mockResolvedValue({
      status: "success",
      message: "Loaded 1 case from revision 1.",
      cases: [caseRecord("historical-case", 1)],
    });

    await chooseRevisionAndLoad(1);

    expect(mocks.loadDatasetRevisionAction).toHaveBeenCalledWith("dataset", 1);
    expect(currentDrafts().map((draft) => draft.id)).toEqual(["historical-case"]);
  });

  it("preserves current edited drafts when the historical fetch fails", async () => {
    const tree = renderEditor();
    const idInput = findElement(tree, (element) => element.props.id === "case-0-id");
    elementProps(idInput).onChange({ target: { value: "draft-to-keep" } });
    mocks.loadDatasetRevisionAction.mockResolvedValue({
      status: "error",
      message: "Historical revision is unavailable.",
    });

    await chooseRevisionAndLoad(1);

    expect(mocks.loadDatasetRevisionAction).toHaveBeenCalledWith("dataset", 1);
    expect(currentDrafts().map((draft) => draft.id)).toEqual(["draft-to-keep"]);
  });
});

function currentDraftsAfterRender() {
  renderEditor();
  return currentDrafts();
}
