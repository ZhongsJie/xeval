/** Saved report contracts consumed by the read-only workspace. */
export type QueryValue = string | number | boolean | null | undefined;
export type QueryParams = Record<string, QueryValue>;
export type Navigate = (change: QueryParams, replace?: boolean) => void;
export type Inspect = (trial: string, tab?: string, focus?: string) => void;
export type Counts = Record<string, number>;
export interface PageInfo {
  offset: number;
  limit: number;
  total: number;
}
export interface Page<T> extends PageInfo {
  items: T[];
}
export interface MetricMean {
  value: number | null;
  known: number;
  total: number;
}
export interface Preview {
  trial_id: string | null;
  iteration: number | null;
  session_id: string | null;
  input: string | null;
  output: string | null;
  input_error?: string | null;
  output_error?: string | null;
  input_truncated?: boolean;
  output_truncated?: boolean;
  output_state?: "available" | "empty" | "unavailable" | "not_started";
}
export interface GraderColumn {
  grader_id: string;
  metric: "result" | "score" | "checks";
}
export interface ColumnDescriptor {
  id: string;
  label: string;
  size?: number;
  required?: boolean;
  hidden?: boolean;
  sort?: string;
  grader_id?: string;
  metric?: GraderColumn["metric"];
}
export interface Layout {
  order: string[];
  visibility: Record<string, boolean>;
  sizing: Record<string, number>;
  graders: GraderColumn[];
}
export type SetLayout = (layout: Layout) => void;
export interface Assertion {
  name?: string;
  status: string;
  reason?: string | null;
  evidence_ids?: string[];
}
export interface Grade {
  grader_id: string;
  status: string;
  issue?: string | null;
  reason?: string | null;
  reason_preview?: string;
  error?: string | null;
  assertions?: Assertion[];
}
export interface TrialGraderCell {
  grader_id: string;
  present: boolean;
  bucket: string;
  score: number | null;
  assertions_passed: number;
  assertions_total: number;
}
export interface TaskGraderCell {
  grader_id: string;
  counts: Counts;
  score: MetricMean;
  assertions_passed: number;
  assertions_total: number;
}
export interface RowIdentity {
  task_id: string;
  task_name?: string | null;
  preview?: Preview;
  identity_warning?: string | null;
}
export interface TaskRow extends RowIdentity {
  started: number;
  planned: number;
  passed: number;
  matching_trials: number;
  execution_counts: Counts;
  assessment_counts: Counts;
  evaluation_counts: Counts;
  performance: {
    input_tokens: MetricMean;
    output_tokens: MetricMean;
    duration: MetricMean;
  };
  reliability: { pass_at_k: number | null; pass_pow_k: number | null };
  grader_cells: TaskGraderCell[];
}
export interface TrialRow extends RowIdentity {
  trial_id: string;
  iteration: number;
  session_id: string | null;
  execution_status: string;
  assessment_status: string;
  evaluation_status: string;
  duration: number | null;
  token_usage: Record<string, number | null>;
  grader_cells: TrialGraderCell[];
}
export type TaskDisplayRow = TaskRow & { kind: "task" };
export type TrialDisplayRow = TrialRow & { kind: "trial" };
export type ResultRow = TaskDisplayRow | TrialDisplayRow;
export interface ChildFooter {
  kind: "child-footer";
  task_id: string;
  started: number;
}
export type TableRow = ResultRow | ChildFooter;
export type PreviewOverrides = Record<
  string,
  { key: string; value: Preview | undefined }
