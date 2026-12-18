import type {
  Batch,
  ColumnDescriptor,
  GraderColumn,
  Layout,
  PreviewOverrides,
  QueryParams,
  RowIdentity,
  SelectedTrial,
} from "./types";
export const FILTER_KEYS = [
  "search",
  "task",
  "execution",
  "assessment",
  "evaluation",
  "unstable",
  "assessment_error",
  "grader_id",
  "grader_status",
  "score_min",
  "score_max",
  "sort",
  "direction",
];
export const BASE_COLUMNS: ColumnDescriptor[] = [
  { id: "task", label: "Task", size: 200, required: true },
  { id: "input", label: "Input", size: 160 },
  { id: "output", label: "Output", size: 190 },
  { id: "result", label: "Result", size: 152, sort: "failed_count" },
  { id: "trials", label: "Trials", size: 72 },
  { id: "tokens", label: "Tokens in/out", size: 130, sort: "input_tokens" },
  {
    id: "duration",
    label: "Duration",
    size: 104,
    sort: "duration",
    hidden: true,
  },
  { id: "session", label: "Session", size: 100 },
  { id: "execution", label: "Execution", size: 150, hidden: true },
  { id: "assessment", label: "Assessment", size: 150, hidden: true },
  { id: "pass_at_k", label: "pass@k", size: 105, hidden: true },
  { id: "pass_pow_k", label: "pass^k", size: 105, hidden: true },
  { id: "detail", label: "Details", size: 104, required: true },
];
export const VIEWS: Record<string, string> = {
  overview: "Overview",
  tasks: "Tasks",
  trials: "All Trials",
  scoring: "Scoring",
  reliability: "Reliability",
};
export function normalize(hash: string) {
  const p = new URLSearchParams(hash.replace(/^#/, ""));
  if (!Object.hasOwn(VIEWS, p.get("view") || "")) p.set("view", "tasks");
  p.delete("offset");
  p.delete("record_offset");
  const enums: Record<string, string[]> = {
    execution: ["completed", "error", "blocked", "cancelled"],
    assessment: ["completed", "error", "cancelled", "skipped"],
    evaluation: ["passed", "failed", "indeterminate", "not_evaluated"],
    grader_status: [
      "passed",
      "failed",
      "unknown",
      "error",
      "cancelled",
      "not_present",
    ],
    sort: [
      "default",
      "failed_count",
      "score",
      "duration",
      "input_tokens",
      "output_tokens",
    ],
    direction: ["asc", "desc"],
    unstable: ["true", "false"],
    assessment_error: ["true", "false"],
  };
  for (const [key, values] of Object.entries(enums))
    if (p.has(key) && !values.includes(p.get(key) || "")) p.delete(key);
  for (const key of ["score_min", "score_max"])
    if (
      p.has(key) &&
      (p.get(key) === "" ||
        !Number.isFinite(Number(p.get(key))) ||
        Number(p.get(key)) < 0 ||
        Number(p.get(key)) > 1)
    )
      p.delete(key);
  if (
    p.has("score_min") &&
    p.has("score_max") &&
    Number(p.get("score_min")) > Number(p.get("score_max"))
  ) {
    p.delete("score_min");
    p.delete("score_max");
  }
  if (!p.get("grader_id")) {
    for (const key of ["grader_status", "score_min", "score_max"])
      p.delete(key);
    if (p.get("sort") === "score") {
      p.delete("sort");
      p.delete("direction");
    }
  }
  for (const prefix of [
    "task",
    "trial",
    "child",
    "batch",
    "scoring",
    "reliability",
    "event",
    "evidence",
    "model_trial",
  ])
    for (const suffix of ["limit", "offset"]) {
      const key = prefix + "_" + suffix,
        n = Number(p.get(key));
      if (
        p.has(key) &&
        (!Number.isSafeInteger(n) ||
          n < (suffix === "limit" ? 1 : 0) ||
          (suffix === "limit" && n > 200))
      )
        p.delete(key);
    }
  const k = Number(p.get("k"));
  if (p.has("k") && (!Number.isSafeInteger(k) || k < 1 || k > 2147483647))
    p.delete("k");
  return p;
}
export function pageState(p: URLSearchParams, prefix: string) {
  return {
    offset: Number(p.get(prefix + "_offset") || 0),
    limit: Number(p.get(prefix + "_limit") || 20),
  };
}
export function filterQuery(p: URLSearchParams) {
  return Object.fromEntries(
    FILTER_KEYS.filter((k) => p.get(k)).map((k) => [
      k === "task" ? "task_id" : k,
      p.get(k),
    ]),
  );
}
export function filterChange(p: URLSearchParams, change: QueryParams) {
  const result: QueryParams = {
    task_offset: "",
    trial_offset: "",
    reliability_offset: "",
    expanded: "",
    child_offset: "",
    trial: "",
    compare: "",
    reference: "",
    event_offset: "",
    evidence_offset: "",
    ...change,
  };
  if (Object.hasOwn(change, "grader_id") && !change.grader_id) {
    Object.assign(result, { grader_status: "", score_min: "", score_max: "" });
    if ((change.sort ?? p.get("sort")) === "score")
      Object.assign(result, { sort: "default", direction: "" });
  }
  return result;
}
export function clearConditions() {
  return Object.fromEntries(
    FILTER_KEYS.filter((k) => !["sort", "direction"].includes(k)).map((k) => [
      k,
      "",
    ]),
  );
}
export function sessionUrl(template?: string | null, id?: string | null) {
  if (!id || !template?.includes("{sessionId}")) return null;
  let target = template.replaceAll("{sessionId}", encodeURIComponent(id));
  if (!/^[a-z][a-z0-9+.-]*:/i.test(target)) target = "https://" + target;
  try {
    const url = new URL(target);
    return ["https:", "http:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}
export function number(value: unknown) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("en-US", { maximumFractionDigits: 1 })
    : "Unknown";
}
export function percent(value: unknown) {
  return typeof value === "number" && Number.isFinite(value)
    ? (value * 100).toFixed(1) + "%"
    : "Unknown";
}
export function tokens(input: unknown, output: unknown) {
  return number(input) + "/" + number(output);
}
export function rowPreview(
  row: RowIdentity,
  taskView: boolean,
  overrides: PreviewOverrides,
  scope: string,
) {
  return taskView && overrides[row.task_id]?.key === scope
    ? overrides[row.task_id].value
    : row.preview;
}
export function nameOf(batch: Batch) {
  return (
    (batch.display_name !== batch.batch_id ? batch.display_name : "") ||
    batch.experiment?.identity?.identity ||
    "Evaluation " + batch.batch_id.slice(-8)
  );
}
export function graderKey(id: string, metric: string) {
  return "grader:" + JSON.stringify([id, metric]);
}
function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
export function validateLayout(value: unknown): Layout {
  const source = record(value);
  const added: (GraderColumn & { id: string })[] = [];
  const ids = new Set<string>();
  for (const entry of Array.isArray(source.graders) ? source.graders : []) {
    const c = record(entry);
    if (
      typeof c.grader_id !== "string" ||
      !c.grader_id ||
      !["result", "score", "checks"].includes(String(c.metric))
    )
      continue;
    const metric = c.metric as GraderColumn["metric"];
    const id = graderKey(c.grader_id, metric);
    if (
      added.some((x) => x.id === id) ||
      (!ids.has(c.grader_id) && ids.size >= 20)
    )
      continue;
    ids.add(c.grader_id);
    added.push({ grader_id: c.grader_id, metric, id });
  }
  const allowed = new Set([...BASE_COLUMNS, ...added].map((c) => c.id));
  const order = [
    ...new Set(
      (Array.isArray(source.order) ? source.order : []).filter(
        (id): id is string => typeof id === "string" && allowed.has(id),
      ),
    ),
  ];
  for (const c of [...BASE_COLUMNS, ...added])
    if (!order.includes(c.id)) order.push(c.id);
  const storedVisibility = record(source.visibility);
  const visibility = Object.fromEntries(
    BASE_COLUMNS.map((c) => [
      c.id,
      typeof storedVisibility[c.id] === "boolean"
        ? storedVisibility[c.id]
        : !c.hidden,
    ]),
  ) as Record<string, boolean>;
  for (const c of BASE_COLUMNS) if (c.required) visibility[c.id] = true;
  const sizing = Object.fromEntries(
    Object.entries(record(source.sizing)).filter(
      (entry): entry is [string, number] =>
        allowed.has(entry[0]) &&
        typeof entry[1] === "number" &&
        Number.isFinite(entry[1]) &&
        entry[1] >= 72 &&
        entry[1] <= 600,
    ),
  );
  return {
    order: [
      "task",
      ...order.filter((id) => !["task", "detail"].includes(id)),
      "detail",
    ],
    visibility,
    sizing,
    graders: added.map(({ grader_id, metric }) => ({ grader_id, metric })),
  };
}
export function canSelect(
  selected: SelectedTrial[],
  task: string,
  trial: string,
) {
  return (
    !selected.length ||
    (selected.every((x) => x.task_id === task) &&
      (selected.some((x) => x.trial_id === trial) || selected.length < 5))
  );
}

/** Switch workspaces without discarding the report or comparison selection. */
export function workspaceHref(
  params: URLSearchParams,
  workspace: "reports" | "comparison" | "model-evals",
) {
  const next = new URLSearchParams(params);
  if (workspace === "comparison") {
    next.set("workspace", "comparison");
    if (!next.get("baseline") && next.get("batch"))
      next.set("baseline", next.get("batch")!);
  } else if (workspace === "model-evals") next.set("workspace", workspace);
  else next.delete("workspace");
  next.delete("picker");
  return "#" + next;
}
