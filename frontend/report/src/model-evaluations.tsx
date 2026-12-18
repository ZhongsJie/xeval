import {
  Fragment,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";
import { navigate, useQuery } from "./data";
import { pageState, percent } from "./state";
import {
  Badge,
  Button,
  ErrorPanel,
  Icon,
  IconButton,
  Loading,
  Pager,
  Popover,
  ReportMetric,
} from "./ui";
import type {
  ModelEvalEntry,
  ModelEvalStatistics,
  ModelEvalTrial,
  ModelEvalView,
  Page,
} from "./types";

type ModelInputSummary = ModelEvalView["inputs"][number];
type DrawerTarget = {
  taskId: string;
  inputId: string;
  attempt?: number;
  initialTab: "output" | "request_body" | "variables";
  trigger: HTMLButtonElement;
};
type ColumnDef = {
  key: string;
  label: string;
  pinned?: boolean;
  numeric?: boolean;
  wide?: boolean;
  variable?: string;
};

const taskMetrics = [
  ["Pass rate", "pass_rate"],
  ["Passed", "passed"],
  ["Failed", "failed"],
  ["Errors", "errors"],
  ["Total", "total"],
  ["Avg. time", "average_seconds"],
  ["P95 time", "p95_seconds"],
] as const;

function metricValue(
  statistics: ModelEvalStatistics,
  key: keyof ModelEvalStatistics,
) {
  if (key === "pass_rate") return percent(statistics[key]);
  if (key === "average_seconds" || key === "p95_seconds")
    return duration(statistics[key]);
  return statistics[key];
}

function duration(seconds: number | null | undefined) {
  return typeof seconds === "number" ? `${seconds.toFixed(3)} s` : "—";
}

function inputRowKey(
  input: Pick<ModelInputSummary, "task_id" | "input_id" | "expected_tool">,
) {
  return JSON.stringify([input.task_id, input.input_id, input.expected_tool]);
}

function formatVariableValue(value: unknown): string {
  if (value === undefined || value === null) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean")
    return String(value);
  return JSON.stringify(value);
}

const inputVisibilityKey = "xeval.report.model-input-columns.v1";
const trialVisibilityKey = "xeval.report.model-trial-columns.v2";

function loadVisibility(storageKey: string): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(storageKey) || "{}") || {};
  } catch {
    return {};
  }
}

function saveVisibility(storageKey: string, value: Record<string, boolean>) {
  try {
    localStorage.setItem(storageKey, JSON.stringify(value));
  } catch {
    /* Retain in-memory column visibility. */
  }
}

export function ModelReportList({
  params,
  entries,
  selected,
  loading,
  error,
  reload,
  onClose,
}: {
  params: URLSearchParams;
  entries: ModelEvalEntry[];
  selected?: string;
  loading: boolean;
  error: Error | null;
  reload: () => void;
  onClose: () => void;
}) {
  return (
    <>
      <div className="rail-section rail-batch-heading">
        <span>Saved model evaluations</span>
        <span>{loading ? "—" : entries.length}</span>
      </div>
      <nav className="batch-list" aria-label="Saved model evaluations">
        {loading ? (
          <Loading label="Loading model evaluations…" />
        ) : error ? (
          <ErrorPanel error={error} retry={reload} />
        ) : entries.length ? (
          entries.map((entry) => {
            const next = new URLSearchParams(params);
            next.set("model_report", entry.report);
            for (const key of [
              "model_view",
              "model_task",
              "model_trial_offset",
              "model_trial_search",
              "model_trial_column",
              "model_trial_status",
            ])
              next.delete(key);
            const active = selected === entry.report;
            const filename =
              entry.report === "@selected" ? entry.filename : entry.report;
            return (
              <a
                key={entry.report}
                href={"#" + next}
                className={"batch-item" + (active ? " active" : "")}
                aria-current={active ? "page" : undefined}
                onClick={onClose}
              >
                <span className="batch-name" title={entry.task_id}>
                  {entry.task_id}
                </span>
                <small title={filename}>
                  <time dateTime={entry.started_at}>
                    {new Date(entry.started_at).toLocaleString()}
                  </time>
                  <span className="batch-pass">{percent(entry.pass_rate)}</span>
                </small>
              </a>
            );
          })
        ) : (
          <p className="rail-empty">No saved model evaluations.</p>
        )}
      </nav>
    </>
  );
}

