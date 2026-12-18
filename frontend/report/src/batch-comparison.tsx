import { useEffect, useRef, useState } from "react";
import { api, navigate, useQuery } from "./data";
import {
  definitionStatus,
  difference,
  pairTasks,
  taskCounts,
} from "./comparison";
import { nameOf, number, percent } from "./state";
import { Button, ErrorPanel, Icon, Loading } from "./ui";
import type { BatchSummary, MetricMean, TaskRow } from "./types";

async function allTasks(batch: string) {
  const tasks: TaskRow[] = [];
  for (let offset = 0; ; ) {
    const page = await api("tasks", { batch, offset, limit: 200 });
    tasks.push(...page.items);
    offset += page.items.length;
    if (offset >= page.total) return tasks;
    if (!page.items.length)
      throw new Error("Task list changed while loading. Refresh to retry.");
  }
}
function BatchPicker({
  label,
  marker,
  value,
  other,
  refresh,
  requested,
  onChange,
}: {
  label: string;
  marker: string;
  value: string;
  other: string;
  refresh: number;
  requested: boolean;
  onChange: (value: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [expanded, setExpanded] = useState(!value);
  const [retry, setRetry] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const choices = useQuery(
    "reports",
    { projection: "compact", search, offset, limit: 5 },
    refresh + retry,
    expanded,
  );
  const selected = useQuery(
    "report",
    { batch: value, projection: "compact" },
    refresh,
    !!value,
  );
  useEffect(() => {
    if (!requested) return;
    setExpanded(true);
    navigate({ picker: "" });
    requestAnimationFrame(() => input.current?.focus());
  }, [requested]);
  return (
    <section className="batch-picker" aria-label={label}>
      <button
        ref={trigger}
        className="batch-picker-trigger"
        aria-expanded={expanded}
        aria-controls={`picker-${marker}`}
        onClick={() => setExpanded(!expanded)}
      >
        <span className={`comparison-marker side-${marker.toLowerCase()}`}>
          {marker}
        </span>
        <span className="batch-picker-identity">
          <small>{label}</small>
          <strong>
            {selected.data
              ? nameOf(selected.data)
              : value
                ? "Selected Batch"
                : "Choose a Batch"}
          </strong>
          <span title={value}>
            {selected.data?.started_at
              ? new Date(selected.data.started_at).toLocaleString()
              : value || "Search your saved evaluations"}
          </span>
        </span>
        <span className="batch-picker-change">
          {expanded ? "Close" : "Change"}
        </span>
        <Icon name={expanded ? "up" : "down"} />
      </button>
      {expanded && (
        <div
          className="batch-picker-options"
          id={`picker-${marker}`}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setExpanded(false);
              trigger.current?.focus();
            }
          }}
        >
          <label className="comparison-search">
            <Icon name="search" />
            <input
              ref={input}
              aria-label={`Search ${label}`}
              type="search"
              placeholder="Search name, ID or date…"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setOffset(0);
              }}
            />
          </label>
          {choices.error ? (
            <ErrorPanel
              error={choices.error}
              retry={() => setRetry((n) => n + 1)}
            />
          ) : choices.loading ? (
            <div className="picker-status" role="status">
              Loading batches…
            </div>
          ) : (
            <>
              <div
                className="batch-picker-list"
                aria-label={`${label} choices`}
              >
                {choices.data?.items.map((batch) => (
                  <button
                    key={batch.source_relative_path}
                    className="batch-choice"
                    disabled={batch.source_relative_path === other}
                    aria-pressed={batch.source_relative_path === value}
                    onClick={() => {
                      onChange(batch.source_relative_path);
                      setExpanded(false);
                      trigger.current?.focus();
                    }}
                  >
                    <span>
                      <strong>{nameOf(batch)}</strong>
                      <small>
                        {batch.started_at
                          ? new Date(batch.started_at).toLocaleString()
                          : "Unknown date"}{" "}
                        · {batch.batch_id}
                      </small>
                    </span>
                    {batch.source_relative_path === value ? (
                      <Icon name="check" />
                    ) : (
                      <span className="choice-pass-rate">
                        {percent(batch.pass_rate)}
                      </span>
                    )}
                  </button>
                ))}
                {choices.data?.total === 0 && (
                  <div className="picker-status">
                    No matching batches. Try another name or date.
                  </div>
                )}
              </div>
              {choices.data && choices.data.total > 5 && (
                <div className="picker-pager">
                  <Button
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - 5))}
                  >
                    Previous
                  </Button>
                  <span>
                    {offset + 1}–{Math.min(offset + 5, choices.data.total)} of{" "}
                    {choices.data.total}
                  </span>
                  <Button
                    disabled={offset + 5 >= choices.data.total}
                    onClick={() => setOffset(offset + 5)}
                  >
                    Next
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
function Delta({
  a,
  b,
  rate = false,
}: {
  a: number | null | undefined;
  b: number | null | undefined;
  rate?: boolean;
}) {
  const value = difference(a, b);
  return (
    <span
      className={`comparison-delta numeric ${value === null ? "unknown" : value === 0 ? "unchanged" : "changed"}`}
    >
      {value === null
        ? "Unknown"
        : `${value > 0 ? "+" : ""}${number(rate ? value * 100 : value)}${rate ? " pp" : ""}`}
    </span>
  );
}
function Mean({ metric }: { metric?: MetricMean }) {
  return metric ? (
    <>
      <span>{number(metric.value)}</span>
      <small>
        {metric.known}/{metric.total} known
      </small>
    </>
  ) : (
    <>—</>
  );
}
type Loaded = { summary: BatchSummary; tasks: TaskRow[] };
export function BatchComparison({
  params,
  refresh,
}: {
  params: URLSearchParams;
  refresh: number;
}) {
  const a = params.get("baseline") || "",
    b = params.get("candidate") || "";
  const [data, setData] = useState<{
    key: string;
    values?: Loaded[];
    error?: Error;
  } | null>(null);
  const [retry, setRetry] = useState(0);
  const key = JSON.stringify([a, b, refresh, retry]);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [definitionFilter, setDefinitionFilter] = useState("all");
  useEffect(() => {
    setPage(0);
    if (!a || !b || a === b) return;
    let current = true;
    Promise.all(
      [a, b].map(async (batch) => {
        const [summary, tasks] = await Promise.all([
          api("report", { batch, projection: "compact" }),
          allTasks(batch),
        ]);
        return { summary, tasks };
      }),
    ).then(
      (values) => {
        if (current) setData({ key, values });
      },
      (error) => {
        if (current) setData({ key, error });
      },
    );
    return () => {
      current = false;
    };
  }, [key]);
  const loaded = data?.key === key ? data : null;
  const values = loaded?.values;
  const manifests = values?.map((v) => v.summary.experiment || {});
  const rows = values
    ? pairTasks(values[0].tasks, values[1].tasks).map((row) => ({
        ...row,
        definition: definitionStatus(
          manifests![0],
          manifests![1],
          row.id,
          row.left,
          row.right,
        ),
      }))
    : [];
  const uncertain = rows.filter(
    (row) => row.definition !== "Same definition",
  ).length;
  const filtered = rows.filter(
    (row) =>
      (definitionFilter === "all" || row.definition !== "Same definition") &&
      `${row.id} ${row.left?.task_name || ""} ${row.right?.task_name || ""}`
        .toLowerCase()
        .includes(search.toLowerCase()),
  );
  const cautions = manifests
    ? (
        [
          ["scoring_fingerprint", "Scoring rules"],
          ["policy_version", "Evaluation policy"],
          ["tools_fingerprint", "Tools"],
          ["connection_fingerprint", "Connection"],
          ["concurrency", "Concurrency"],
          ["repeat", "Trials per Task"],
        ] as const
      )
        .map(([field, label]) => {
          const x = manifests[0][field],
            y = manifests[1][field];
          return x == null || y == null
            ? `${label}: unknown`
            : x !== y
              ? `${label}: differs`
              : null;
        })
        .filter(Boolean)
    : [];
  return (
    <div className="batch-comparison">
      <div className="comparison-intro">
        <p>Compare outcomes and resource usage across two saved batches.</p>
        <span>Difference = candidate B − baseline A</span>
      </div>
      <div className="batch-pickers">
        <BatchPicker
          label="Baseline"
          marker="A"
          requested={params.get("picker") === "baseline"}
          value={a}
          other={b}
          refresh={refresh}
          onChange={(baseline) => navigate({ baseline })}
        />
        <Button
          className="comparison-swap"
          icon="refresh"
          disabled={!a || !b || a === b}
          onClick={() => navigate({ baseline: b, candidate: a })}
        >
          Swap A / B
        </Button>
        <BatchPicker
          label="Candidate"
          marker="B"
          requested={params.get("picker") === "candidate"}
          value={b}
          other={a}
          refresh={refresh}
          onChange={(candidate) => navigate({ candidate })}
        />
      </div>
      {!a || !b ? (
        <div className="comparison-empty">
          <Icon name="columns" size={24} />
          <h2>
            {a || b
              ? "Choose the second Batch"
              : "Choose two batches to compare"}
          </h2>
          <p>
            Start with a baseline, then select a candidate. You’ll see pass
            rates, Task results and resource usage side by side.
          </p>
        </div>
      ) : a === b ? (
        <p role="alert">Choose two different batches.</p>
      ) : loaded?.error ? (
        <ErrorPanel error={loaded.error} retry={() => setRetry((n) => n + 1)} />
      ) : !values ? (
        <Loading label="Loading complete Batch metrics…" />
      ) : (
        <>
          <section
            className={`comparison-caution ${uncertain || cautions.length ? "needs-review" : ""}`}
            aria-label="Comparison context"
          >
            <div className="comparison-context-heading">
              <Icon name={uncertain ? "warning" : "check"} />
              <h2>
                {uncertain
                  ? `${uncertain} Tasks need a definition check`
                  : rows.length
                    ? "Task definitions match"
                    : "No Task definitions to compare"}
              </h2>
              {uncertain > 0 && (
                <button
                  className="text-action"
                  onClick={() => {
                    setDefinitionFilter("review");
                    setSearch("");
                    setPage(0);
                    document
                      .getElementById("comparison-tasks")
                      ?.scrollIntoView();
                  }}
                >
                  Review Tasks <Icon name="chevron" size={13} />
                </button>
              )}
            </div>
            <p>
              {rows.length - uncertain} of {rows.length} Tasks have matching
              recorded definitions. Version and execution differences can affect
              results; differences alone do not establish an Agent improvement
              or regression.
            </p>
            {cautions.length > 0 && (
              <details className="comparison-controls">
                <summary>
                  Other comparison conditions · {cautions.length} to review
                </summary>
                <ul>
                  {cautions.map((caution) => (
                    <li key={caution}>{caution}</li>
                  ))}
                </ul>
              </details>
            )}
          </section>
          <section
            className="table-card comparison-summary-section"
            id="comparison-summary"
            tabIndex={-1}
          >
            <header className="comparison-section-heading">
              <h2>Batch summary</h2>
              <span>Full Batch scope</span>
            </header>
            <div className="results-scroll">
              <table className="scoring-table comparison-summary">
                <caption className="sr-only">
                  Full Batch metrics · A: {nameOf(values[0].summary)} · B:{" "}
                  {nameOf(values[1].summary)}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Metric</th>
                    {values.map((value, index) => (
                      <th scope="col" key={index}>
                        <span>
                          {index === 0 ? "A · Baseline" : "B · Candidate"}
                        </span>
                        <small title={nameOf(value.summary)}>
                          {nameOf(value.summary)}
                        </small>
                      </th>
                    ))}
                    <th scope="col">
                      Difference<small>B − A</small>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    {
                      group: "Evaluation",
                      label: "Trial pass rate",
                      note: "Passed / started Trials",
                      a: values[0].summary.pass_rate,
                      b: values[1].summary.pass_rate,
                      rate: true,
                    },
                    ...(["total", "started", "passed"] as const).map(
                      (field, index) => ({
                        group: index === 0 ? "Tasks" : "",
                        label: ["Total Tasks", "Started Tasks", "Passed Tasks"][
                          index
                        ],
                        note: index === 2 ? "All started Trials passed" : "",
                        a: taskCounts(values[0].tasks)[field],
                        b: taskCounts(values[1].tasks)[field],
                      }),
                    ),
                    ...(["started", "planned", "passed"] as const).map(
                      (field, index) => ({
                        group: index === 0 ? "Trials" : "",
                        label: `${field[0].toUpperCase()}${field.slice(1)} Trials`,
                        note: "",
                        a: values[0].summary[field],
                        b: values[1].summary[field],
                      }),
                    ),
                  ].map((row) => (
                    <tr
                      key={row.label}
                      className={row.group ? "comparison-group-start" : ""}
                    >
                      <th scope="row">
                        {row.label}
                        {row.note && <small>{row.note}</small>}
                      </th>
                      <td>{"rate" in row ? percent(row.a) : number(row.a)}</td>
                      <td>{"rate" in row ? percent(row.b) : number(row.b)}</td>
                      <td>
                        <Delta a={row.a} b={row.b} rate={"rate" in row} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <details className="comparison-method">
              <summary>How these metrics are calculated</summary>
              <p>
                A Task passes when it has at least one started Trial and all
                started Trials passed. Unstarted planned Trials are excluded.
                Each Batch uses its full Task set; different Task sets and
                repeat counts affect aggregates.
              </p>
            </details>
          </section>
          <section
            className="table-card comparison-task-section"
            id="comparison-tasks"
            tabIndex={-1}
          >
            <header className="comparison-task-heading">
              <div>
                <h2>
                  Task comparison <span>{rows.length}</span>
                </h2>
                <p>
                  Paired by Task ID · means across known measurements from all
                  started Trials.
                </p>
              </div>
              <div className="comparison-task-tools">
                <label className="comparison-search">
                  <Icon name="search" />
                  <input
                    type="search"
                    aria-label="Search compared Tasks"
                    placeholder="Search Tasks…"
                    value={search}
                    onChange={(e) => {
                      setSearch(e.target.value);
                      setPage(0);
                    }}
                  />
                </label>
                <label className="comparison-filter">
                  <span className="sr-only">Filter Task definitions</span>
                  <select
                    aria-label="Filter Task definitions"
                    value={definitionFilter}
                    onChange={(e) => {
                      setDefinitionFilter(e.target.value);
                      setPage(0);
                    }}
                  >
                    <option value="all">All definitions</option>
                    <option value="review">Needs review ({uncertain})</option>
                  </select>
                </label>
              </div>
            </header>
            <div
              className="results-scroll comparison-task-scroll"
              tabIndex={0}
              role="region"
              aria-label="Task metrics comparison, scroll horizontally for all metrics"
            >
              <table className="scoring-table task-comparison-table">
                <thead>
                  <tr>
                    <th scope="col" rowSpan={2}>
                      Task / definition
                    </th>
                    <th scope="col" rowSpan={2}>
                      Passed / started Trials<small>A · B</small>
                    </th>
                    {[
                      "Mean tokens in",
                      "Mean tokens out",
                      "Mean duration (s)",
                    ].map((label) => (
                      <th key={label} scope="colgroup" colSpan={3}>
                        {label}
                      </th>
                    ))}
                  </tr>
                  <tr>
                    {[0, 1, 2].flatMap((i) =>
                      ["A", "B", "B − A"].map((label) => (
                        <th key={`${i}${label}`} scope="col">
                          {label}
                        </th>
                      )),
                    )}
                  </tr>
                </thead>
                <tbody>
                  {filtered.slice(page * 20, (page + 1) * 20).map((row) => (
                    <tr key={row.id}>
                      <th scope="row">
                        <span>
                          {row.left?.task_name ||
                            row.right?.task_name ||
                            row.id}
                        </span>
                        <small>{row.id}</small>
                        <span
                          className={
                            row.definition === "Same definition"
                              ? "badge neutral"
                              : "badge warning"
                          }
                        >
                          {row.definition}
                        </span>
                        {(!row.left || !row.right) && (
                          <small>Only in {row.left ? "A" : "B"}</small>
                        )}
                      </th>
                      <td>
                        <span className="comparison-trial-pair">
                          <span>
                            <span className="pair-label">A</span>
                            {row.left
                              ? `${row.left.passed}/${row.left.started}`
                              : "—"}
                          </span>
                          <span>
                            <span className="pair-label">B</span>
                            {row.right
                              ? `${row.right.passed}/${row.right.started}`
                              : "—"}
                          </span>
                        </span>
                      </td>
                      {(
                        ["input_tokens", "output_tokens", "duration"] as const
                      ).map((field) => (
                        <MetricCells
                          key={field}
                          a={row.left?.performance[field]}
                          b={row.right?.performance[field]}
                        />
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
              {!filtered.length && (
                <div className="comparison-empty">
                  <h3>No matching Tasks</h3>
                  <p>Try another search or show all definitions.</p>
                  <Button
                    onClick={() => {
                      setSearch("");
                      setDefinitionFilter("all");
                      setPage(0);
                    }}
                  >
                    Clear filters
                  </Button>
                </div>
              )}
            </div>
            <div className="picker-pager comparison-task-pager">
              <span>
                {filtered.length ? page * 20 + 1 : 0}–
                {Math.min((page + 1) * 20, filtered.length)} of{" "}
                {filtered.length} Tasks
              </span>
              <div>
                <Button
                  disabled={!page}
                  icon="left"
                  onClick={() => setPage(page - 1)}
                >
                  Previous
                </Button>
                <span>
                  {page + 1} / {Math.max(1, Math.ceil(filtered.length / 20))}
                </span>
                <Button
                  disabled={(page + 1) * 20 >= filtered.length}
                  icon="chevron"
                  onClick={() => setPage(page + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
function MetricCells({ a, b }: { a?: MetricMean; b?: MetricMean }) {
  return (
    <>
      <td>
        <Mean metric={a} />
      </td>
      <td>
        <Mean metric={b} />
      </td>
      <td>
        <Delta a={a?.value} b={b?.value} />
      </td>
    </>
  );
}
