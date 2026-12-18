import { renderSavedContent, compareTrials } from "./saved-content";
import type { BatchSummary, TrialContent } from "./types";
import { findingsOf } from "./diagnosis";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, navigate, useQuery } from "./data";
import { filterQuery, pageState, sessionUrl, tokens } from "./state";
import { Badge, Button, ErrorPanel, Icon, IconButton, Loading } from "./ui";
const SECTIONS = {
  diagnosis: "Diagnosis",
  events: "Trace",
  conversation: "Input & output",
  grades: "Scoring",
  evidence: "Evidence",
};
export function SavedContent({
  params,
  compare = false,
}: {
  params: URLSearchParams;
  compare?: boolean;
}) {
  const root = useRef<HTMLDivElement>(null),
    [error, setError] = useState<unknown>(null),
    [retry, setRetry] = useState(0);
  const key = params.toString();
  useEffect(() => {
    let current = true;
    setError(null);
    root.current?.replaceChildren();
    const p = document.createElement("p");
    p.textContent = compare ? "Loading comparison…" : "Loading saved content…";
    p.setAttribute("role", "status");
    root.current?.append(p);
    const context = {
      params: new URLSearchParams(key),
      api,
      navigate,
      isCurrent: () => current,
    };
    Promise.resolve(
      compare ? compareTrials(context) : renderSavedContent(context),
    ).then(
      (node) => {
        if (current && node) root.current?.replaceChildren(node);
      },
      (error) => {
        if (current) setError(error);
      },
    );
    return () => {
      current = false;
    };
  }, [key, compare, retry]);
  return (
    <>
      {error && (
        <ErrorPanel error={error} retry={() => setRetry((n) => n + 1)} />
      )}
      <div className="saved-content" ref={root} />
    </>
  );
}
function TraceContext({
  batch,
  trial,
  reference,
  openTrace,
}: {
  batch: string | null;
  trial: string | null;
  reference?: string;
  openTrace: (tab: string, reference: string) => void;
}) {
  const records = useQuery(
      "records",
      { batch, trial, kind: "events", reference, limit: 5 },
      0,
      !!reference,
    ),
    [line, setLine] = useState<number | null>(null);
  if (!reference)
    return (
      <div className="unlinked-evidence">
        <Icon name="trace" />
        <div>
          <h4>No event reference recorded</h4>
          <p>
            This finding cannot identify a specific execution step. Inspect the
            captured trace without assuming a cause.
          </p>
          <Button onClick={() => openTrace("events", "")}>
            Review full trace
          </Button>
        </div>
      </div>
    );
  if (records.loading || (!records.data && !records.error))
    return <Loading label="Loading linked execution context…" />;
  if (records.error) return <ErrorPanel error={records.error} />;
  const selected =
    records.data!.items.find((r) => r.line === line) ||
    records.data!.items.find((r) => r.line === records.data!.selected_line) ||
    records.data!.items[0];
  return (
    <>
      <div className="trace-context">
        <nav aria-label="Referenced execution context">
          {records.data!.items.map((r) => (
            <button
              key={r.line}
              type="button"
              className={selected?.line === r.line ? "active" : ""}
              onClick={() => setLine(r.line)}
            >
              <span className="event-kind">
                {r.error
                  ? "Invalid record"
                  : (r.data?.kind || "Event").replaceAll("_", " ")}
              </span>
              <small>
                #{r.line}
                {r.data?.tool_name ? " · " + r.data.tool_name : ""}
              </small>
            </button>
          ))}
        </nav>
        <div className="trace-inspection">
          {selected ? (
            <>
              <div className="trace-inspection-title">
                <h4>
                  {selected.data?.tool_name ||
                    selected.data?.kind?.replaceAll("_", " ") ||
                    "Captured record"}
                </h4>
                <span>Line {selected.line}</span>
              </div>
              {selected.error ? (
                <p className="inline-error">{selected.error}</p>
              ) : (
                <>
                  {selected.data?.turn_index && (
                    <p className="muted">
                      Turn {selected.data.turn_index} ·{" "}
                      {selected.data.scope || "Unknown scope"}
                    </p>
                  )}
                  {(["input", "output"] as const).map(
                    (key) =>
                      selected.data?.[key] !== undefined &&
                      selected.data?.[key] !== null && (
                        <section key={key}>
                          <h5>
                            {key === "input"
                              ? "Input"
                              : selected.data?.kind === "tool_result"
                                ? "Tool result"
                                : "Output"}
                          </h5>
                          <pre>
                            {typeof selected.data[key] === "string"
                              ? selected.data[key]
                              : JSON.stringify(selected.data[key], null, 2)}
                          </pre>
                        </section>
                      ),
                  )}
                </>
              )}
            </>
          ) : (
            <p>No semantic event is available for this reference.</p>
          )}
        </div>
      </div>
      <div className="evidence-actions">
        <Button icon="trace" onClick={() => openTrace("events", reference)}>
          View in trace
        </Button>
        <Button
          icon="external"
          onClick={() => openTrace("evidence", reference)}
        >
          Open source evidence
        </Button>
      </div>
      <p className="scope-help">
        Only captured records are shown. An evidence reference is a source link,
        not an inferred root cause.
      </p>
    </>
  );
}
function Diagnosis({
  params,
  content,
}: {
  params: URLSearchParams;
  content: TrialContent;
}) {
  const full = useQuery("trial", {
      batch: params.get("batch"),
      trial: params.get("trial"),
    }),
    data = full.data || content,
    findings = findingsOf(data),
    [active, setActive] = useState<string | null>(null),
    [reference, setReference] = useState<string | null>(null);
  const item = findings.find((f) => f.key === active) || findings[0],
    source =
      reference && item?.references.includes(reference)
        ? reference
        : item?.references[0];
  const status = content.result?.evaluation_status;
  const openTrace = (tab: string, ref: string) =>
    navigate({
      tab,
      reference: ref,
      event_offset: "",
      evidence_offset: "",
      event_kind: "",
      turn_index: "",
      evidence_id: "",
    });
  return (
    <div className="diagnosis">
      <section
        className={
          "diagnosis-summary " +
          (status === "failed"
            ? "failed"
            : status === "passed"
              ? "passed"
              : "unknown")
        }
      >
        <Icon name={status === "passed" ? "check" : "warning"} size={20} />
        <div>
          <h3>
            {status === "failed"
              ? "Review the failed assessment"
              : status === "passed"
                ? "This Trial passed its selected assessment"
                : "Review incomplete or uncertain results"}
          </h3>
          <p>
            {status === "failed"
              ? "Start with the recorded findings, then inspect the linked execution evidence."
              : status === "passed"
                ? "Inspect the trace and scoring to understand the successful execution."
                : "Execution, assessment processing and evaluation conclusions are independent."}
          </p>
        </div>
      </section>
      {full.loading ? (
        <Loading label="Loading recorded findings…" />
      ) : (
        <>
          {full.error && (
            <p className="local-warning">
              Full scoring definitions are unavailable. Showing saved summary
              facts; available content and trace can still be inspected.
            </p>
          )}
          <div className="section-heading">
            <h3>Recorded findings</h3>
            <span>{findings.length} to review</span>
          </div>
          {findings.length ? (
            <div className="findings-list">
              {findings.map((f) => (
                <button
                  key={f.key}
                  type="button"
                  className={"finding " + (item?.key === f.key ? "active" : "")}
                  onClick={() => {
                    setActive(f.key);
                    setReference(null);
                  }}
                >
                  <div className="finding-label">
                    <span>{f.grader}</span>
                    <Badge value={f.status} />
                  </div>
                  <h4>{f.title}</h4>
                  <p>
                    {typeof f.reason === "string"
                      ? f.reason
                      : JSON.stringify(f.reason)}
                  </p>
                  {f.issue && (
                    <small>
                      Assessment issue: {f.issue.replaceAll("_", " ")}
                    </small>
                  )}
                  <small>
                    {f.references.length
                      ? `${f.references.length} evidence reference${f.references.length === 1 ? "" : "s"}`
                      : "No event reference recorded"}
                  </small>
                </button>
              ))}
            </div>
          ) : (
            <div className="empty-findings">
              <Icon name={status === "passed" ? "check" : "warning"} />
              <p>
                {status === "passed"
                  ? "No failing Grader results recorded."
                  : "No detailed finding was recorded for this assessment."}
              </p>
              <Button onClick={() => openTrace("events", "")}>
                Inspect execution trace
              </Button>
            </div>
          )}
          <div className="section-heading">
            <h3>Execution context</h3>
            {item && <span>{item.grader}</span>}
          </div>
          {item?.references.length > 1 && (
            <div className="reference-options">
              {item.references.map((id) => (
                <button
                  key={id}
                  type="button"
                  className={source === id ? "active" : ""}
                  onClick={() => setReference(id)}
                >
                  {id}
                </button>
              ))}
            </div>
          )}
          <TraceContext
            key={source || params.get("trial")}
            batch={params.get("batch")}
            trial={params.get("trial")}
            reference={source}
            openTrace={openTrace}
          />
        </>
      )}
    </div>
  );
}
export function TrialDrawer({
  params,
  summary,
  refresh,
}: {
  params: URLSearchParams;
  summary: BatchSummary;
  refresh: number;
}) {
  const dialog = useRef<HTMLDialogElement>(null),
    origin = useRef<HTMLElement | null>(null),
    lastId = useRef(params.get("trial")),
    [wide, setWide] = useState(false);
  lastId.current = params.get("trial");
  const content = useQuery(
    "trial",
    {
      batch: params.get("batch"),
      trial: params.get("trial"),
      projection: "content",
    },
    refresh,
  );
  const nav = useQuery(
    "trial-navigation",
    {
      batch: params.get("batch"),
      trial: params.get("trial"),
      mode: params.get("view") === "trials" ? "trials" : "tasks",
      ...filterQuery(params),
      task_limit: pageState(params, "task").limit,
      trial_limit: pageState(params, "trial").limit,
      child_limit: pageState(params, "child").limit,
    },
    refresh,
  );
  useLayoutEffect(() => {
    origin.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    dialog.current?.showModal();
    dialog.current?.querySelector<HTMLElement>("#trial-title")?.focus();
    return () => {
      dialog.current?.close();
      requestAnimationFrame(() => {
        const target =
          Array.from(
            document.querySelectorAll<HTMLElement>("[data-trial-trigger]"),
          ).find((e) => e.dataset.trialTrigger === lastId.current) ||
          (origin.current?.isConnected ? origin.current : null) ||
          document.querySelector("main");
        target?.focus();
      });
    };
  }, []);
  const close = () =>
    navigate({
      trial: "",
      reference: "",
      event_offset: "",
      evidence_offset: "",
    });
  const section = Object.hasOwn(SECTIONS, params.get("tab") || "")
      ? params.get("tab")!
      : "diagnosis",
    result = content.data?.result,
    session = sessionUrl(summary.session_url_template, result?.session_id);
  const adjacent = (direction: "previous" | "next") => {
    const id = nav.data?.[`${direction}_trial_id`],
      position = nav.data?.[`${direction}_location`];
    if (id)
      navigate({
        trial: id,
        expanded: position?.task_id || "",
        task_offset: position?.task_offset,
        trial_offset: position?.trial_offset,
        child_offset: position?.child_offset,
        reference: "",
        event_offset: "",
        evidence_offset: "",
      });
  };
  return (
    <dialog
      ref={dialog}
      className={"trial-drawer " + (wide ? "wide" : "")}
      aria-labelledby="trial-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <header className="drawer-header">
        <div className="drawer-title-row">
          <h2 id="trial-title" tabIndex={-1}>
            {result ? `Trial #${result.iteration}` : "Trial detail"}
          </h2>
          <div className="drawer-controls">
            <IconButton
              label="Previous matching Trial"
              icon="left"
              disabled={!nav.data?.previous_trial_id}
              onClick={() => adjacent("previous")}
            />
            <IconButton
              label="Next matching Trial"
              icon="chevron"
              disabled={!nav.data?.next_trial_id}
              onClick={() => adjacent("next")}
            />
            <IconButton
              label={wide ? "Reduce drawer width" : "Expand drawer"}
              icon="panel"
              onClick={() => setWide(!wide)}
            />
            <IconButton
              label="Close Trial details"
              icon="close"
              onClick={close}
            />
          </div>
        </div>
        <div className="drawer-identity">
          <span>
            {result?.task_name || result?.task_id || params.get("trial")}
          </span>
          {session && (
            <a href={session} target="_blank" rel="noopener noreferrer">
              Open session <Icon name="external" size={14} />
            </a>
          )}
        </div>
        {result && (
          <div className="drawer-statuses">
            <Badge
              value={result.evaluation_status}
              label={"Result: " + result.evaluation_status.replaceAll("_", " ")}
            />
            <span>
              Execution <Badge value={result.execution_status} />
            </span>
            <span>
              Assessment <Badge value={result.assessment_status} />
            </span>
            <span className="drawer-stat">
              Duration{" "}
              <b>
                {typeof result.duration === "number"
                  ? result.duration.toFixed(2) + "s"
                  : "Unknown"}
              </b>
            </span>
            <span className="drawer-stat">
              Tokens in/out{" "}
              <b>
                {tokens(
                  result.token_usage?.input_tokens,
                  result.token_usage?.output_tokens,
                )}
              </b>
            </span>
            <span className="drawer-stat">
              Capture{" "}
              <b>
                {result.capture_complete === true
                  ? "Complete"
                  : result.capture_complete === false
                    ? "Partial"
                    : "Unknown"}
              </b>
            </span>
          </div>
        )}
        <div className="drawer-position" role="status">
          {nav.data
            ? nav.data.selected_in_scope
              ? `${nav.data.position} of ${nav.data.total} matching Trials`
              : "Outside current filters · navigation unavailable"
            : nav.error
              ? "Trial navigation unavailable"
              : "Loading navigation…"}
        </div>
      </header>
      <nav
        className="drawer-tabs"
        role="tablist"
        aria-label="Trial detail sections"
      >
        {Object.entries(SECTIONS).map(([key, label], index) => (
          <button
            type="button"
            key={key}
            role="tab"
            id={"drawer-tab-" + key}
            aria-controls="drawer-panel"
            aria-selected={key === section}
            tabIndex={key === section ? 0 : -1}
            onClick={() => navigate({ tab: key, reference: "" })}
            onKeyDown={(e) => {
              const keys = Object.keys(SECTIONS);
              let next;
              if (e.key === "ArrowRight") next = (index + 1) % keys.length;
              else if (e.key === "ArrowLeft")
                next = (index - 1 + keys.length) % keys.length;
              else if (e.key === "Home") next = 0;
              else if (e.key === "End") next = keys.length - 1;
              if (next !== undefined) {
                e.preventDefault();
                e.currentTarget.parentElement
                  ?.querySelectorAll("button")
                  [next].focus();
                navigate({ tab: keys[next], reference: "" });
              }
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      <div
        className="drawer-scroll"
        id="drawer-panel"
        role="tabpanel"
        aria-labelledby={"drawer-tab-" + section}
        tabIndex={0}
      >
        {content.loading || (!result && !content.error) ? (
          <Loading label="Loading Trial…" />
        ) : content.error ? (
          <ErrorPanel error={content.error} retry={() => location.reload()} />
        ) : (
          <>
            {section === "diagnosis" ? (
              <Diagnosis
                key={params.get("trial")}
                params={params}
                content={content.data!}
              />
            ) : (
              <SavedContent params={params} />
            )}
          </>
        )}
      </div>
    </dialog>
  );
}