export function ModelEvaluations({
  params,
  reportId,
  refresh,
  reload,
}: {
  params: URLSearchParams;
  reportId: string;
  refresh: number;
  reload: () => void;
}) {
  const flatTrials = params.get("model_view") === "trials";
  const selectedTask = params.get("model_task") || "";
  const search = params.get("model_trial_search") || "";
  const column = params.get("model_trial_column") || "all";
  const status = params.get("model_trial_status") || "";
  const [drawer, setDrawer] = useState<DrawerTarget | null>(null);

  const response = useQuery(
    "model-eval",
    {
      report: reportId,
      ...(flatTrials
        ? {
            ...pageState(params, "model_trial"),
            search,
            column,
            status,
            task_id: selectedTask,
          }
        : { limit: 1 }),
    },
    refresh,
  );
  const report = response.data;
  const activeTask =
    report && report.tasks.some((task) => task.task_id === selectedTask)
      ? selectedTask
      : "";

  const toggleStatus = (nextStatus: string) =>
    navigate({
      model_trial_status: status === nextStatus ? "" : nextStatus,
      model_trial_offset: "",
    });

  return (
    <section className="model-evaluations">
      {response.error && <ErrorPanel error={response.error} retry={reload} />}
      {response.loading && !report && (
        <Loading label="Loading model evaluation…" />
      )}
      {report && (
        <>
          <p className="batch-meta">
            <span>{report.dataset_id}</span>
            <span>{report.output_type}</span>
            <span>{report.repeat} attempts per input</span>
            <span>Concurrency {report.concurrency}</span>
          </p>
          <section
            className="kpi-grid model-metrics"
            aria-label="Overall statistics"
          >
            <ReportMetric
              label="Pass rate"
              value={percent(report.overall.pass_rate)}
              detail={`${report.overall.passed} / ${report.overall.total} passed`}
              onClick={() => toggleStatus("passed")}
            />
            <ReportMetric
              label="Tasks"
              value={report.tasks.length}
              detail={`${report.inputs.length} inputs`}
              onClick={() =>
                navigate({
                  model_task: "",
                  model_trial_status: "",
                  model_trial_offset: "",
                })
              }
            />
            <ReportMetric
              label="Trials"
              value={report.overall.total}
              detail={
                report.duration_seconds == null
                  ? `${report.repeat} per input`
                  : `${duration(report.duration_seconds)} elapsed`
              }
            />
            <ReportMetric
              failed
              label="Failed Trials"
              value={report.overall.failed}
              detail={`${report.overall.errors} errors`}
              onClick={() => toggleStatus("failed")}
            />
          </section>
          <div className="batch-health">
            <span>
              Average trial {duration(report.overall.average_seconds)}
            </span>
            <span>P95 trial {duration(report.overall.p95_seconds)}</span>
            <span>
              {report.overall.timed} / {report.overall.total} timed
            </span>
            <button
              type="button"
              className={status === "error" ? "active" : undefined}
              onClick={() => toggleStatus("error")}
            >
              Errors <span>{report.overall.errors}</span>
            </button>
          </div>
          {report.tasks.length > 1 && (
            <ModelTaskOverview
              tasks={report.tasks}
              selectedTask={activeTask}
              onSelectTask={(taskId) =>
                navigate({
                  model_task: activeTask === taskId ? "" : taskId,
                  model_trial_offset: "",
                })
              }
            />
          )}
          <ModelResultsExplorer
            key={reportId}
            reportId={reportId}
            report={report}
            refresh={refresh}
            flatTrials={flatTrials}
            selectedTask={activeTask}
            search={search}
            column={column}
            status={status}
            onInspect={setDrawer}
          />
          {drawer && (
            <ModelDetailDrawer
              reportId={reportId}
              target={drawer}
              refresh={refresh}
              onClose={() => setDrawer(null)}
            />
          )}
        </>
      )}
    </section>
  );
}

