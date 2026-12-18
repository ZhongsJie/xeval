import type { CSSProperties } from "react";
import type { Inspect, Preview, ResultRow, TrialRow } from "./types";
import { createPortal } from "react-dom";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "./data";
import { filterQuery, sessionUrl } from "./state";
import {
  Badge,
  Button,
  ErrorPanel,
  Icon,
  IconButton,
  Loading,
  Pager,
} from "./ui";
export function ContentPreview({
  row,
  kind,
  params,
  sessionTemplate,
  onSelect,
  onInspect,
}: {
  row: ResultRow;
  kind: "input" | "output" | "session";
  params: URLSearchParams;
  sessionTemplate?: string | null;
  onSelect?: (preview: Preview | undefined) => void;
  onInspect: Inspect;
}) {
  const [open, setOpen] = useState(false),
    [pinned, setPinned] = useState(false),
    [position, setPosition] = useState<CSSProperties>({}),
    [offset, setOffset] = useState(0),
    [selected, setSelected] = useState<Pick<
      TrialRow,
      "trial_id" | "iteration" | "session_id"
    > | null>(null);
  const trigger = useRef<HTMLButtonElement>(null),
    panel = useRef<HTMLElement>(null),
    timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined),
    restoringFocus = useRef(false);
  const task = row.kind === "task",
    preview = row.preview;
  const cancelClose = () => clearTimeout(timer.current);
  const close = () => {
    cancelClose();
    setOpen(false);
    if (pinned) {
      restoringFocus.current = true;
      trigger.current?.focus();
      restoringFocus.current = false;
    }
    setPinned(false);
  };
  const show = (pin = false) => {
    cancelClose();
    if (!trigger.current) return;
    setSelected(
      preview?.trial_id
        ? {
            trial_id: preview.trial_id,
            iteration: preview.iteration ?? 0,
            session_id: preview.session_id,
          }
        : row.kind === "trial"
          ? row
          : null,
    );
    setOpen(true);
    if (pin) setPinned(true);
  };
  useLayoutEffect(() => {
    if (!open || !trigger.current || !panel.current) return;
    const anchor = trigger.current,
      popover = panel.current;
    const updatePosition = () => {
      const rect = anchor.getBoundingClientRect(),
        width = Math.min(540, innerWidth - 24),
        limit = Math.min(460, innerHeight * 0.65),
        below = Math.max(0, innerHeight - rect.bottom - 20),
        above = Math.max(0, rect.top - 20);
      // Measure at the current viewport width before choosing the nearest side.
      popover.style.width = `${width}px`;
      popover.style.maxHeight = `${limit}px`;
      const height = popover.getBoundingClientRect().height,
        placeBelow = height <= below || below >= above,
        maxHeight = Math.min(limit, placeBelow ? below : above),
        visibleHeight = Math.min(height, maxHeight);
      popover.style.maxHeight = `${maxHeight}px`;
      setPosition({
        left: Math.max(12, Math.min(rect.left, innerWidth - width - 12)),
        top: placeBelow ? rect.bottom + 8 : rect.top - visibleHeight - 8,
        width,
        maxHeight,
      });
    };
    updatePosition();
    const observer = new ResizeObserver(updatePosition);
    observer.observe(popover);
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (
        !panel.current?.contains(e.target as Node) &&
        !trigger.current?.contains(e.target as Node)
      )
        close();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", key, true);
    if (pinned) panel.current?.focus();
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", key, true);
    };
  }, [open, pinned]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const trials = useQuery(
    "trials",
    {
      batch: params.get("batch"),
      projection: "compact",
      ...filterQuery(params),
      task_id: row.task_id,
      offset,
      limit: 20,
      include_previews: "true",
    },
    0,
    open && task,
  );
  const chosen = selected || trials.data?.items?.[0];
  const content = useQuery(
    "trial",
    {
      batch: params.get("batch"),
      trial: chosen?.trial_id,
      projection: "content",
    },
    0,
    open && kind !== "session" && !!chosen?.trial_id,
  );
  const configuredInput = useQuery(
    "task-input",
    { batch: params.get("batch"), task_id: row.task_id },
    0,
    open && task && kind === "input" && !chosen?.trial_id,
  );
  const full = content.data || configuredInput.data;
  let text = kind === "input" ? preview?.input : preview?.output;
  if (full)
    text =
      kind === "input"
        ? full.task?.input?.turns
            ?.map((t) =>
              typeof t.prompt === "string"
                ? t.prompt
                : JSON.stringify(t.prompt),
            )
            .join("\n\n")
        : content.data?.output;
  const unavailable = full
    ? kind === "input"
      ? full.input_error
      : content.data?.output_error
    : kind === "input"
      ? preview?.input_error
      : preview?.output_error;
  const label =
    kind === "session"
      ? task
        ? `${row.kind === "task" ? (row.matching_trials ?? row.started) : 0} Trials`
        : "Session"
      : text === null || text === undefined
        ? unavailable
          ? "Unavailable"
          : row.kind === "task" && row.started === 0
            ? "No Trials"
            : "Unknown"
        : text === ""
          ? "Empty " + kind
          : kind === "input"
            ? text.replace(/^Turn [0-9]+ user input: */, "") || "Empty input"
            : text;
  const choose = (trial: TrialRow) => {
    setSelected(trial);
    onSelect?.(trial.preview);
  };
  return (
    <>
      <button
        ref={trigger}
        type="button"
        className={
          "preview-trigger " + (kind === "session" ? "session-trigger" : "")
        }
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={
          kind === "session"
            ? `Sessions for ${row.task_name || row.task_id}${task ? "" : ", Trial #" + row.iteration}`
            : `Preview ${kind} for ${row.task_name || row.task_id}${task ? "" : ", Trial #" + row.iteration}`
        }
        onMouseEnter={() => show()}
        onMouseLeave={() => {
          if (!pinned) timer.current = setTimeout(() => setOpen(false), 180);
        }}
        onFocus={() => {
          if (!restoringFocus.current) show();
        }}
        onClick={() => show(true)}
      >
        {kind === "session" ? (
          <Icon name="external" />
        ) : kind === "output" && preview?.iteration != null ? (
          <span className="trial-marker">T{preview.iteration}</span>
        ) : null}
        <span className="truncate">{label}</span>
        {kind === "session" && <Icon name="down" size={12} />}
      </button>
      {open &&
        createPortal(
          <section
            ref={panel}
            tabIndex={-1}
            role="dialog"
            aria-label={
              kind === "session" ? "Trial sessions" : kind + " preview"
            }
            className="content-popover"
            style={position}
            onMouseEnter={cancelClose}
            onMouseLeave={() => {
              if (!pinned)
                timer.current = setTimeout(() => setOpen(false), 180);
            }}
          >
            <header>
              <div>
                <span className="preview-title">
                  {kind === "session"
                    ? "Sessions"
                    : kind === "input"
                      ? "Configured input"
                      : "Final output"}
                </span>
                <small>{row.task_name || row.task_id}</small>
              </div>
              <IconButton label="Close preview" icon="close" onClick={close} />
            </header>
            {task && trials.loading ? (
              <Loading label="Loading Trials…" />
            ) : task && trials.error ? (
              <ErrorPanel error={trials.error} />
            ) : task && trials.data ? (
              <>
                <div className="trial-options" aria-label="Choose Trial">
                  {trials.data.items.map((t) => (
                    <button
                      type="button"
                      className={
                        chosen?.trial_id === t.trial_id ? "active" : ""
                      }
                      onClick={() => choose(t)}
                    >
                      Trial #{t.iteration}
                      <Badge value={t.evaluation_status} />
                    </button>
                  ))}
                </div>
                <Pager
                  data={trials.data}
                  unit="Trials"
                  compact
                  onPage={(next) => setOffset(next)}
                />
              </>
            ) : null}
            {kind === "session" ? (
              <div className="session-list">
                {!sessionTemplate ? (
                  <p>No Session URL template configured for this report.</p>
                ) : (
                  (task ? trials.data?.items || [] : [row]).map((t) => {
                    const href = sessionUrl(sessionTemplate, t.session_id);
                    return (
                      <div key={t.trial_id}>
                        <span>Trial #{t.iteration}</span>
                        {href ? (
                          <a
                            href={href}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            Open session <Icon name="external" size={14} />
                          </a>
                        ) : (
                          <span className="muted">No Session ID recorded</span>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            ) : (
              <>
                {(content.error || configuredInput.error) && (
                  <p className="inline-error">
                    Full content could not be loaded. Showing the saved excerpt;
                    open the Trial to retry.
                  </p>
                )}
                {content.loading || configuredInput.loading ? (
                  <Loading label="Loading full content…" />
                ) : unavailable ? (
                  <p className="inline-error">{unavailable}</p>
                ) : (
                  <pre className="preview-text">
                    {text === null || text === undefined
                      ? "No started Trial content."
                      : text === ""
                        ? "Empty " + kind
                        : text}
                  </pre>
                )}
                {chosen?.trial_id && (
                  <footer>
                    <span>
                      Trial #{chosen.iteration} · Selected saved assessment
                    </span>
                    <Button
                      onClick={() => {
                        onInspect(chosen.trial_id, "conversation", kind);
                        close();
                      }}
                    >
                      Open full Trial
                    </Button>
                  </footer>
                )}
              </>
            )}
          </section>,
          document.body,
        )}
    </>
  );
}
