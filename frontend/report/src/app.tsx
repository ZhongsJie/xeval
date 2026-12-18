import { ComparisonRailContext } from "./comparison-navigation";
import { BatchComparison } from "./batch-comparison";
import { ModelEvaluations, ModelReportList } from "./model-evaluations";
import { clearSavedContent } from "./saved-content";
import type {
  Batch,
  BatchSummary,
  Layout,
  Navigate,
  Page,
  SelectedTrial,
} from "./types";
import { Badge } from "./ui";
import { createRoot } from "react-dom/client";
import { useEffect, useRef, useState } from "react";
import "./style.css";
import { invalidate, navigate, useLocation, useQuery } from "./data";
import {
  VIEWS,
  filterChange,
  nameOf,
  pageState,
  percent,
  validateLayout,
  workspaceHref,
} from "./state";
import {
  Button,
  ErrorPanel,
  Icon,
  IconButton,
  Loading,
  Pager,
  ReportMetric,
} from "./ui";
import { ResultsTable } from "./table";
import { SavedContent, TrialDrawer } from "./drawer";
function initialLayout() {
  try {
    return validateLayout(
      JSON.parse(localStorage.getItem("xeval.report.grid.v2") || "null"),
    );
  } catch {
    return validateLayout(null);
  }
}
function BatchRail({
  params,
  refresh,
  visible,
  onClose,
  modelReports,
}: {
  params: URLSearchParams;
  refresh: number;
  visible: boolean;
  onClose: () => void;
  modelReports: React.ReactNode;
}) {
  const workspace = params.get("workspace");
  const comparing = workspace === "comparison";
  const modelEvaluations = workspace === "model-evals";
  const [poll, setPoll] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setPoll((n) => n + 1), 5000);
    return () => clearInterval(timer);
  }, []);
  const response = useQuery(
    "reports",
    {
      projection: "compact",
      search: params.get("batch_search") || "",
      ...pageState(params, "batch"),
    },
    refresh + poll,
    !comparing && !modelEvaluations,
  );
  const retained = useRef<{ scope: string; data: Page<Batch> } | null>(null);
  const scope = JSON.stringify([
    params.get("batch_search"),
    pageState(params, "batch"),
  ]);
  if (response.data) retained.current = { scope, data: response.data };
  const batches = {
    ...response,
    data:
      response.data ||
      (retained.current?.scope === scope ? retained.current.data : null),
  };
  return (
    <aside
      className={"batch-rail " + (visible ? "shown" : "")}
      id="batch-navigation"
      hidden={!visible}
      aria-label="Evaluation batches"
    >
      <div className="brand">
        <span className="brand-symbol">x</span>
        <span>xeval</span>
      </div>
      <p className="brand-description">Agent evaluation</p>
      <nav className="rail-workspaces" aria-label="Workspaces">
        <a
          href={workspaceHref(params, "reports")}
          aria-current={!comparing && !modelEvaluations ? "page" : undefined}
          onClick={onClose}
        >
          <Icon name="panel" />
          Batch reports
        </a>
        <a
          href={workspaceHref(params, "comparison")}
          aria-current={
            params.get("workspace") === "comparison" ? "page" : undefined
          }
          onClick={onClose}
        >
          <Icon name="columns" />
          Batch comparison
        </a>
        <a
          href={workspaceHref(params, "model-evals")}
          aria-current={modelEvaluations ? "page" : undefined}
          onClick={onClose}
        >
          <Icon name="trace" />
          Model evaluations
        </a>
      </nav>
      {modelEvaluations ? (
        modelReports
      ) : comparing ? (
        <ComparisonRailContext
          params={params}
          refresh={refresh}
          onClose={onClose}
        />
      ) : (
        <>
          <div className="rail-section rail-batch-heading">
            <span>Saved batches</span>
            <span>{batches.data?.total ?? "—"}</span>
          </div>
          <form
            className="rail-search"
            onSubmit={(e) => {
              e.preventDefault();
              navigate({
                batch_search: String(
                  new FormData(e.currentTarget).get("batch_search") || "",
                ),
                batch_offset: "",
              });
            }}
          >
            <Icon name="search" />
            <input
              type="search"
              name="batch_search"
              aria-label="Search batches"
              placeholder="Search batches…"
              defaultValue={params.get("batch_search") || ""}
              autoComplete="off"
            />
            <button type="submit" className="sr-only">
              Search batches
            </button>
          </form>
          <nav className="batch-list" aria-label="Saved Batches">
            {batches.loading && !batches.data ? (
              <Loading label="Loading batches…" />
            ) : batches.error && !batches.data ? (
              <ErrorPanel
                error={batches.error}
                retry={() => {
                  invalidate();
                  setPoll((n) => n + 1);
                }}
              />
            ) : (
              batches.data?.items.map((batch) => {
                const p = new URLSearchParams({
                  batch: batch.source_relative_path,
                  view: "tasks",
                });
                for (const [key, value] of params)
                  if (
                    key.endsWith("_limit") ||
                    key.startsWith("batch_") ||
                    ["baseline", "candidate"].includes(key)
                  )
                    p.set(key, value);
                return (
                  <a
                    key={batch.source_relative_path}
                    href={"#" + p}
                    aria-current={
                      params.get("batch") === batch.source_relative_path
                        ? "page"
                        : undefined
                    }
                    className={
                      "batch-item " +
                      (params.get("batch") === batch.source_relative_path
                        ? "active"
                        : "")
                    }
                    onClick={onClose}
                  >
                    <span className="batch-name" title={nameOf(batch)}>
                      {nameOf(batch)}
                    </span>
                    <small>
                      {batch.started_at
                        ? new Date(batch.started_at).toLocaleDateString()
                        : "Unknown date"}
                      <span className="batch-pass">
                        {percent(batch.pass_rate)}
                      </span>
                    </small>
                  </a>
                );
              })
            )}
            {batches.data?.total === 0 && (
              <p className="rail-empty">
                No saved batches. Adjust the search or choose a report source.
              </p>
            )}
          </nav>
          <Pager compact data={batches.data} prefix="batch" unit="Batches" />
        </>
      )}
      <div className="rail-footer">
        <span className="local-indicator" />
        Local reports<span>Read-only · saved evidence</span>
      </div>
    </aside>
  );
}
function Analytics({
  params,
  summary,
  refresh,
  apply,
}: {
  params: URLSearchParams;
  summary: BatchSummary;
  refresh: number;
  apply: Navigate;
}) {
  const scoring = params.get("view") === "scoring",
    data = useQuery(
      "analysis",
      {
        batch: params.get("batch"),
        section: scoring ? "scoring" : "overview",
        ...(scoring ? pageState(params, "scoring") : {}),
      },
      refresh,
    );
  if (data.loading || (!data.data && !data.error)) return <Loading />;
  if (data.error) return <ErrorPanel error={data.error} />;
  return scoring ? (
    <section className="table-card analytics">
      <header className="analytics-heading">
        <h2>Recorded Graders</h2>
        <p>Full Batch · counts are grouped by exact Grader ID</p>
      </header>
      <div className="results-scroll">
        <table className="scoring-table">
          <thead>
            <tr>
              {[
                "Grader",
                "Passed",
                "Failed",
                "Unknown",
                "Error",
                "Cancelled",
                "Not present",
                "Coverage",
              ].map((t) => (
                <th key={t} scope="col">
                  {t}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.data!.items.map((g) => (
              <tr key={g.grader_id}>
                <td>{g.grader_id}</td>
                {[
                  "passed",
                  "failed",
                  "unknown",
                  "error",
                  "cancelled",
                  "not_present",
                ].map((status) => (
                  <td key={status}>
                    <button
                      className="count-link"
                      onClick={() =>
                        apply({
                          view: "tasks",
                          grader_id: g.grader_id,
                          grader_status: status,
                        })
                      }
                    >
                      {g.counts[status] || 0}
                    </button>
                  </td>
                ))}
                <td className="numeric">
                  {g.recorded_count}/{g.total_trials}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!data.data!.items.length && (
          <div className="empty-state">
            <h3>No recorded Grader results</h3>
            <p>Missing results do not prove which Graders were configured.</p>
          </div>
        )}
      </div>
      <Pager data={data.data} prefix="scoring" unit="Graders" />
    </section>
  ) : (
    <section className="overview">
      <div className="analytics-heading">
        <h2>Batch health</h2>
        <p>
          Execution facts, assessment processing and evaluation conclusions are
          independent.
        </p>
      </div>
      <div className="health-grid">
        {["evaluation", "execution", "assessment"].map((axis) => {
          const counts =
              data.data![axis as "evaluation" | "execution" | "assessment"] ||
              summary[axis as "evaluation" | "execution" | "assessment"] ||
              {},
            total = Object.values(counts).reduce((a, b) => a + b, 0);
          return (
            <section key={axis} className="health-card">
              <h3>
                {
                  (
                    {
                      evaluation: "Evaluation result",
                      execution: "Execution",
                      assessment: "Assessment",
                    } as Record<string, string>
                  )[axis]
                }
              </h3>
              <div
                className="distribution-bar"
                aria-label={axis + " distribution"}
              >
                {Object.entries(counts)
                  .filter(([, n]) => n)
                  .map(([status, n]) => (
                    <span
                      key={status}
                      className={
                        "distribution-segment " +
                        (["passed", "completed"].includes(status)
                          ? "success"
                          : ["failed", "error"].includes(status)
                            ? "danger"
                            : "neutral")
                      }
                      style={{ width: (n / total) * 100 + "%" }}
                    />
                  ))}
              </div>
              {Object.entries(counts).map(([status, n]) => (
                <div key={status} className="distribution-label">
                  <Badge value={status} />
                  <span className="numeric">{n}</span>
                </div>
              ))}
            </section>
          );
        })}
      </div>
      <section className="failure-ranking">
        <h3>Tasks with the most failed evaluations</h3>
        {data.data!.top_failed_tasks?.length ? (
          data.data!.top_failed_tasks.map((task) => (
            <button
              key={task.task_id}
              onClick={() =>
                apply({
                  view: "tasks",
                  task: task.task_id,
                  evaluation: "failed",
                })
              }
            >
              <span>{task.task_name || task.task_id}</span>
              <span className="failure-count">
                {task.failed} failed
                <Icon name="chevron" />
              </span>
            </button>
          ))
        ) : (
          <p>No failed evaluations recorded.</p>
        )}
      </section>
      <details className="experiment-details">
        <summary>Experiment identity</summary>
        <pre>{JSON.stringify(summary.experiment, null, 2)}</pre>
      </details>
    </section>
  );
}
function App() {
  const params = useLocation(),
    batch = params.get("batch"),
    comparing = params.get("workspace") === "comparison",
    modelEvaluations = params.get("workspace") === "model-evals",
    [layout, setLayoutState] = useState(initialLayout),
    [refresh, setRefresh] = useState(0),
    [rail, setRail] = useState(false),
    [narrow, setNarrow] = useState(
      () => matchMedia("(max-width: 900px)").matches,
    ),
    [collapsed, setCollapsed] = useState(() => {
      try {
        return (
          localStorage.getItem("xeval.report.sidebar.collapsed") === "true"
        );
      } catch {
        return false;
      }
    }),
    [selected, setSelected] = useState<SelectedTrial[]>([]);
  const main = useRef<HTMLElement>(null),
    lastSummary = useRef<{ batch: string | null; data: BatchSummary } | null>(
      null,
    );
  const modelCatalog = useQuery("model-evals", {}, refresh, modelEvaluations);
  const modelEntries = modelCatalog.data?.items || [];
  const modelSelection = params.get("model_report");
  const modelReport = modelSelection
    ? modelEntries.find((entry) => entry.report === modelSelection)
    : modelEntries[0];
  const graderIds = [...new Set(layout.graders.map((g) => g.grader_id))];
  const query = useQuery(
    "report",
    { batch, projection: "compact", grader_columns: JSON.stringify(graderIds) },
    refresh,
    !!batch && !comparing && !modelEvaluations,
  );
  if (query.data) lastSummary.current = { batch, data: query.data };
  const summary =
    query.data ||
    (lastSummary.current?.batch === batch ? lastSummary.current.data : null);
  useEffect(() => {
    setSelected([]);
    setRail(false);
  }, [batch]);
  useEffect(() => {
    const mobile = matchMedia("(max-width: 900px)");
    const change = (event: MediaQueryListEvent) => {
      setNarrow(event.matches);
      if (!event.matches) setRail(false);
    };
    mobile.addEventListener("change", change);
    return () => mobile.removeEventListener("change", change);
  }, []);
  useEffect(() => {
    if (rail)
      (
        document.querySelector<HTMLInputElement>(".rail-search input") ||
        document.querySelector<HTMLAnchorElement>(
          ".rail-workspaces a[aria-current='page']",
        )
      )?.focus();
  }, [rail]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" && rail) {
        setRail(false);
        requestAnimationFrame(() =>
          document.querySelector<HTMLButtonElement>(".rail-toggle")?.focus(),
        );
      }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [rail]);
  const sidebarVisible = narrow ? rail : !collapsed;
  const toggleSidebar = () => {
    if (narrow) {
      setRail(!rail);
      if (rail)
        requestAnimationFrame(() =>
          document.querySelector<HTMLButtonElement>(".rail-toggle")?.focus(),
        );
      return;
    }
    const next = !collapsed;
    setCollapsed(next);
    requestAnimationFrame(() =>
      document.querySelector<HTMLButtonElement>(".rail-toggle")?.focus(),
    );
    try {
      localStorage.setItem("xeval.report.sidebar.collapsed", String(next));
    } catch {
      /* Keep the in-memory preference when storage is unavailable. */
    }
  };
  const setLayout = (next: Layout) => {
    const value = validateLayout(next);
    setLayoutState(value);
    try {
      localStorage.setItem("xeval.report.grid.v2", JSON.stringify(value));
    } catch {
      /* Retain in-memory preferences when browser storage is unavailable. */
    }
  };
  const apply: Navigate = (change) => {
    setSelected([]);
    navigate(filterChange(params, change));
  };
  const inspect = (trial: string, tab = "diagnosis", focus = "") =>
    navigate({
      trial,
      tab,
      focus,
      reference: "",
      event_offset: "",
      evidence_offset: "",
    });
  const reload = () => {
    invalidate();
    clearSavedContent();
    setRefresh((n) => n + 1);
  };
  const sidebarToggle = (
    <IconButton
      className="rail-toggle icon-button"
      label={sidebarVisible ? "Collapse batch sidebar" : "Expand batch sidebar"}
      icon="panel"
      aria-expanded={sidebarVisible}
      aria-controls="batch-navigation"
      onClick={toggleSidebar}
    />
  );
  return (
    <>
      <a
        href="#report-main"
        className="skip-link"
        onClick={(e) => {
          e.preventDefault();
          setRail(false);
          requestAnimationFrame(() => main.current?.focus());
        }}
      >
        Skip to report details
      </a>
      {sidebarVisible && sidebarToggle}
      <BatchRail
        params={params}
        refresh={refresh}
        visible={sidebarVisible}
        onClose={() => setRail(false)}
        modelReports={
          <ModelReportList
            params={params}
            entries={modelEntries}
            selected={modelReport?.report}
            loading={modelCatalog.loading}
            error={modelCatalog.error}
            reload={reload}
            onClose={() => setRail(false)}
          />
        }
      />
      {rail && (
        <button
          className="rail-backdrop"
          aria-label="Dismiss batch list"
          onClick={() => setRail(false)}
        />
      )}
      <main
        id="report-main"
        className={collapsed ? "rail-collapsed" : ""}
        ref={main}
        tabIndex={-1}
        inert={narrow && rail}
      >
        <header className="page-header">
          <div>
            <div className="breadcrumb">
              {!sidebarVisible && sidebarToggle}
              <span>Evaluations</span>
              <Icon name="chevron" size={12} />
              <span>
                {modelEvaluations
                  ? "Model evaluations"
                  : comparing
                    ? "Batch comparison"
                    : "Batch details"}
              </span>
            </div>
            <h1>
              {modelEvaluations
                ? modelReport?.task_id || "Model evaluations"
                : comparing
                  ? "Batch comparison"
                  : summary
                    ? nameOf(summary)
                    : "Evaluation reports"}
            </h1>
            {summary && !comparing && !modelEvaluations && (
              <p className="batch-meta">
                <span translate="no">{summary.batch_id}</span>
                <span>
                  {summary.started_at
                    ? new Date(summary.started_at).toLocaleString()
                    : "Unknown date"}
                </span>
                <span>
                  {summary.operation === "regrade" ? "Regrade" : "Evaluation"}
                </span>
              </p>
            )}
          </div>
          <div className="report-header-actions">
            {modelEvaluations
              ? modelReport && (
                  <a
                    className="icon-button"
                    aria-label="Download Excel"
                    title="Download Excel"
                    href={
                      "/api/model-eval.xlsx?" +
                      new URLSearchParams({ report: modelReport.report })
                    }
                  >
                    <Icon name="download" />
                  </a>
                )
              : !comparing &&
                batch &&
                summary && (
                  <a
                    className="icon-button"
                    aria-label="Download Excel"
                    title="Download Excel"
                    href={"/api/report.xlsx?" + new URLSearchParams({ batch })}
                  >
                    <Icon name="download" />
                  </a>
                )}
            <Button
              icon="refresh"
              onClick={reload}
              disabled={!modelEvaluations && query.loading && !!batch}
            >
              Refresh
            </Button>
          </div>
        </header>
        {modelEvaluations ? (
          modelCatalog.loading ? (
            <Loading label="Loading model evaluations…" />
          ) : modelCatalog.error ? (
            <ErrorPanel error={modelCatalog.error} retry={reload} />
          ) : modelReport ? (
            <ModelEvaluations
              params={params}
              reportId={modelReport.report}
              refresh={refresh}
              reload={reload}
            />
          ) : (
            <section className="welcome">
              <h2>
                {modelEntries.length
                  ? "Choose a model evaluation"
                  : "No saved model evaluations"}
              </h2>
              {!modelEntries.length && (
                <p>
                  Save a model-eval JSON report to the report source and
                  refresh.
                </p>
              )}
            </section>
          )
        ) : comparing ? (
          <BatchComparison params={params} refresh={refresh} />
        ) : !batch ? (
          <section className="welcome">
            <Icon name="trace" size={28} />
            <h2>Choose an evaluation Batch</h2>
            <p>
              Review Tasks, inspect individual Trials and follow findings to the
              recorded evidence.
            </p>
            <Button
              onClick={() => {
                if (matchMedia("(max-width: 900px)").matches) setRail(true);
                else {
                  setCollapsed(false);
                  try {
                    localStorage.setItem(
                      "xeval.report.sidebar.collapsed",
                      "false",
                    );
                  } catch {
                    /* Retain in-memory state. */
                  }
                  requestAnimationFrame(() =>
                    document
                      .querySelector<HTMLInputElement>(".rail-search input")
                      ?.focus(),
                  );
                }
              }}
            >
              Browse batches
            </Button>
          </section>
        ) : query.error ? (
          <ErrorPanel error={query.error} retry={reload} />
        ) : !summary ? (
          <Loading label="Loading Batch…" />
        ) : (
          <>
            <section className="kpi-grid" aria-label="Full Batch metrics">
              <ReportMetric
                label="Pass rate"
                value={percent(summary.pass_rate)}
                detail={`${summary.passed} / ${summary.started} started Trials`}
                onClick={() => apply({ view: "tasks", evaluation: "passed" })}
              />
              <ReportMetric
                label="Tasks"
                value={summary.task_count}
                detail="Full Batch scope"
              />
              <ReportMetric
                label="Trials"
                value={summary.started}
                detail={`${summary.planned} planned`}
              />
              <ReportMetric
                failed
                label="Failed Trials"
                value={summary.evaluation?.failed || 0}
                detail="Evaluation result"
                onClick={() => apply({ view: "tasks", evaluation: "failed" })}
              />
            </section>
            <div className="batch-health">
              <span>Full Batch</span>
              <button
                onClick={() => apply({ view: "tasks", execution: "error" })}
              >
                Execution errors <span>{summary.execution?.error || 0}</span>
              </button>
              <button
                onClick={() => apply({ view: "tasks", assessment: "error" })}
              >
                Assessment errors <span>{summary.assessment?.error || 0}</span>
              </button>
            </div>
            <nav className="workspace-tabs" aria-label="Batch views">
              {Object.entries(VIEWS).map(([view, label]) => {
                const p = new URLSearchParams(params);
                p.set("view", view);
                p.delete("trial");
                p.delete("compare");
                return (
                  <a
                    key={view}
                    href={"#" + p}
                    aria-current={
                      params.get("view") === view ? "page" : undefined
                    }
                    onClick={() => {
                      if (view === "reliability")
                        setLayout({
                          ...layout,
                          visibility: {
                            ...layout.visibility,
                            pass_at_k: true,
                            pass_pow_k: true,
                          },
                        });
                    }}
                  >
                    {label}
                  </a>
                );
              })}
            </nav>
            {params.get("compare") ? (
              <section className="comparison-view">
                <Button
                  icon="left"
                  onClick={() => navigate({ compare: "", trial: "" })}
                >
                  Back to results
                </Button>
                <h2>Compare Trials</h2>
                <p>Same Task · recorded outputs, scoring and performance</p>
                <SavedContent params={params} compare />
              </section>
            ) : ["overview", "scoring"].includes(params.get("view") || "") ? (
              <Analytics
                params={params}
                summary={summary}
                refresh={refresh}
                apply={apply}
              />
            ) : (
              <ResultsTable
                key={batch}
                params={params}
                summary={summary}
                layout={layout}
                setLayout={setLayout}
                refresh={refresh}
                inspect={inspect}
                selected={selected}
                setSelected={setSelected}
              />
            )}
            <footer className="page-footer">
              <span>xeval</span>
              <span>Saved facts · original evidence · selected assessment</span>
            </footer>
            {params.get("trial") && (
              <TrialDrawer
                key={batch}
                params={params}
                summary={summary}
                refresh={refresh}
              />
            )}
          </>
        )}
      </main>
    </>
  );
}
const container = document.getElementById("report-app");
if (!container) throw new Error("Report application root not found.");
createRoot(container).render(<App />);
