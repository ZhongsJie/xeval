import test from "node:test";
import assert from "node:assert/strict";
import {
  definitionStatus,
  difference,
  pairTasks,
  taskCounts,
} from "../src/comparison.ts";
import type { TaskRow } from "../src/types.ts";
const row = (id: string, started = 2, passed = 2) =>
  ({ task_id: id, started, passed }) as TaskRow;
const manifest = {
  fingerprint_version: "v1",
  task_fingerprints: { task: "hash" },
};
test("definition matching requires schema and content identity, not just Task ID", () => {
  const task = row("task");
  assert.equal(
    definitionStatus(manifest, manifest, "task", task, task),
    "Same definition",
  );
  assert.equal(
    definitionStatus(
      manifest,
      { ...manifest, task_fingerprints: { task: "changed" } },
      "task",
      task,
      task,
    ),
    "Changed definition",
  );
  assert.equal(
    definitionStatus(manifest, {}, "task", task, task),
    "Unknown definition",
  );
  assert.equal(
    definitionStatus(
      manifest,
      { ...manifest, fingerprint_version: "v2" },
      "task",
      task,
      task,
    ),
    "Fingerprint version differs",
  );
  assert.equal(
    definitionStatus(
      manifest,
      manifest,
      "task",
      { ...task, identity_warning: "mixed" },
      task,
    ),
    "Mixed saved identity",
  );
  assert.equal(
    definitionStatus(manifest, manifest, "task", task),
    "Task absent",
  );
});
test("union includes one-sided and unstarted Tasks; Task passing requires all started Trials", () => {
  const a = [row("shared"), row("left", 0, 0), row("partial", 3, 2)];
  const b = [row("shared"), row("right")];
  const pairs = pairTasks(a, b);
  assert.deepEqual(
    pairs.map((t) => t.id),
    ["shared", "left", "partial", "right"],
  );
  assert.equal(pairs[1].right, undefined);
  assert.equal(pairs[3].left, undefined);
  assert.deepEqual(taskCounts(a), { total: 3, started: 2, passed: 1 });
});
test("differences preserve zero, unknown and candidate-minus-baseline direction", () => {
  assert.equal(difference(100, 125), 25);
  assert.equal(difference(10, 0), -10);
  assert.equal(difference(0, 0), 0);
  assert.equal(difference(null, 5), null);
  assert.equal(difference(4, undefined), null);
  assert.equal(difference(NaN, 4), null);
});
