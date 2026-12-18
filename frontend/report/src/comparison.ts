import type { BatchSummary, TaskRow } from "./types";

export type Manifest = NonNullable<BatchSummary["experiment"]>;
export function definitionStatus(
  a: Manifest,
  b: Manifest,
  id: string,
  left?: TaskRow,
  right?: TaskRow,
) {
  if (!left || !right) return "Task absent";
  if (left.identity_warning || right.identity_warning)
    return "Mixed saved identity";
  const x = a.task_fingerprints?.[id],
    y = b.task_fingerprints?.[id];
  if (!a.fingerprint_version || !b.fingerprint_version || !x || !y)
    return "Unknown definition";
  if (a.fingerprint_version !== b.fingerprint_version)
    return "Fingerprint version differs";
  return x === y ? "Same definition" : "Changed definition";
}
export function pairTasks(left: TaskRow[], right: TaskRow[]) {
  const a = new Map(left.map((t) => [t.task_id, t]));
  const b = new Map(right.map((t) => [t.task_id, t]));
  return [...new Set([...a.keys(), ...b.keys()])].map((id) => ({
    id,
    left: a.get(id),
    right: b.get(id),
  }));
}
export function taskCounts(tasks: TaskRow[]) {
  return {
    total: tasks.length,
    started: tasks.filter((t) => t.started > 0).length,
    passed: tasks.filter((t) => t.started > 0 && t.passed === t.started).length,
  };
}
export function difference(
  a: number | null | undefined,
  b: number | null | undefined,
) {
  return typeof a === "number" &&
    Number.isFinite(a) &&
    typeof b === "number" &&
    Number.isFinite(b)
    ? b - a
    : null;
}
