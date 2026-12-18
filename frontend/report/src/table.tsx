import type { Dispatch, SetStateAction } from "react";
import type {
  BatchSummary,
  ChildFooter,
  ColumnDescriptor,
  Inspect,
  Layout,
  Navigate,
  PreviewOverrides,
  ResultRow,
  SelectedTrial,
  SetLayout,
  TableRow,
} from "./types";
import type { RowData } from "@tanstack/table-core";
declare module "@tanstack/table-core" {
  interface ColumnMeta<TData extends RowData, TValue>
    extends ColumnDescriptor {}
}
import { createTable, getCoreRowModel } from "@tanstack/table-core";
import { useEffect, useMemo, useState } from "react";
import { navigate, useQuery } from "./data";
import {
  BASE_COLUMNS,
  FILTER_KEYS,
  canSelect,
  clearConditions,
  filterChange,
  filterQuery,
  graderKey,
  number,
  pageState,
  percent,
  rowPreview,
  tokens,
  validateLayout,
} from "./state";
import {
  Badge,
  Button,
  ErrorPanel,
  Icon,
  IconButton,
  Loading,
  Pager,
  Popover,
} from "./ui";
import { ContentPreview } from "./previews";
const definitions = BASE_COLUMNS;
function Filters({
  params,
  apply,
  k,
}: {
  params: URLSearchParams;
  apply: Navigate;
  k: number;
}) {
  const [error, setError] = useState("");
  return (
    <Popover label="Filters" icon="filter">
      {(close) => (
        <form
          className="filter-form"
          onSubmit={(e) => {
            e.preventDefault();
            const values = Object.fromEntries(
              [...new FormData(e.currentTarget)].map(([k, v]) => [
                k,
                String(v),
              ]),
            );
            values.assessment_error =
              e.currentTarget.querySelector<HTMLInputElement>(
                '[name="assessment_error"]',
              )?.checked
                ? "true"
                : "";
            if (
              (values.grader_status ||
                values.score_min ||
                values.score_max ||
                values.sort === "score") &&
              !values.grader_id
            ) {
              setError("Enter a Grader ID for score or Grader conditions.");
              e.currentTarget
                .querySelector<HTMLInputElement>('[name="grader_id"]')
                ?.focus();
              return;
            }
            if (
              values.score_min !== "" &&
              values.score_max !== "" &&
              Number(values.score_min) > Number(values.score_max)
            ) {
              setError("Minimum score must not exceed maximum score.");
              return;
            }
            const nextK = values.k;
            delete values.k;
            apply(values);
            navigate({ k: nextK });
            close();
          }}
        >
          <h3>Filter saved Trials</h3>
          <p>
            Conditions must match the same Trial. Task metrics retain all
            samples.
          </p>
          {Object.entries({
            evaluation: ["passed", "failed", "indeterminate", "not_evaluated"],
            execution: ["completed", "error", "blocked", "cancelled"],
            assessment: ["completed", "error", "cancelled", "skipped"],
            grader_status: [
              "passed",
              "failed",
              "unknown",
              "error",
              "cancelled",
              "not_present",
            ],
          }).map(([key, values]) => (
            <label key={key}>
              {
                (
                  {
                    evaluation: "Result",
                    execution: "Execution",
                    assessment: "Assessment",
                    grader_status: "Grader status",
                  } as Record<string, string>
                )[key]
              }
              <select name={key} defaultValue={params.get(key) || ""}>
                <option value="">All</option>
                {values.map((v) => (
                  <option key={v} value={v}>
                    {v.replaceAll("_", " ")}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <label>
            Trial consistency
            <select name="unstable" defaultValue={params.get("unstable") || ""}>
              <option value="">All observations</option>
              <option value="true">Observed mixed results</option>
              <option value="false">No observed mixture</option>
            </select>
          </label>
          <label className="check-filter">
            <input
              type="checkbox"
              name="assessment_error"
              value="true"
              defaultChecked={params.get("assessment_error") === "true"}
            />
            Assessment or Grader error
          </label>
          <label>
            Grader ID
            <input
              name="grader_id"
              defaultValue={params.get("grader_id") || ""}
              autoComplete="off"
            />
          </label>
          <div className="form-grid">
            <label>
              Minimum score
              <input
                name="score_min"
                type="number"
                min="0"
                max="1"
                step="any"
                defaultValue={params.get("score_min") || ""}
              />
            </label>
            <label>
              Maximum score
              <input
                name="score_max"
                type="number"
                min="0"
                max="1"
                step="any"
                defaultValue={params.get("score_max") || ""}
              />
            </label>
          </div>
          <label>
            Sort by
            <select name="sort" defaultValue={params.get("sort") || "default"}>
              {Object.entries({
                default: "Task order",
                failed_count: "Failed count",
                score: "Grader score",
                duration: "Duration",
                input_tokens: "Input tokens",
                output_tokens: "Output tokens",
              }).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <div className="form-grid">
            <label>
              Direction
              <select
                name="direction"
                defaultValue={params.get("direction") || ""}
              >
                <option value="">Default</option>
                <option value="asc">Ascending</option>
                <option value="desc">Descending</option>
              </select>
            </label>
            <label>
              Reliability k
              <input
                name="k"
                type="number"
                min="1"
                max="2147483647"
                step="1"
                defaultValue={k}
              />
            </label>
          </div>
          {error && (
            <p role="alert" className="inline-error">
              {error}
            </p>
          )}
          <button className="button primary" type="submit">
            Apply filters
          </button>
        </form>
      )}
    </Popover>
  );
}
function Columns({
  layout,
  setLayout,
  batch,
}: {
  layout: Layout;
  setLayout: SetLayout;
  batch: string | null;
}) {
  const [search, setSearch] = useState(""),
    [offset, setOffset] = useState(0),
    [opened, setOpened] = useState(false),
    [message, setMessage] = useState("");
  const catalogue = useQuery(
    "analysis",
    { batch, section: "scoring", search, offset, limit: 20 },
    0,
    opened,
  );
  const descriptors: ColumnDescriptor[] = [
    ...definitions,
    ...layout.graders.map((g) => ({
      ...g,
      id: graderKey(g.grader_id, g.metric),
      label: g.grader_id + " · " + g.metric,
    })),
  ];
  const update = (change: Partial<Layout>) =>
    setLayout(validateLayout({ ...layout, ...change }));
  return (
    <Popover
      label="Columns"
      icon="columns"
      className="column-picker"
      onOpen={() => setOpened(true)}
    >
      {(close) => (
        <>
          <header className="popover-heading">
            <div>
              <h3>Table columns</h3>
              <p>Visibility, order and width share this table.</p>
            </div>
            <IconButton label="Close columns" icon="close" onClick={close} />
          </header>
          <div className="column-list">
            {layout.order.map((id, index) => {
              const c = descriptors.find((c) => c.id === id);
              if (!c) return null;
              return (
                <div key={id} className="column-choice">
                  <label>
                    <input
                      type="checkbox"
                      checked={layout.visibility[id] !== false}
                      disabled={c.required}
                      onChange={(e) =>
                        update({
                          visibility: {
                            ...layout.visibility,
                            [id]: e.currentTarget.checked,
                          },
                        })
                      }
                    />
                    <span>{c.label}</span>
                  </label>
                  <div>
                    <IconButton
                      label={"Move " + c.label + " earlier"}
                      icon="up"
                      disabled={c.required || index <= 1}
                      onClick={() => {
                        const order = [...layout.order];
                        [order[index - 1], order[index]] = [
                          order[index],
                          order[index - 1],
                        ];
                        update({ order });
                      }}
                    />
                    <IconButton
                      label={"Move " + c.label + " later"}
                      icon="down"
                      disabled={c.required || index >= layout.order.length - 2}
                      onClick={() => {
                        const order = [...layout.order];
                        [order[index + 1], order[index]] = [
                          order[index],
                          order[index + 1],
                        ];
                        update({ order });
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
          <h3>Recorded Graders</h3>
          <form
            className="search-form"
            onSubmit={(e) => {
              e.preventDefault();
              setSearch(
                String(
                  new FormData(e.currentTarget).get("grader_search") || "",
                ),
              );
              setOffset(0);
            }}
          >
            <input
              type="search"
              name="grader_search"
              aria-label="Search Grader columns"
              placeholder="Search Grader ID…"
              autoComplete="off"
            />
            <button type="submit" className="button">
              Search
            </button>
          </form>
          {message && <p role="status">{message}</p>}
          {catalogue.loading ? (
            <Loading label="Loading Graders…" />
          ) : catalogue.error ? (
            <ErrorPanel error={catalogue.error} />
          ) : (
            catalogue.data?.items.map((g) => (
              <fieldset key={g.grader_id} className="grader-columns">
                <legend>{g.grader_id}</legend>
                {(["result", "score", "checks"] as const).map((metric) => (
                  <label key={metric}>
                    <input
                      type="checkbox"
                      checked={layout.graders.some(
                        (c) =>
                          c.grader_id === g.grader_id && c.metric === metric,
                      )}
                      onChange={(e) => {
                        const checked = e.currentTarget.checked;
                        if (
                          checked &&
                          !layout.graders.some(
                            (c) => c.grader_id === g.grader_id,
                          ) &&
                          new Set(layout.graders.map((c) => c.grader_id))
                            .size >= 20
                        ) {
                          setMessage("Choose at most 20 Grader IDs.");
                          e.currentTarget.checked = false;
                          return;
                        }
                        update({
                          graders: checked
                            ? [
                                ...layout.graders,
                                { grader_id: g.grader_id, metric },
                              ]
                            : layout.graders.filter(
                                (c) =>
                                  !(
                                    c.grader_id === g.grader_id &&
                                    c.metric === metric
                                  ),
                              ),
                        });
                      }}
                    />
                    {metric}
                  </label>
                ))}
              </fieldset>
            ))
          )}
          <Pager
            compact
            data={catalogue.data}
            unit="Graders"
            onPage={setOffset}
          />
          <Button onClick={() => setLayout(validateLayout(null))}>
            Restore defaults
          </Button>
        </>
      )}
    </Popover>
  );
}
function resultCell(row: ResultRow) {
  if (row.kind === "trial") return <Badge value={row.evaluation_status} />;
  return (
    <div className="result-counts">
      {Object.entries(row.evaluation_counts || {})
        .filter(([, n]) => n)
        .map(([status, count]) => (
          <Badge
            key={status}
            value={status}
            label={`${count} ${status === "indeterminate" ? "unknown" : status.replaceAll("_", " ")}`}
          />
        ))}
    </div>
  );
}
function graderCell(row: ResultRow, g: ColumnDescriptor) {
  const cell = row.grader_cells?.find((c) => c.grader_id === g.grader_id);
  if (!cell || ("present" in cell && !cell.present))
    return <span className="muted">Not present</span>;
  if (g.metric === "result")
    return "counts" in cell ? (
      <div className="result-counts">
        {Object.entries(cell.counts)
          .filter(([, n]) => n)
          .map(([s, n]) => (
            <Badge key={s} value={s} label={`${n} ${s}`} />
          ))}
      </div>
    ) : (
      <Badge value={cell.bucket} />
    );
  if (g.metric === "score")
    return (
      <span className="numeric">
        {number(
          typeof cell.score === "object" ? cell.score?.value : cell.score,
        )}
      </span>
    );
  return cell.assertions_total ? (
    <span className="numeric">
      {cell.assertions_passed}/{cell.assertions_total}
    </span>
  ) : (
    <span className="muted">Not applicable</span>
  );
}
export function ResultsTable({
  params,
  summary,
  layout,
  setLayout,
  refresh,
  inspect,
  selected,
  setSelected,
}: {
  params: URLSearchParams;
  summary: BatchSummary;
  layout: Layout;
  setLayout: SetLayout;
  refresh: number;
  inspect: Inspect;
  selected: SelectedTrial[];
  setSelected: Dispatch<SetStateAction<SelectedTrial[]>>;
}) {
  const [previews, setPreviews] = useState<PreviewOverrides>({}),
    [selectionError, setSelectionError] = useState("");
  const view = params.get("view"),
    prefix =
      view === "trials"
        ? "trial"
        : view === "reliability"
          ? "reliability"
          : "task",
    taskView = view !== "trials";
  const pkey = JSON.stringify(filterQuery(params));
  const graderIds = [...new Set(layout.graders.map((g) => g.grader_id))],
    k = Number(params.get("k") || summary.experiment?.repeat || 1);
  const query = {
    batch: params.get("batch"),
    ...filterQuery(params),
    ...pageState(params, prefix),
    grader_columns: JSON.stringify(graderIds),
    include_previews: "true",
    ...(taskView
      ? {
          k,
          locate_trial:
            params.get("trial") && !params.get("expanded")
              ? params.get("trial")
              : undefined,
        }
      : { projection: "compact" }),
  };
  const result = useQuery(taskView ? "tasks" : "trials", query, refresh),
    children = useQuery(
      "trials",
      {
        batch: query.batch,
        projection: "compact",
        ...filterQuery(params),
        task_id: params.get("expanded"),
        ...pageState(params, "child"),
        grader_columns: query.grader_columns,
        include_previews: "true",
      },
      refresh,
      taskView && !!params.get("expanded"),
    );
  const apply: Navigate = (change) => {
    setPreviews({});
    setSelected([]);
    navigate(filterChange(params, change));
  };
  const rows = useMemo(() => {
    const all: TableRow[] = [];
    for (const row of result.data?.items || []) {
      const display: ResultRow =
        "trial_id" in row
          ? {
              ...row,
              kind: "trial",
              preview: rowPreview(row, taskView, previews, pkey),
            }
          : {
              ...row,
              kind: "task",
              preview: rowPreview(row, taskView, previews, pkey),
            };
      all.push(display);
      if (
        display.kind === "task" &&
        display.task_id === params.get("expanded")
      ) {
        for (const trial of children.data?.items || [])
          all.push({ ...trial, kind: "trial" });
        if (
          children.loading ||
          children.error ||
          !children.data ||
          children.data.total < display.started ||
          children.data.total > children.data.limit ||
          children.data.offset > 0
        )
          all.push({
            kind: "child-footer",
            task_id: row.task_id,
            started: display.started,
          });
      }
    }
    return all;
  }, [
    result.data,
    children.data,
    children.loading,
    children.error,
    params.get("expanded"),
    previews,
    pkey,
  ]);
  useEffect(() => {
    if (
      result.data &&
      "location" in result.data &&
      result.data.location === "found" &&
      !params.get("expanded")
    )
      navigate(
        {
          expanded: result.data.located_task_id,
          [prefix + "_offset"]: result.data.offset,
        },
        true,
      );
  }, [result.data]);
  useEffect(() => {
    if (
      result.data &&
      result.data.offset >= result.data.total &&
      result.data.offset > 0
    )
      navigate(
        {
          [prefix + "_offset"]: result.data.total
            ? Math.floor((result.data.total - 1) / result.data.limit) *
              result.data.limit
            : 0,
        },
        true,
      );
  }, [result.data]);
  const descriptors: ColumnDescriptor[] = [
    ...definitions,
    ...layout.graders
      .filter((g) => summary.available_grader_ids?.includes(g.grader_id))
      .map((g) => ({
        ...g,
        id: graderKey(g.grader_id, g.metric),
        label: g.grader_id + " · " + g.metric,
        size: 145,
      })),
  ];
  const columns = descriptors.map((c) => ({
    id: c.id,
    header: c.label,
    size: c.size,
    minSize: 72,
    maxSize: 600,
    enableHiding: !c.required,
    meta: c,
    cell: () => null,
  }));
  const [table] = useState(() =>
    createTable<TableRow>({
      data: [],
      columns: [],
      getCoreRowModel: getCoreRowModel(),
      state: {},
      onStateChange: () => {},
      renderFallbackValue: null,
    }),
  );
  const [sizingInfo, setSizingInfo] = useState(
    () => table.initialState.columnSizingInfo,
  );
  table.setOptions((old) => ({
    ...old,
    data: rows,
    columns,
    state: {
      ...table.initialState,
      columnVisibility: {
        ...layout.visibility,
        ...(!taskView
          ? { trials: false, pass_at_k: false, pass_pow_k: false }
          : {}),
      },
      columnOrder: layout.order,
      columnSizing: layout.sizing,
      columnSizingInfo: sizingInfo,
    },
    onColumnSizingChange: (update) =>
      setLayout(
        validateLayout({
          ...layout,
          sizing: typeof update === "function" ? update(layout.sizing) : update,
        }),
      ),
    onColumnSizingInfoChange: setSizingInfo,
    columnResizeMode: "onChange",
  }));
  const expand = (row: ResultRow) =>
    navigate({
      expanded: params.get("expanded") === row.task_id ? "" : row.task_id,
      child_offset: "",
    });
  function cell(row: ResultRow, column: ColumnDescriptor) {
    const task = row.kind === "task";
    if (column.grader_id) return graderCell(row, column);
    switch (column.id) {
      case "task":
        return (
          <div
            className={"task-identity " + (!task && taskView ? "child" : "")}
          >
            {task && (
              <IconButton
                label={
                  (params.get("expanded") === row.task_id
                    ? "Collapse"
                    : "Expand") +
                  " Trials for " +
                  row.task_name
                }
                icon={
                  params.get("expanded") === row.task_id ? "down" : "chevron"
                }
                onClick={() => expand(row)}
              />
            )}
            <div>
              <span className="task-name" title={row.task_name || row.task_id}>
                {task ? (
                  row.task_name
                ) : (
                  <button
                    className="text-action"
                    onClick={() => inspect(row.trial_id)}
                  >
                    Trial #{row.iteration}
                  </button>
                )}
              </span>
              <small title={row.task_id}>
                {task
                  ? row.task_id
                  : taskView
                    ? row.trial_id
                    : row.task_name || row.task_id}
              </small>
            </div>
            {row.identity_warning && (
              <span title={row.identity_warning} className="warning-icon">
                <Icon name="warning" />
              </span>
            )}
          </div>
        );
      case "input":
      case "output":
      case "session":
        return (
          <ContentPreview
            row={row}
            kind={column.id}
            params={params}
            sessionTemplate={summary.session_url_template}
            onSelect={(preview) =>
              setPreviews((old) => ({
                ...old,
                [row.task_id]: { key: pkey, value: preview },
              }))
            }
            onInspect={inspect}
          />
        );
      case "result":
        return resultCell(row);
      case "trials":
        return (
          <span className="numeric" title="Started / planned">
            {task ? `${row.started}/${row.planned}` : "—"}
          </span>
        );
      case "execution":
      case "assessment":
        return task ? (
          <div className="result-counts">
            {Object.entries(
              row[
                column.id === "execution"
                  ? "execution_counts"
                  : "assessment_counts"
              ] || {},
            )
              .filter(([, count]) => count)
              .map(([status, count]) => (
                <Badge
                  key={status}
                  value={status}
                  label={count + " " + status}
                />
              ))}
          </div>
        ) : (
          <Badge
            value={
              row[
                column.id === "execution"
                  ? "execution_status"
                  : "assessment_status"
              ]
            }
          />
        );
      case "tokens":
        return (
          <div className="metric">
            <span
              className="numeric"
              title={
                task
                  ? `Input ${row.performance?.input_tokens?.known}/${row.started} known; output ${row.performance?.output_tokens?.known}/${row.started} known`
                  : "Actual input/output tokens"
              }
            >
              {tokens(
                task
                  ? row.performance?.input_tokens?.value
                  : row.token_usage?.input_tokens,
                task
                  ? row.performance?.output_tokens?.value
                  : row.token_usage?.output_tokens,
              )}
            </span>
            {task && <small>Average</small>}
          </div>
        );
      case "duration": {
        const n = task ? row.performance?.duration?.value : row.duration;
        return (
          <div className="metric">
            <span className="numeric">
              {typeof n === "number" ? n.toFixed(2) + "s" : "Unknown"}
            </span>
            {task && <small>Average</small>}
          </div>
        );
      }
      case "pass_at_k":
      case "pass_pow_k":
        return (
          <span
            className="numeric"
            title={
              task
                ? `n=${row.started}; k=${k}; all started samples`
                : "Not applicable to one Trial"
            }
          >
            {task ? percent(row.reliability?.[column.id]) : "—"}
          </span>
        );
      case "detail":
        return task ? (
          <button className="text-action" onClick={() => expand(row)}>
            {params.get("expanded") === row.task_id
              ? "Hide Trials"
              : "View Trials"}
          </button>
        ) : (
          <div className="trial-actions">
            <label className="checkbox-target">
              <input
                type="checkbox"
                aria-label={`Compare Trial ${row.iteration} of ${row.task_name || row.task_id}`}
                disabled={!!row.identity_warning}
                checked={selected.some((s) => s.trial_id === row.trial_id)}
                onChange={(e) => {
                  if (
                    e.currentTarget.checked &&
                    !canSelect(selected, row.task_id, row.trial_id)
                  ) {
                    e.currentTarget.checked = false;
                    setSelectionError("Select 2–5 Trials from the same Task.");
                    return;
                  }
                  setSelected(
                    e.currentTarget.checked
                      ? [...selected, row]
                      : selected.filter((s) => s.trial_id !== row.trial_id),
                  );
                }}
              />
            </label>
            <button
              className="text-action"
              data-trial-trigger={row.trial_id}
              onClick={() => inspect(row.trial_id)}
            >
              Inspect
            </button>
          </div>
        );
    }
  }
  function childStatus(row: ChildFooter) {
    return (
      <div className="child-status">
        {children.loading ? (
          <span role="status">Loading Trials…</span>
        ) : children.error ? (
          <ErrorPanel error={children.error} />
        ) : (
          <>
            <span>
              {children.data?.total} matching / {row.started} started Trials
            </span>
            {(children.data?.total ?? 0) < row.started && (
              <button
                className="text-action"
                onClick={() =>
                  apply({
                    ...clearConditions(),
                    expanded: row.task_id,
                    task: row.task_id,
                  })
                }
              >
                View all Task Trials
              </button>
            )}
            <Pager compact data={children.data} prefix="child" unit="Trials" />
          </>
        )}
      </div>
    );
  }
  const active = FILTER_KEYS.filter(
    (key) => params.get(key) && !["sort", "direction"].includes(key),
  );
  return (
    <section className="table-card" aria-label="Results table">
      <div className="table-toolbar">
        <form
          className="search-form"
          key={params.get("search") || ""}
          onSubmit={(e) => {
            e.preventDefault();
            apply({
              search: String(new FormData(e.currentTarget).get("search") || ""),
            });
          }}
        >
          <Icon name="search" />
          <input
            type="search"
            name="search"
            aria-label="Search Task name or ID"
            placeholder="Search Task name or ID…"
            defaultValue={params.get("search") || ""}
            autoComplete="off"
          />
          <button type="submit" className="sr-only">
            Search
          </button>
        </form>
        <select
          className="result-filter"
          aria-label="Filter result"
          value={params.get("evaluation") || ""}
          onChange={(e) => apply({ evaluation: e.currentTarget.value })}
        >
          <option value="">All results</option>
          <option value="failed">Failed</option>
          <option value="passed">Passed</option>
          <option value="indeterminate">Unknown</option>
          <option value="not_evaluated">Not evaluated</option>
        </select>
        <Filters params={params} apply={apply} k={k} />
        <span className="toolbar-spacer" />
        <span className="table-scope">
          {params.get("sort")
            ? `Sorted: ${params.get("sort")?.replaceAll("_", " ")} ${params.get("direction") || ""}`
            : taskView
              ? "Full Task metrics"
              : "Trial actual values"}
        </span>
        <Columns layout={layout} setLayout={setLayout} batch={query.batch} />
      </div>
      {selectionError && (
        <p role="alert" className="inline-error">
          {selectionError}
        </p>
      )}
      {active.length > 0 && (
        <div className="active-conditions">
          {active.map((key) => (
            <button
              key={key}
              type="button"
              className="condition"
              onClick={() => apply({ [key]: "" })}
            >
              {key === "evaluation" ? "Result" : key.replaceAll("_", " ")}:{" "}
              {params.get(key)}
              <Icon name="close" size={12} />
            </button>
          ))}
          <button
            className="text-action"
            onClick={() => apply(clearConditions())}
          >
            Clear filters
          </button>
        </div>
      )}
      {result.loading ? (
        <Loading />
      ) : result.error ? (
        <ErrorPanel
          error={result.error}
          retry={() => {
            location.reload();
          }}
        />
      ) : (
        <>
          <div className="result-caption">
            <span>
              {result.data?.total} matching {taskView ? "Tasks" : "Trials"}
            </span>
            <small>
              {taskView
                ? `${result.data?.matched_trials} matching Trials · metrics use all Task samples`
                : "Actual Trial observations"}
            </small>
          </div>
          {view === "reliability" && (
            <p className="scope-help">
              pass@{k}: at least one healthy success. pass^{k}: all {k} samples
              succeed. n &lt; k stays Unknown. Columns can be customized.
            </p>
          )}
          <div
            className="results-scroll"
            aria-label="Scrollable evaluation table"
            tabIndex={0}
          >
            <table
              className="data-table"
              style={{ width: Math.max(table.getTotalSize(), 600) }}
            >
              <colgroup>
                {table.getVisibleLeafColumns().map((c) => (
                  <col key={c.id} style={{ width: c.getSize() }} />
                ))}
              </colgroup>
              <thead>
                {table.getHeaderGroups().map((group) => (
                  <tr key={group.id}>
                    {group.headers.map((header) => {
                      const c = header.column.columnDef.meta!;
                      return (
                        <th
                          key={header.id}
                          className={"head-" + c.id}
                          scope="col"
                          aria-sort={
                            c.sort === params.get("sort")
                              ? params.get("direction") === "asc"
                                ? "ascending"
                                : "descending"
                              : undefined
                          }
                        >
                          <div className="column-heading">
                            {c.sort ? (
                              <button
                                type="button"
                                onClick={() =>
                                  apply({
                                    sort: c.sort,
                                    direction:
                                      params.get("sort") === c.sort &&
                                      params.get("direction") !== "asc"
                                        ? "asc"
                                        : "desc",
                                  })
                                }
                              >
                                {c.label}
                                <Icon
                                  name={
                                    params.get("sort") === c.sort &&
                                    params.get("direction") === "asc"
                                      ? "up"
                                      : "down"
                                  }
                                  size={12}
                                />
                              </button>
                            ) : (
                              <span>
                                {c.id === "pass_at_k"
                                  ? `pass@${k}`
                                  : c.id === "pass_pow_k"
                                    ? `pass^${k}`
                                    : c.label}
                              </span>
                            )}
                          </div>
                          <button
                            type="button"
                            className="resize-handle"
                            aria-label={"Resize " + c.label + " column"}
                            title="Drag to resize; arrow keys adjust width"
                            onMouseDown={header.getResizeHandler()}
                            onTouchStart={header.getResizeHandler()}
                            onKeyDown={(e) => {
                              if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
                                e.preventDefault();
                                table.setColumnSizing((old) => ({
                                  ...old,
                                  [c.id]: Math.max(
                                    72,
                                    Math.min(
                                      600,
                                      header.column.getSize() +
                                        (e.key === "ArrowRight" ? 16 : -16),
                                    ),
                                  ),
                                }));
                              }
                            }}
                          />
                        </th>
                      );
                    })}
                  </tr>
                ))}
              </thead>
              <tbody>
                {table.getRowModel().rows.map(({ original: row }) =>
                  row.kind === "child-footer" ? (
                    <tr
                      key={JSON.stringify([row.kind, row.task_id])}
                      className="child-table-footer"
                    >
                      <td colSpan={table.getVisibleLeafColumns().length}>
                        {childStatus(row)}
                      </td>
                    </tr>
                  ) : (
                    <tr
                      key={JSON.stringify([
                        row.kind,
                        row.kind === "trial" ? row.trial_id : row.task_id,
                      ])}
                      className={
                        row.kind === "trial"
                          ? "trial-row" +
                            (params.get("trial") === row.trial_id
                              ? " selected"
                              : "")
                          : "task-row"
                      }
                    >
                      {table.getVisibleLeafColumns().map((column) => (
                        <td
                          key={column.id}
                          className={"cell-" + column.id}
                          data-column={column.columnDef.meta!.label}
                        >
                          {cell(row, column.columnDef.meta!)}
                        </td>
                      ))}
                    </tr>
                  ),
                )}
              </tbody>
            </table>
            {!rows.length && (
              <div className="empty-state">
                <h3>No matching results</h3>
                <p>Adjust the conditions or select another Batch.</p>
                <Button onClick={() => apply(clearConditions())}>
                  Clear filters
                </Button>
              </div>
            )}
          </div>
          {selected.length > 0 && (
            <div className="selection-bar">
              <span>
                {selected.length} selected · same Task · up to 5 Trials
              </span>
              <Button
                className="primary"
                disabled={selected.length < 2}
                onClick={() =>
                  navigate({
                    compare: JSON.stringify(selected.map((s) => s.trial_id)),
                    trial: "",
                  })
                }
              >
                Compare Trials
              </Button>
              <button className="text-action" onClick={() => setSelected([])}>
                Clear selection
              </button>
            </div>
          )}
          <Pager
            data={result.data}
            prefix={prefix}
            unit={taskView ? "Tasks" : "Trials"}
          />
        </>
      )}
    </section>
  );
}