>;
export interface SelectedTrial {
  task_id: string;
  trial_id: string;
}
export interface Batch {
  batch_id: string;
  display_name?: string;
  source_relative_path: string;
  started_at: string | null;
  pass_rate: number | null;
  experiment?: {
    repeat?: number;
    identity?: { identity?: string };
    fingerprint_version?: string | null;
    task_fingerprints?: Record<string, string> | null;
    scoring_fingerprint?: string | null;
    policy_version?: string | null;
    tools_fingerprint?: string | null;
    connection_fingerprint?: string | null;
    concurrency?: number | null;
  };
}
export interface BatchSummary extends Batch {
  operation: string;
  task_count: number;
  planned: number;
  started: number;
  passed: number;
  evaluation: Counts;
  execution: Counts;
  assessment: Counts;
  available_grader_ids?: string[];
  session_url_template?: string | null;
}
export interface GraderAggregate {
  grader_id: string;
  counts: Counts;
  recorded_count: number;
  total_trials: number;
}
export interface Analysis extends Page<GraderAggregate> {
  evaluation?: Counts;
  execution?: Counts;
  assessment?: Counts;
  top_failed_tasks?: { task_id: string; task_name?: string; failed: number }[];
}
export interface TaskInput {
  task?: { input?: { turns?: { prompt: unknown }[] } };
  input_error?: string | null;
}
export interface TrialContent extends TaskInput {
  result: TrialRow & { grades?: Grade[]; capture_complete?: boolean | null };
  grades?: Grade[];
  output?: string | null;
  output_error?: string | null;
}
export interface RecordData {
  kind?: string;
  tool_name?: string;
  turn_index?: number;
  scope?: string;
  input?: unknown;
  output?: unknown;
}
export interface Records
  extends Page<{ line: number; error?: string | null; data?: RecordData }> {
  selected_line?: number;
}
export interface TrialLocation {
  task_id: string;
  task_offset: number;
  trial_offset: number;
  child_offset: number;
}
export interface TrialNavigation {
  previous_trial_id: string | null;
  next_trial_id: string | null;
  previous_location: TrialLocation | null;
  next_location: TrialLocation | null;
  selected_in_scope: boolean;
  position: number | null;
  total: number;
}
export interface TaskPage extends Page<TaskRow> {
  matched_trials: number;
  location?: string;
  located_task_id?: string;
}
export interface TrialPage extends Page<TrialRow> {
  matching_tasks?: number;
  matched_trials?: number;
}
export interface ModelEvalEntry {
  report: string;
  filename: string;
  task_id: string;
  dataset_id: string;
  started_at: string;
  pass_rate: number;
}
export interface ModelEvalStatistics {
  total: number;
  passed: number;
  failed: number;
  errors: number;
  pass_rate: number;
  timed: number;
  average_seconds: number | null;
  p95_seconds: number | null;
}
export interface ModelEvalTrial {
  task_id: string;
  input_id: string;
  input_label: string | null;
  input_text: string | null;
  attempt: number;
  status: "passed" | "failed" | "error";
  expected_tool: string;
  tool_calls: string[];
  output?: Record<string, unknown> | null;
  has_output?: boolean;
  has_request_body?: boolean;
  variables?: Record<string, unknown>;
  error: string | null;
  duration_seconds: number | null;
}
export interface ModelEvalDetail {
  task_id: string;
  input_id: string;
  input_label: string | null;
  expected_tool: string;
  variables: Record<string, unknown>;
  request_body: Record<string, unknown> | null;
  trial: (ModelEvalTrial & { output: Record<string, unknown> | null }) | null;
}
export interface ModelEvalView {
  task_id: string;
  dataset_id: string;
  output_type: string;
  repeat: number;
  concurrency: number;
  duration_seconds: number | null;
  variable_columns: string[];
  overall: ModelEvalStatistics;
  tasks: (ModelEvalStatistics & { task_id: string })[];
  inputs: (ModelEvalStatistics & {
    task_id: string;
    input_id: string;
    input_label: string | null;
    input_text: string | null;
    expected_tool: string;
    variables: Record<string, unknown>;
    has_request_body: boolean;
  })[];
  trials: Page<ModelEvalTrial>;
}
export interface ApiResponses {
  reports: Page<Batch>;
  "model-evals": { items: ModelEvalEntry[] };
  "model-eval": ModelEvalView;
  "model-eval-detail": ModelEvalDetail;
  report: BatchSummary;
  tasks: TaskPage;
  trials: TrialPage;
  analysis: Analysis;
  trial: TrialContent;
  "task-input": TaskInput;
  records: Records;
  "trial-navigation": TrialNavigation;
}
export interface SavedContentContext {
  params: URLSearchParams;
  api: (
    route: string,
    params?: QueryParams,
    fresh?: boolean,
  ) => Promise<unknown>;
  navigate: Navigate;
  isCurrent: () => boolean;
}
