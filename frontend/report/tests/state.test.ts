import test from "node:test";
import assert from "node:assert/strict";
import {
  normalize,
  pageState,
  filterChange,
  clearConditions,
  validateLayout,
  graderKey,
  sessionUrl,
  tokens,
  canSelect,
} from "../src/state.ts";
import { findingsOf } from "../src/diagnosis.ts";
test("obsolete page aliases are discarded while current scoped state recovers", () => {
  const p = normalize(
    "#batch=b&trial=t&tab=evidence&record_offset=20&offset=40&grader_status=failed&k=0&task_limit=201",
  );
  assert.equal(p.get("view"), "tasks");
  assert.equal(p.get("evidence_offset"), null);
  assert.equal(p.get("trial_offset"), null);
  assert.equal(p.has("offset"), false);
  assert.equal(p.has("record_offset"), false);
  assert.equal(p.get("grader_status"), null);
  assert.deepEqual(pageState(p, "task"), { offset: 0, limit: 20 });
});
test("one column registry pins required columns and keeps exact Grader identities distinct", () => {
  const a = { grader_id: "response:quality/x", metric: "score" },
    b = { grader_id: "response:quality/x", metric: "result" };
  const layout = validateLayout({
    order: ["detail", "output", "task"],
    visibility: { task: false, detail: false, input: false },
    sizing: { input: 3, output: 400 },
    graders: [a, b, a],
  });
  assert.equal(layout.order[0], "task");
  assert.equal(layout.order.at(-1), "detail");
  assert.equal(layout.visibility.task, true);
  assert.equal(layout.visibility.input, false);
  assert.equal(layout.sizing.input, undefined);
  assert.equal(layout.sizing.output, 400);
  assert.equal(layout.graders.length, 2);
  assert.notEqual(
    graderKey(a.grader_id, a.metric),
    graderKey(b.grader_id, b.metric),
  );
  assert.equal(
    validateLayout({ order: 3, graders: { broken: true } }).order[0],
    "task",
  );
});
test("removing a Grader clears dependent conditions while ordinary sort and page size survive clear", () => {
  const p = new URLSearchParams({
    sort: "duration",
    direction: "desc",
    task_limit: "100",
    evaluation: "failed",
  });
  const change = filterChange(p, clearConditions());
  assert.equal(change.sort, undefined);
  assert.equal(change.task_limit, undefined);
  assert.equal(change.compare, "");
  const removed = filterChange(
    new URLSearchParams({ sort: "score", grader_id: "x" }),
    { grader_id: "" },
  );
  assert.equal(removed.sort, "default");
  assert.equal(removed.score_min, "");
});
test("Session URLs are explicitly Trial scoped and token display preserves zero and unknown", () => {
  assert.equal(
    sessionUrl("https://demo.test/{sessionId}", "a/b?c=1"),
    "https://demo.test/a%2Fb%3Fc%3D1",
  );
  assert.equal(sessionUrl("javascript:{sessionId}", "alert(1)"), null);
  assert.equal(sessionUrl("https://demo.test/{sessionId}", null), null);
  assert.equal(tokens(0, null), "0/Unknown");
  assert.equal(tokens(1200, 74), "1,200/74");
});
test("comparison only admits at most five Trials from the same Task", () => {
  const a = [{ task_id: "task", trial_id: "a" }];
  assert.equal(canSelect(a, "other", "b"), false);
  assert.equal(canSelect(a, "task", "b"), true);
  assert.equal(
    canSelect(
      Array.from({ length: 5 }, (_, i) => ({
        task_id: "task",
        trial_id: String(i),
      })),
      "task",
      "six",
    ),
    false,
  );
});
test("diagnosis preserves recorded reasons and exact evidence without inventing associations", () => {
  const facts = findingsOf({
    result: {
      grades: [
        {
          grader_id: "behavior:tools/x",
          status: "failed",
          reason: "Grade reason",
          assertions: [
            {
              name: "Check 1",
              status: "failed",
              reason: "Recorded decision mismatch",
              evidence_ids: ["source/1", "source/1", "terminal"],
            },
            { name: "Good check", status: "passed", evidence_ids: ["other"] },
          ],
        },
        {
          grader_id: "quality",
          status: "indeterminate",
          issue: "grader_error",
          reason: "Source 42 mentioned only in text",
        },
      ],
    },
  });
  assert.equal(facts.length, 2);
  assert.deepEqual(facts[0].references, ["source/1", "terminal"]);
  assert.equal(facts[0].reason, "Recorded decision mismatch");
  assert.deepEqual(facts[1].references, []);
  assert.equal(facts[1].issue, "grader_error");
  assert.deepEqual(
    findingsOf({ grades: [{ grader_id: "answer", status: "passed" }] }),
    [],
  );
});

test("Task preview selection never replaces a different Trial row observation", async () => {
  const { rowPreview } = await import("../src/state.ts");
  const first = {
    task_id: "task",
    preview: {
      trial_id: "first",
      iteration: 1,
      session_id: null,
      input: null,
      output: "First answer",
    },
  };
  const selected = {
    trial_id: "second",
    iteration: 2,
    session_id: null,
    input: null,
    output: "Second answer",
  };
  const overrides = { task: { key: "scope", value: selected } };
  assert.equal(rowPreview(first, true, overrides, "scope"), selected);
  assert.equal(rowPreview(first, false, overrides, "scope"), first.preview);
  assert.equal(
    rowPreview(first, true, overrides, "different-filter"),
    first.preview,
  );
});

test("workspace switching retains report investigation and both Batch selections", async () => {
  const { workspaceHref } = await import("../src/state.ts");
  const report = new URLSearchParams(
    "batch=original&view=trials&trial=t1&evaluation=failed&trial_offset=20&candidate=next",
  );
  const comparison = normalize(workspaceHref(report, "comparison"));
  assert.equal(comparison.get("workspace"), "comparison");
  assert.equal(comparison.get("baseline"), "original");
  assert.equal(comparison.get("candidate"), "next");
  assert.equal(comparison.get("trial"), "t1");
  comparison.set("baseline", "chosen");
  comparison.set("picker", "baseline");
  const restored = normalize(workspaceHref(comparison, "reports"));
  assert.equal(restored.get("workspace"), null);
  assert.equal(restored.get("batch"), "original");
  assert.equal(restored.get("view"), "trials");
  assert.equal(restored.get("trial_offset"), "20");
  assert.equal(restored.get("evaluation"), "failed");
  assert.equal(restored.get("baseline"), "chosen");
  assert.equal(restored.get("candidate"), "next");
  assert.equal(restored.has("picker"), false);
});

test("model workspace navigation preserves batch and model selections", async () => {
  const { workspaceHref } = await import("../src/state.ts");
  const batch = new URLSearchParams(
    "batch=existing&trial=t1&model_report=saved%2Freport.json",
  );
  const model = normalize(workspaceHref(batch, "model-evals"));
  assert.equal(model.get("workspace"), "model-evals");
  assert.equal(model.get("model_report"), "saved/report.json");
  assert.equal(normalize(workspaceHref(model, "reports")).get("trial"), "t1");
});