function ModelTaskOverview({
  tasks,
  selectedTask,
  onSelectTask,
}: {
  tasks: ModelEvalView["tasks"];
  selectedTask: string;
  onSelectTask: (taskId: string) => void;
}) {
  const columns: ColumnDef[] = [
    { key: "task", label: "Task" },
    ...taskMetrics.map(([label, key]) => ({
      key,
      label,
      numeric: true,
    })),
  ];
  return (
    <ModelResultTable
      title="Tasks"
      columns={columns}
      toolbar={
        <div className="model-task-hint">
          {selectedTask ? (
            <button
              type="button"
              className="filter-chip"
              onClick={() => onSelectTask(selectedTask)}
            >
              Filtered to {selectedTask} <Icon name="close" size={12} />
            </button>
          ) : (
            <span className="muted">
              Select a task to filter inputs and trials below
            </span>
          )}
        </div>
      }
    >
      <tbody>
        {tasks.map((task) => {
          const active = selectedTask === task.task_id;
          return (
            <tr
              className={
                "task-row model-task-selectable" + (active ? " selected" : "")
              }
              key={task.task_id}
              onClick={() => onSelectTask(task.task_id)}
            >
              <td>
                <button
                  type="button"
                  className="model-task-button"
                  aria-pressed={active}
                  title={task.task_id}
                  onClick={(event) => {
                    event.stopPropagation();
                    onSelectTask(task.task_id);
                  }}
                >
                  <span className="task-name">{task.task_id}</span>
                </button>
              </td>
              {taskMetrics.map(([, key]) => (
                <td
                  className={
                    "numeric" +
                    (key === "failed" && task.failed > 0
                      ? " model-count-failed"
                      : key === "errors" && task.errors > 0
                        ? " model-count-error"
                        : "")
                  }
                  key={key}
                >
                  {metricValue(task, key)}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </ModelResultTable>
  );
}

function ColumnVisibilityPicker({
  columns,
  visibility,
  onToggle,
}: {
  columns: ColumnDef[];
  visibility: Record<string, boolean>;
  onToggle: (key: string, checked: boolean) => void;
}) {
  const [columnSearch, setColumnSearch] = useState("");
  return (
    <Popover label="Columns" icon="columns" className="column-picker">
      {(close) => (
        <>
          <header className="popover-heading">
            <h3>Table columns</h3>
            <IconButton label="Close columns" icon="close" onClick={close} />
          </header>
          <label className="search-form">
            <Icon name="search" />
            <input
              type="search"
              aria-label="Find columns"
              placeholder="Find columns…"
              value={columnSearch}
              onChange={(event) => setColumnSearch(event.currentTarget.value)}
            />
          </label>
          <div className="column-list">
            {columns
              .filter((col) =>
                col.label
                  .toLowerCase()
                  .includes(columnSearch.trim().toLowerCase()),
              )
              .map((col) => (
                <div className="column-choice" key={col.key}>
                  <label>
                    <input
                      type="checkbox"
                      checked={col.pinned || visibility[col.key] !== false}
                      disabled={col.pinned}
                      onChange={(event) =>
                        onToggle(col.key, event.currentTarget.checked)
                      }
                    />
                    <span>{col.label}</span>
                  </label>
                </div>
              ))}
          </div>
        </>
      )}
    </Popover>
  );
}

function ModelResultsExplorer({
  reportId,
  report,
  refresh,
  flatTrials,
  selectedTask,
  search,
  column,
  status,
  onInspect,
}: {
  reportId: string;
  report: ModelEvalView;
  refresh: number;
  flatTrials: boolean;
  selectedTask: string;
  search: string;
  column: string;
  status: string;
  onInspect: (target: DrawerTarget) => void;
}) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const [inputVisibility, setInputVisibility] = useState(() =>
    loadVisibility(inputVisibilityKey),
  );
  const [trialVisibility, setTrialVisibility] = useState(() =>
    loadVisibility(trialVisibilityKey),
  );
  const multiTask = report.tasks.length > 1;
  const showTaskColumn = multiTask && !selectedTask;
  const variableColumns = report.variable_columns || [];

  const allInputColumns: ColumnDef[] = useMemo(() => {
    const vars: ColumnDef[] = variableColumns.length
      ? variableColumns.map((name) => ({
          key: `var:${name}`,
          label: name,
          variable: name,
          wide: name === "prompt",
        }))
      : [{ key: "input", label: "Input", wide: true }];
    return [
      { key: "input_id", label: "Input ID", pinned: true },
      ...(showTaskColumn ? [{ key: "task", label: "Task" }] : []),
      { key: "label", label: "Label" },
      ...vars,
      { key: "expected_tool", label: "Expected tool" },
      { key: "pass_rate", label: "Pass rate", numeric: true },
      { key: "outcomes", label: "Outcomes" },
      { key: "average_seconds", label: "Avg. time", numeric: true },
      { key: "p95_seconds", label: "P95 time", numeric: true },
      { key: "body", label: "Request body" },
    ];
  }, [variableColumns, showTaskColumn]);

  const allTrialColumns: ColumnDef[] = useMemo(() => {
    const vars: ColumnDef[] = variableColumns.length
      ? variableColumns.map((name) => ({
          key: `var:${name}`,
          label: name,
          variable: name,
          wide: name === "prompt",
        }))
      : [{ key: "input", label: "Input", wide: true }];
    return [
      { key: "input_id", label: "Input ID", pinned: true },
      ...(showTaskColumn ? [{ key: "task", label: "Task" }] : []),
      { key: "label", label: "Label" },
      ...vars,
      { key: "attempt", label: "Attempt", numeric: true },
      { key: "status", label: "Status" },
      { key: "expected_tool", label: "Expected tool" },
      { key: "tool_calls", label: "Tool calls" },
      { key: "duration", label: "Duration", numeric: true },
      { key: "error", label: "Error" },
      { key: "inspect", label: "Inspect" },
    ];
  }, [variableColumns, showTaskColumn]);

  const visibleInputColumns = allInputColumns.filter(
    (col) => col.pinned || inputVisibility[col.key] !== false,
  );
  const visibleTrialColumns = allTrialColumns.filter(
    (col) => col.pinned || trialVisibility[col.key] !== false,
  );

  const filteredInputs = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return report.inputs.filter((input) => {
      if (selectedTask && input.task_id !== selectedTask) return false;
      if (status === "passed" && input.passed === 0) return false;
      if (status === "failed" && input.failed === 0) return false;
      if (status === "error" && input.errors === 0) return false;
      if (needle) {
        const variableText = Object.values(input.variables || {})
          .map(formatVariableValue)
          .join("\n");
        const haystack = [
          input.task_id,
          input.input_id,
          input.input_label || "",
          input.input_text || "",
          input.expected_tool,
          variableText,
        ]
          .join("\n")
          .toLowerCase();
        if (!haystack.includes(needle)) return false;
      }
      return true;
    });
  }, [report.inputs, selectedTask, status, search]);

  const hasFilters = Boolean(selectedTask || status || search);

  const searchColumnOptions = useMemo(
    () => [
      ["all", "All summary fields"],
      ["task", "Task"],
      ["input", "Input"],
      ["label", "Label"],
      ...variableColumns.map((name) => [`var:${name}`, `Variable: ${name}`]),
      ["attempt", "Attempt"],
      ["status", "Status"],
      ["expected_tool", "Expected tool"],
      ["tool_calls", "Tool calls"],
      ["duration", "Duration"],
      ["error", "Error"],
      ["output", "Output"],
    ],
    [variableColumns],
  );

  const toolbar = (
    <div className="model-explorer-controls">
      <div
        className="model-mode-switch"
        role="group"
        aria-label="Results display mode"
      >
        <button
          type="button"
          className={!flatTrials ? "active" : undefined}
          aria-pressed={!flatTrials}
          onClick={() => navigate({ model_view: "", model_trial_offset: "" })}
        >
          By input ({filteredInputs.length})
        </button>
        <button
          type="button"
          className={flatTrials ? "active" : undefined}
          aria-pressed={flatTrials}
          onClick={() =>
            navigate({ model_view: "trials", model_trial_offset: "" })
          }
        >
          All trials ({report.overall.total})
        </button>
      </div>
      <select
        className="model-trial-status"
        aria-label="Filter by status"
        value={status}
        onChange={(event) =>
          navigate({
            model_trial_status: event.target.value,
            model_trial_offset: "",
          })
        }
      >
        <option value="">All statuses</option>
        <option value="passed">Passed</option>
        <option value="failed">Failed</option>
        <option value="error">Error</option>
      </select>
      <form
        className="table-toolbar model-trial-search"
        key={JSON.stringify([search, column, flatTrials])}
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          navigate({
            model_trial_column: flatTrials ? String(form.get("column")) : "",
            model_trial_search: String(form.get("search")),
            model_trial_offset: "",
          });
        }}
      >
        {flatTrials && (
          <select
            name="column"
            aria-label="Trial search column"
            defaultValue={column}
          >
            {searchColumnOptions.map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        )}
        <label className="search-form">
          <Icon name="search" />
          <input
            type="search"
            name="search"
            aria-label={flatTrials ? "Search trials" : "Search inputs"}
            placeholder={
              flatTrials ? "Search trials or output…" : "Search dataset fields…"
            }
            defaultValue={search}
          />
        </label>
        <button type="submit" className="button">
          Search
        </button>
      </form>
      <ColumnVisibilityPicker
        columns={flatTrials ? allTrialColumns : allInputColumns}
        visibility={flatTrials ? trialVisibility : inputVisibility}
        onToggle={(key, checked) => {
          if (flatTrials) {
            const next = { ...trialVisibility, [key]: checked };
            setTrialVisibility(next);
            saveVisibility(trialVisibilityKey, next);
          } else {
            const next = { ...inputVisibility, [key]: checked };
            setInputVisibility(next);
            saveVisibility(inputVisibilityKey, next);
          }
        }}
      />
    </div>
  );

  const filterBar = hasFilters ? (
    <div className="model-active-filters" aria-label="Active filters">
      {selectedTask && (
        <button
          type="button"
          className="filter-chip"
          onClick={() => navigate({ model_task: "", model_trial_offset: "" })}
        >
          Task: {selectedTask} <Icon name="close" size={12} />
        </button>
      )}
      {status && (
        <button
          type="button"
          className="filter-chip"
          onClick={() =>
            navigate({ model_trial_status: "", model_trial_offset: "" })
          }
        >
          Status: {status} <Icon name="close" size={12} />
        </button>
      )}
      {search && (
        <button
          type="button"
          className="filter-chip"
          onClick={() =>
            navigate({
              model_trial_search: "",
              model_trial_column: "",
              model_trial_offset: "",
            })
          }
        >
          Search: “{search}” <Icon name="close" size={12} />
        </button>
      )}
      <button
        type="button"
        className="text-action"
        onClick={() =>
          navigate({
            model_task: "",
            model_trial_status: "",
            model_trial_search: "",
            model_trial_column: "",
            model_trial_offset: "",
          })
        }
      >
        Clear all
      </button>
    </div>
  ) : null;

  if (flatTrials) {
    return (
      <ModelFlatTrialsTable
        trials={report.trials}
        columns={visibleTrialColumns}
        toolbar={toolbar}
        filterBar={filterBar}
        onInspect={onInspect}
      />
    );
  }

  function renderInputCell(
    input: ModelInputSummary,
    col: ColumnDef,
    isExpanded: boolean,
    toggleExpand: () => void,
  ): ReactNode {
    if (col.variable !== undefined) {
      const formatted = formatVariableValue(input.variables?.[col.variable]);
      return (
        <span className="model-input-preview" title={formatted}>
          {formatted}
        </span>
      );
    }
    switch (col.key) {
      case "input_id":
        return (
          <div className="model-input-cell">
            <IconButton
              icon={isExpanded ? "down" : "chevron"}
              label={
                isExpanded
                  ? `Collapse trials for ${input.input_id}`
                  : `Expand ${input.total} trials for ${input.input_id}`
              }
              aria-expanded={isExpanded}
              onClick={toggleExpand}
            />
            <button
              type="button"
              className="model-input-trigger"
              onClick={toggleExpand}
            >
              <span className="task-name" translate="no" title={input.input_id}>
                {input.input_id}
              </span>
            </button>
          </div>
        );
      case "task":
        return (
          <span className="task-name" title={input.task_id}>
            {input.task_id}
          </span>
        );
      case "label":
        return input.input_label ?? "—";
      case "input":
        return (
          <span
            className="model-input-preview"
            title={input.input_text ?? input.input_id}
          >
            {input.input_text ?? input.input_id}
          </span>
        );
      case "expected_tool":
        return <code className="tool-chip">{input.expected_tool}</code>;
      case "pass_rate":
        return <strong>{percent(input.pass_rate)}</strong>;
      case "outcomes":
        return (
          <div className="model-outcome-pills">
            <span className="outcome-pass">
              {input.passed}/{input.total} passed
            </span>
            {input.failed > 0 && (
              <Badge value="failed" label={`${input.failed} failed`} />
            )}
            {input.errors > 0 && (
              <Badge value="error" label={`${input.errors} error`} />
            )}
          </div>
        );
      case "average_seconds":
        return duration(input.average_seconds);
      case "p95_seconds":
        return duration(input.p95_seconds);
      case "body":
        return input.has_request_body ? (
          <Button
            icon="eye"
            onClick={(event) =>
              onInspect({
                taskId: input.task_id,
                inputId: input.input_id,
                initialTab: "request_body",
                trigger: event.currentTarget,
              })
            }
          >
            Body
          </Button>
        ) : (
          "—"
        );
      default:
        return "—";
    }
  }

  return (
    <ModelResultTable
      title="Results"
      columns={visibleInputColumns}
      toolbar={toolbar}
      filterBar={filterBar}
    >
      <tbody>
        {filteredInputs.map((input) => {
          const key = inputRowKey(input);
          const isExpanded = expanded === key;
          const toggle = () => setExpanded(isExpanded ? null : key);
          return (
            <Fragment key={key}>
              <tr
                className={
                  "task-row model-input-row" +
                  (isExpanded ? " expanded" : "") +
                  (input.failed > 0 || input.errors > 0 ? " has-issues" : "")
                }
              >
                {visibleInputColumns.map((col) => (
                  <td
                    key={col.key}
                    className={col.numeric ? "numeric" : undefined}
                  >
                    {renderInputCell(input, col, isExpanded, toggle)}
                  </td>
                ))}
              </tr>
              {isExpanded && (
                <tr className="model-expanded-row">
                  <td colSpan={visibleInputColumns.length}>
                    <ModelInputTrialsPanel
                      reportId={reportId}
                      input={input}
                      status={status}
                      refresh={refresh}
                      onInspect={onInspect}
                    />
                  </td>
                </tr>
              )}
            </Fragment>
          );
        })}
        {!filteredInputs.length && (
          <tr>
            <td colSpan={visibleInputColumns.length}>No matching inputs.</td>
          </tr>
        )}
      </tbody>
    </ModelResultTable>
  );
}

function ModelInputTrialsPanel({
  reportId,
  input,
  status,
  refresh,
  onInspect,
}: {
  reportId: string;
  input: ModelInputSummary;
  status: string;
  refresh: number;
  onInspect: (target: DrawerTarget) => void;
}) {
  const [offset, setOffset] = useState(0);
  const limit = 20;
  const response = useQuery(
    "model-eval",
    {
      report: reportId,
      task_id: input.task_id,
      input_id: input.input_id,
      status,
      offset,
      limit,
    },
    refresh,
  );
  const trials = response.data?.trials;

  return (
    <div className="model-inline-trials">
      {response.loading && !trials ? (
        <Loading label="Loading trials…" />
      ) : response.error ? (
        <ErrorPanel error={response.error} />
      ) : trials && trials.items.length ? (
        <>
          <table
            className="data-table model-child-table"
            aria-label={`Trials for ${input.input_id}`}
          >
            <thead>
              <tr>
                <th scope="col">Attempt</th>
                <th scope="col">Status</th>
                <th scope="col">Tool calls</th>
                <th scope="col">Duration</th>
                <th scope="col">Error</th>
                <th scope="col">Inspect</th>
              </tr>
            </thead>
            <tbody>
              {trials.items.map((trial) => (
                <tr
                  className="trial-row"
                  key={JSON.stringify([
                    trial.task_id,
                    trial.input_id,
                    trial.attempt,
                  ])}
                >
                  <td className="numeric">#{trial.attempt}</td>
                  <td>
                    <Badge value={trial.status} />
                  </td>
                  <td>
                    {trial.tool_calls.length ? (
                      <div className="model-tool-list">
                        {trial.tool_calls.map((name, index) => (
                          <code
                            key={`${name}-${index}`}
                            className={
                              "tool-chip" +
                              (name === trial.expected_tool
                                ? " matched"
                                : " mismatched")
                            }
                          >
                            {name}
                          </code>
                        ))}
                      </div>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td className="numeric">
                    {duration(trial.duration_seconds)}
                  </td>
                  <td>{trial.error || "—"}</td>
                  <td>
                    <div className="model-inspect-actions">
                      {(trial.has_output || trial.error) && (
                        <Button
                          icon="eye"
                          onClick={(event) =>
                            onInspect({
                              taskId: trial.task_id,
                              inputId: trial.input_id,
                              attempt: trial.attempt,
                              initialTab: "output",
                              trigger: event.currentTarget,
                            })
                          }
                        >
                          Output
                        </Button>
                      )}
                      {trial.has_request_body && (
                        <Button
                          onClick={(event) =>
                            onInspect({
                              taskId: trial.task_id,
                              inputId: trial.input_id,
                              attempt: trial.attempt,
                              initialTab: "request_body",
                              trigger: event.currentTarget,
                            })
                          }
                        >
                          Body
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {trials.total > limit && (
            <Pager
              data={trials}
              unit="Trials"
              compact
              onPage={(nextOffset) => setOffset(nextOffset)}
            />
          )}
        </>
      ) : (
        <p className="muted">No matching trials for this input.</p>
      )}
    </div>
  );
}

function ModelFlatTrialsTable({
  trials,
  columns,
  toolbar,
  filterBar,
  onInspect,
}: {
  trials: Page<ModelEvalTrial>;
  columns: ColumnDef[];
  toolbar: ReactNode;
  filterBar: ReactNode;
  onInspect: (target: DrawerTarget) => void;
}) {
  function cell(trial: ModelEvalTrial, col: ColumnDef): ReactNode {
    if (col.variable !== undefined) {
      const formatted = formatVariableValue(trial.variables?.[col.variable]);
      return (
        <span className="model-input-preview" title={formatted}>
          {formatted}
        </span>
      );
    }
    switch (col.key) {
      case "input_id":
        return (
          <span className="task-name" translate="no" title={trial.input_id}>
            {trial.input_id}
          </span>
        );
      case "task":
        return (
          <span className="task-name" title={trial.task_id}>
            {trial.task_id}
          </span>
        );
      case "input":
        return (
          <span
            className="model-input-preview"
            title={trial.input_text ?? trial.input_id}
          >
            {trial.input_text ?? trial.input_id}
          </span>
        );
      case "label":
        return trial.input_label ?? "—";
      case "attempt":
        return `#${trial.attempt}`;
      case "status":
        return <Badge value={trial.status} />;
      case "expected_tool":
        return <code className="tool-chip">{trial.expected_tool}</code>;
      case "tool_calls":
        return trial.tool_calls.length ? (
          <div className="model-tool-list">
            {trial.tool_calls.map((name, index) => (
              <code
                key={`${name}-${index}`}
                className={
                  "tool-chip" +
                  (name === trial.expected_tool ? " matched" : " mismatched")
                }
              >
                {name}
              </code>
            ))}
          </div>
        ) : (
          "—"
        );
      case "duration":
        return duration(trial.duration_seconds);
      case "error":
        return trial.error || "—";
      case "inspect":
        return (
          <div className="model-inspect-actions">
            {(trial.has_output || trial.error) && (
              <Button
                icon="eye"
                onClick={(event) =>
                  onInspect({
                    taskId: trial.task_id,
                    inputId: trial.input_id,
                    attempt: trial.attempt,
                    initialTab: "output",
                    trigger: event.currentTarget,
                  })
                }
              >
                Output
              </Button>
            )}
            {trial.has_request_body && (
              <Button
                onClick={(event) =>
                  onInspect({
                    taskId: trial.task_id,
                    inputId: trial.input_id,
                    attempt: trial.attempt,
                    initialTab: "request_body",
                    trigger: event.currentTarget,
                  })
                }
              >
                Body
              </Button>
            )}
          </div>
        );
      default:
        return "—";
    }
  }

  return (
    <ModelResultTable
      title="All trials"
      columns={columns}
      toolbar={toolbar}
      filterBar={filterBar}
      footer={<Pager data={trials} prefix="model_trial" unit="Trials" />}
    >
      <tbody>
        {trials.items.map((trial) => (
          <tr
            className="task-row"
            key={JSON.stringify([trial.task_id, trial.input_id, trial.attempt])}
          >
            {columns.map((col) => (
              <td className={col.numeric ? "numeric" : undefined} key={col.key}>
                {cell(trial, col)}
              </td>
            ))}
          </tr>
        ))}
        {!trials.items.length && (
          <tr>
            <td colSpan={columns.length}>No matching trials.</td>
          </tr>
        )}
      </tbody>
    </ModelResultTable>
  );
}

function ModelResultTable({
  title,
  columns,
  children,
  footer,
  toolbar,
  filterBar,
}: {
  title: string;
  columns: ColumnDef[];
  children: ReactNode;
  footer?: ReactNode;
  toolbar?: ReactNode;
  filterBar?: ReactNode;
}) {
  const heading = useId();
  return (
    <section className="table-card model-result-card" aria-labelledby={heading}>
      <header className="table-toolbar">
        <h2 id={heading}>{title}</h2>
        {toolbar}
      </header>
      {filterBar}
      <div
        className="results-scroll"
        tabIndex={0}
        aria-label={`Scrollable ${title.toLowerCase()} table`}
      >
        <table
          className="data-table model-results-table"
          aria-labelledby={heading}
        >
          <colgroup>
            {columns.map((col) => (
              <col
                key={col.key}
                className={col.wide ? "model-input-column" : undefined}
              />
            ))}
          </colgroup>
          <thead>
            <tr>
              {columns.map((col) => (
                <th scope="col" key={col.key}>
                  <div className="column-heading">
                    <span>{col.label}</span>
                  </div>
                </th>
              ))}
            </tr>
          </thead>
          {children}
        </table>
      </div>
      {footer}
    </section>
  );
}

function ModelDetailDrawer({
  reportId,
  target,
  refresh,
  onClose,
}: {
  reportId: string;
  target: DrawerTarget;
  refresh: number;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const titleId = useId();
  const [tab, setTab] = useState<"output" | "request_body" | "variables">(
    target.initialTab,
  );
  const response = useQuery(
    "model-eval-detail",
    {
      report: reportId,
      task_id: target.taskId,
      input_id: target.inputId,
      ...(target.attempt !== undefined ? { attempt: target.attempt } : {}),
    },
    refresh,
  );
  const detail = response.data;

  useLayoutEffect(() => {
    const element = dialog.current;
    element?.showModal();
    title.current?.focus();
    return () => {
      element?.close();
      requestAnimationFrame(() =>
        (target.trigger.isConnected
          ? target.trigger
          : document.getElementById("report-main")
        )?.focus(),
      );
    };
  }, [target.trigger]);

  const hasTrial = target.attempt !== undefined;

  return (
    <dialog
      className="trial-drawer model-output-drawer"
      ref={dialog}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <header className="drawer-header">
        <div className="drawer-title-row">
          <h2 id={titleId} ref={title} tabIndex={-1}>
            {hasTrial ? "Trial details" : "Input request body"}
          </h2>
          <div className="drawer-controls">
            <IconButton
              label="Close detail drawer"
              icon="close"
              onClick={onClose}
            />
          </div>
        </div>
        <div className="drawer-identity">
          <span>
            {target.taskId} · {target.inputId}
            {hasTrial ? ` · Attempt #${target.attempt}` : ""}
          </span>
        </div>
        {detail && (
          <div className="drawer-statuses">
            {detail.trial && <Badge value={detail.trial.status} />}
            {detail.trial && (
              <span>
                Duration <b>{duration(detail.trial.duration_seconds)}</b>
              </span>
            )}
            <span>
              Expected tool <b>{detail.expected_tool}</b>
            </span>
            {detail.trial && (
              <span>
                Tool calls <b>{detail.trial.tool_calls.join(", ") || "—"}</b>
              </span>
            )}
          </div>
        )}
        <nav className="drawer-tabs" aria-label="Detail sections">
          {hasTrial && (
            <button
              type="button"
              className={tab === "output" ? "active" : undefined}
              aria-current={tab === "output" ? "page" : undefined}
              onClick={() => setTab("output")}
            >
              Output
            </button>
          )}
          <button
            type="button"
            className={tab === "request_body" ? "active" : undefined}
            aria-current={tab === "request_body" ? "page" : undefined}
            onClick={() => setTab("request_body")}
          >
            Request body
          </button>
          <button
            type="button"
            className={tab === "variables" ? "active" : undefined}
            aria-current={tab === "variables" ? "page" : undefined}
            onClick={() => setTab("variables")}
          >
            Dataset variables
          </button>
        </nav>
      </header>
      <div className="drawer-scroll">
        {response.loading && !detail ? (
          <Loading label="Loading saved payload…" />
        ) : response.error ? (
          <ErrorPanel error={response.error} />
        ) : detail ? (
          tab === "output" && detail.trial ? (
            <>
              {detail.trial.error && (
                <section className="model-drawer-section">
                  <h3>Error</h3>
                  <p role="status">{detail.trial.error}</p>
                </section>
              )}
              <section className="model-drawer-section">
                <h3>Raw output</h3>
                {detail.trial.output !== null ? (
                  <pre>{JSON.stringify(detail.trial.output, null, 2)}</pre>
                ) : (
                  <p className="muted">No model output recorded.</p>
                )}
              </section>
            </>
          ) : tab === "request_body" ? (
            <section className="model-drawer-section">
              <h3>Rendered request body</h3>
              {detail.request_body !== null ? (
                <pre>{JSON.stringify(detail.request_body, null, 2)}</pre>
              ) : (
                <p className="muted">
                  No request body was recorded for this legacy report.
                </p>
              )}
            </section>
          ) : (
            <section className="model-drawer-section">
              <h3>Dataset variables</h3>
              {Object.keys(detail.variables || {}).length ? (
                <dl className="model-variables-list">
                  {Object.entries(detail.variables).map(([key, value]) => (
                    <div key={key}>
                      <dt>{key}</dt>
                      <dd>
                        <pre className="model-input-text">
                          {typeof value === "string"
                            ? value
                            : JSON.stringify(value, null, 2)}
                        </pre>
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="muted">No dataset variables recorded.</p>
              )}
            </section>
          )
        ) : null}
      </div>
    </dialog>
  );
}
