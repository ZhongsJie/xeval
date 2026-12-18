import type {
  Grade,
  Page,
  PageInfo,
  QueryParams,
  SavedContentContext,
  TrialRow,
} from "./types";
interface SavedGrade extends Grade {
  score?: number | null;
  threshold?: number | null;
}
interface Rule {
  name?: string;
  [key: string]: unknown;
}
interface GraderDefinition {
  id: string;
  reference?: string;
  assertions?: Rule[];
}
interface InputTurn {
  prompt?: unknown;
}
interface SavedResult extends TrialRow {
  grades?: SavedGrade[];
  planned_turns?: number;
  capture_complete?: boolean;
  termination_reason?: string | null;
  stop_result?: string | null;
  task_fingerprint?: string;
  grader_fingerprint?: string;
  policy_version?: string;
  turns?: {
    turn_index: number;
    execution_status: string;
    duration?: number | null;
    terminal_observed?: boolean;
    error?: string | null;
  }[];
}
interface SavedTrial {
  result: SavedResult;
  grades?: SavedGrade[];
  graders?: GraderDefinition[];
  configured_turns?: InputTurn[];
  task?: { input?: { turns?: InputTurn[] }; tags?: unknown[] };
  input_error?: string;
  output?: string | null;
  output_error?: string | null;
  output_state?: string;
}
interface CapturedEvent {
  kind?: string;
  tool_name?: string;
  terminal_status?: string;
  status?: string;
  turn_index?: number;
  scope?: string;
  message_role?: string;
  source_agent?: string;
  target_agent?: string;
  call_id?: string;
  parent_call_id?: string;
  message_format?: string;
  interaction_type?: string;
  plan_steps?: string[];
  plan_statuses?: string[];
  input?: unknown;
  output?: unknown;
  token_usage?: unknown;
  evidence_id?: string;
  id?: string;
  event_id?: string;
}
interface SavedRecord {
  line: number;
  data?: CapturedEvent | null;
  error?: string | null;
}
interface SavedRecords extends Page<SavedRecord> {
  selected_line?: number;
  diagnostic_count?: number;
}
type ComparisonItem =
  | { trial: string; data: SavedTrial; error?: never }
  | { trial: string; error: Error; data?: never };
// Saved content owns only selected artifacts; React owns the shell and tabs.
const tabs = {
  conversation: "Input & output",
  grades: "Scoring",
  events: "Trace",
  evidence: "Raw evidence",
};
const eventTitles: Record<string, string> = {
  message: "Message",
  reasoning: "Recorded reasoning",
  tool_call: "Tool call",
  tool_result: "Tool result",
  handoff: "Handoff",
  interaction: "Interaction",
  error: "Error",
  end: "End",
  plan: "Plan",
};
const pending = new Map<string, Promise<unknown>>();

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: unknown,
  className?: string,
): HTMLElementTagNameMap[K] {
  const item = document.createElement(tag);
  if (text !== undefined && text !== null) item.textContent = String(text);
  if (className) item.className = className;
  return item;
}
function button(label: string, action: () => void, className = "") {
  const item = el("button", label, className);
  item.type = "button";
  item.onclick = action;
  return item;
}
function current(context: SavedContentContext) {
  return !context.isCurrent || context.isCurrent();
}
function note(message: unknown, error = false) {
  return el("p", message, error ? "detail-error notice" : "muted");
}
function json(value: unknown) {
  return el(
    "pre",
    typeof value === "string" ? value : JSON.stringify(value, null, 2),
    "text-block",
  );
}
function known(value: unknown) {
  return value !== null && value !== undefined;
}
function display(value: unknown) {
  return known(value) ? String(value) : "Unknown";
}
function seconds(value: unknown) {
  return typeof value === "number" && Number.isFinite(value)
    ? `${value.toFixed(2)}s`
    : "Unknown";
}
function badge(value?: string | null) {
  const allowed = new Set([
    "passed",
    "failed",
    "completed",
    "error",
    "cancelled",
    "skipped",
    "blocked",
    "indeterminate",
    "not_evaluated",
    "success",
    "unknown",
  ]);
  return el(
    "span",
    value || "Unknown",
    "status-badge " + (allowed.has(value || "") ? value : "unknown"),
  );
}
function request(
  context: SavedContentContext,
  route: "trial",
  values: QueryParams,
): Promise<SavedTrial>;
function request(
  context: SavedContentContext,
  route: "records",
  values: QueryParams,
): Promise<SavedRecords>;
function request(
  context: SavedContentContext,
  route: string,
  values: QueryParams,
): Promise<unknown> {
  const key =
    route +
    "?" +
    new URLSearchParams(Object.entries(values).map(([k, v]) => [k, String(v)]));
  if (!pending.has(key)) {
    const entry = Promise.resolve().then(() => context.api(route, values));
    pending.set(key, entry);
    entry.then(
      () => {
        if (pending.get(key) === entry) pending.delete(key);
      },
      () => {
        if (pending.get(key) === entry) pending.delete(key);
      },
    );
  }
  return pending.get(key)!;
}
function base(context: SavedContentContext) {
  return {
    batch: context.params.get("batch"),
    trial: context.params.get("trial"),
  };
}
function valueNumber(
  params: URLSearchParams,
  name: string,
  fallback: number,
  minimum = 0,
  maximum = Number.MAX_SAFE_INTEGER,
) {
  const value = Number(params.get(name) ?? fallback);
  return Number.isSafeInteger(value) && value >= minimum && value <= maximum
    ? value
    : fallback;
}
function clearReference(changes: QueryParams) {
  return {
    reference: "",
    event_kind: "",
    turn_index: "",
    evidence_id: "",
    ...changes,
  };
}
function jump(
  context: SavedContentContext,
  section: string,
  reference: string,
) {
  context.navigate(
    clearReference({
      tab: section,
      reference,
      event_offset: "",
      evidence_offset: "",
    }),
  );
}
function section(label: string, value: unknown, className = "") {
  const item = el("section", undefined, className);
  item.append(el("h3", label), json(value));
  return item;
}
function pageControls(
  context: SavedContentContext,
  data: PageInfo,
  scope: string,
  onPage: (offset: number, limit: number) => void,
) {
  const panel = el("div", undefined, "detail-pager");
  panel.setAttribute("aria-label", scope + " pagination");
  const label = el("label", "Rows per page ");
  const select = el("select");
  select.setAttribute("aria-label", scope + " rows per page");
  const sizes = [...new Set([10, 20, 50, 100, data.limit])].sort(
    (a, b) => a - b,
  );
  for (const size of sizes) {
    const option = el("option", size);
    option.value = String(size);
    select.append(option);
  }
  select.value = String(data.limit);
  select.onchange = () => {
    if (current(context)) onPage(0, Number(select.value));
  };
  label.append(select);
  const previous = button("Previous", () =>
    onPage(Math.max(0, data.offset - data.limit), data.limit),
  );
  const next = button("Next", () =>
    onPage(data.offset + data.limit, data.limit),
  );
  previous.setAttribute(
    "aria-label",
    "Previous " + scope.toLowerCase() + " page",
  );
  next.setAttribute("aria-label", "Next " + scope.toLowerCase() + " page");
  previous.disabled = data.offset <= 0;
  next.disabled = data.offset + data.limit >= data.total;
  const range = data.total
    ? `${data.offset + 1}–${Math.min(data.offset + data.limit, data.total)} of ${data.total} ${scope}`
    : `0 ${scope}`;
  panel.append(label, el("span", range), previous, next);
  return panel;
}
function outputBlock(data: SavedTrial) {
  if (
    data.output_state === "unavailable" ||
    data.output === null ||
    data.output === undefined
  )
    return note(data.output_error || "Observed answer unavailable.", true);
  if (data.output === "") return note("Empty observed answer");
  return json(data.output);
}
function turnsOf(data: SavedTrial) {
  return data.configured_turns ?? data.task?.input?.turns ?? null;
}
function inputBlock(data: SavedTrial) {
  const block = el("div", undefined, "configured-inputs");
  const turns = turnsOf(data);
  if (!Array.isArray(turns))
    block.append(
      note(data.input_error || "Configured input unavailable.", true),
    );
  else if (!turns.length) block.append(note("No configured turns recorded."));
  else
    turns.forEach((turn, index) =>
      block.append(section(`Turn ${index + 1}`, turn.prompt ?? turn)),
    );
  return block;
}
function executionSummary(result: Partial<SavedResult>) {
  const section = el("section", undefined, "execution-summary");
  section.append(el("h3", "Execution & capture"));
  const facts = el("dl", undefined, "detail-metrics");
  const attempted = Array.isArray(result.turns) ? result.turns.length : null;
  const coverage =
    typeof result.capture_complete === "boolean"
      ? result.capture_complete
        ? "Complete"
        : "Partial"
      : "Unknown";
  for (const [label, value] of [
    [
      "Attempted / planned turns",
      `${display(attempted)}/${display(result.planned_turns)}`,
    ],
    ["Capture coverage", coverage],
    ["Termination", display(result.termination_reason)],
    ["Remote stop result", display(result.stop_result)],
  ]) {
    const group = el("div");
    group.append(el("dt", label), el("dd", value));
    facts.append(group);
  }
  section.append(facts);
  if (coverage === "Partial")
    section.append(
      note(
        "Only captured observations are available; this is not a complete execution trace.",
      ),
    );
  if (attempted === null)
    section.append(note("Attempted-turn records unavailable."));
  else if (!attempted) section.append(note("No attempted turns recorded."));
  else {
    const table = el("table", undefined, "turn-status-table"),
      head = el("thead"),
      heading = el("tr"),
      body = el("tbody");
    for (const label of [
      "Turn",
      "Execution",
      "Duration",
      "Terminal observed",
    ]) {
      const cell = el("th", label);
      cell.scope = "col";
      heading.append(cell);
    }
    head.append(heading);
    table.append(head, body);
    for (const turn of result.turns || []) {
      const row = el("tr"),
        identity = el("th", display(turn.turn_index));
      identity.scope = "row";
      const state = el("td");
      state.append(badge(turn.execution_status));
      if (turn.error) state.append(el("p", turn.error, "detail-error"));
      row.append(
        identity,
        state,
        el("td", seconds(turn.duration)),
        el(
          "td",
          typeof turn.terminal_observed === "boolean"
            ? turn.terminal_observed
              ? "Yes"
              : "No"
            : "Unknown",
        ),
      );
      body.append(row);
    }
    section.append(table);
  }
  return section;
}
async function conversation(context: SavedContentContext, body: HTMLElement) {
  const data = await request(context, "trial", {
    ...base(context),
    projection: "content",
  });
  if (!current(context)) return;
  body.append(executionSummary(data.result || {}));
  const inputs = el("section", undefined, "input-section");
  inputs.append(el("h3", "Configured inputs"), inputBlock(data));
  const output = el("section", undefined, "output-section");
  output.append(el("h3", "Observed final answer"), outputBlock(data));
  body.append(inputs, output);
  if (data.task?.tags?.length) body.append(section("Tags", data.task.tags));
  const focus = context.params.get("focus");
  if (focus === "input" || focus === "output") {
    const target = focus === "input" ? inputs : output;
    target.className += " referenced";
    // Parent attaches the node after this promise resolves.
    setTimeout(() => {
      if (current(context) && target.isConnected)
        target.scrollIntoView({ block: "nearest" });
    }, 0);
  }
}
function eventCard(context: SavedContentContext, record: SavedRecord) {
  const event = record.data || {};
  const kind =
    event.kind && Object.hasOwn(eventTitles, event.kind)
      ? event.kind
      : "record";
  const card = el("article", undefined, "event-card event-" + kind);
  card.dataset.line = String(record.line);
  const heading = el("div", undefined, "event-heading");
  heading.append(
    el("span", `#${record.line}`, "event-number"),
    el(
      "h3",
      record.error
        ? "Invalid event record"
        : (eventTitles[kind] || "Event") +
            (event.tool_name ? " · " + event.tool_name : ""),
    ),
  );
  if (event.terminal_status) heading.append(badge(event.terminal_status));
  else if (kind === "tool_result")
    heading.append(badge(event.status || "unknown"));
  card.append(heading);
  const metadata = el("div", undefined, "event-metadata");
  for (const [label, value] of [
    ["Turn", event.turn_index],
    ["Scope", event.scope],
    ["Role", kind === "message" ? event.message_role : null],
    ["Agent", event.source_agent],
    ["Call", event.call_id],
    ["Parent call", event.parent_call_id],
  ]) {
    if (known(value) && value !== "")
      metadata.append(el("span", `${label}: ${value}`));
  }
  if (event.message_format === "delta")
    metadata.append(el("span", "Incremental fragment"));
  card.append(metadata);
  const content = el("div", undefined, "event-body");
  function add(label: string, value: unknown) {
    if (known(value)) content.append(el("h4", label), json(value));
  }
  if (record.error) add("Capture error", record.error);
  else {
    if (kind === "handoff")
      add(
        "Route",
        `${event.source_agent || "Unknown"} → ${event.target_agent || "Unknown"}`,
      );
    if (kind === "interaction") add("Interaction", event.interaction_type);
    if (
      kind === "plan" &&
      Array.isArray(event.plan_steps) &&
      event.plan_steps.length
    ) {
      const steps = el("ol", undefined, "plan-steps");
      event.plan_steps.forEach((step, index) =>
        steps.append(
          el(
            "li",
            `${step}${event.plan_statuses?.[index] ? " · " + event.plan_statuses[index] : ""}`,
          ),
        ),
      );
      content.append(el("h4", "Steps"), steps);
    }
    add(kind === "interaction" ? "Request" : "Input", event.input);
    add(
      kind === "tool_result"
        ? "Result"
        : kind === "message"
          ? "Message"
          : "Output",
      event.output,
    );
    if (kind === "end") add("Token usage", event.token_usage);
    if (!content.children.length)
      content.append(note("No semantic content recorded."));
  }
  card.append(content);
  const raw = el("details", undefined, "event-json");
  raw.append(el("summary", "Event JSON"), json(record.data));
  card.append(raw);
  if (event.evidence_id)
    card.append(
      button("Open source evidence", () =>
        jump(context, "evidence", event.evidence_id!),
      ),
    );
  return card;
}
function rawCard(record: SavedRecord, selected: boolean) {
  const value = record.data || {};
  const card = el(
    "details",
    undefined,
    "record" + (selected ? " referenced" : ""),
  );
  card.dataset.line = String(record.line);
  card.open = Boolean(selected || record.error);
  card.append(
    el(
      "summary",
      `Line ${record.line} · ${value.kind || "Evidence"}${value.turn_index ? " · Turn " + value.turn_index : ""}${value.id ? " · " + value.id : ""}`,
    ),
    json(record.error || record.data),
  );
  return card;
}
function recordToolbar(context: SavedContentContext) {
  const form = el("form", undefined, "record-toolbar");
  const label = el("label", "Event kind "),
    select = el("select");
  select.setAttribute("aria-label", "Trace event kind");
  for (const [value, title] of [
    ["", "All event kinds"],
    ...Object.entries(eventTitles),
  ]) {
    const option = el("option", title);
    option.value = value;
    select.append(option);
  }
  select.value = context.params.get("event_kind") || "";
  label.append(select);
  const turnLabel = el("label", "Turn "),
    turn = el("input");
  turn.type = "number";
  turn.min = "1";
  turn.step = "1";
  turn.placeholder = "All";
  turn.setAttribute("aria-label", "Trace turn number");
  turn.value = context.params.get("turn_index") || "";
  turnLabel.append(turn);
  const submit = button("Apply", () => {});
  submit.type = "submit";
  form.append(
    label,
    turnLabel,
    submit,
    button("Clear", () =>
      context.navigate(clearReference({ event_offset: "" })),
    ),
  );
  form.onsubmit = (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    context.navigate(
      clearReference({
        event_kind: select.value,
        turn_index: turn.value,
        event_offset: "",
      }),
    );
  };
  return form;
}
async function records(
  context: SavedContentContext,
  body: HTMLElement,
  kind: "events" | "evidence",
) {
  const params = context.params,
    scope = kind === "events" ? "event" : "evidence";
  const limit = valueNumber(params, scope + "_limit", 20, 1, 200);
  const offset = valueNumber(params, scope + "_offset", 0);
  const reference = params.get("reference") || "";
  const filters: QueryParams = {};
  if (reference) filters.reference = reference;
  else if (kind === "events") {
    for (const key of ["event_kind", "turn_index", "evidence_id"])
      if (params.get(key)) filters[key] = params.get(key);
  }
  if (kind === "events") body.append(recordToolbar(context));
  const data = await request(context, "records", {
    ...base(context),
    kind,
    offset,
    limit,
    ...filters,
  });
  if (!current(context)) return;
  if (reference)
    body.append(
      note(
        `Evidence reference: ${reference} · Source filters cleared for this location.`,
      ),
    );
  if (data.diagnostic_count)
    body.append(
      note(`${data.diagnostic_count} invalid records retained as diagnostics.`),
    );
  if (kind === "events")
    body.append(
      note(
        "Captured events only. Group boundaries may continue on another page.",
      ),
    );
  let turn: number | symbol | undefined = Symbol("initial");
  let turnGroup: HTMLDetailsElement | null = null;
  const cards: { card: HTMLElement; selected: boolean }[] = [];
  for (const record of data.items || []) {
    if (kind === "events" && record.data?.turn_index !== turn) {
      turn = record.data?.turn_index;
      turnGroup = el("details", undefined, "trace-turn");
      turnGroup.open = true;
      const continued =
        !cards.length && data.offset > 0
          ? " · Continued from previous page"
          : "";
      turnGroup.append(
        el("summary", (turn ? `Turn ${turn}` : "Unknown turn") + continued),
      );
      body.append(turnGroup);
    }
    const selected =
      record.line === data.selected_line ||
      Boolean(
        reference &&
          (record.data?.id === reference ||
            record.data?.evidence_id === reference ||
            record.data?.event_id === reference),
      );
    const card =
      kind === "events"
        ? eventCard(context, record)
        : rawCard(record, selected);
    if (selected && kind === "events") card.className += " referenced";
    if (kind === "events") {
      turnGroup?.append(card);
      if (selected) turnGroup!.open = true;
    } else body.append(card);
    cards.push({ card, selected });
  }
  if (turnGroup && data.offset + (data.items || []).length < data.total)
    turnGroup.append(note("This turn group may continue on the next page."));
  if (!data.total) body.append(note("No matching captured records."));
  body.append(
    pageControls(
      context,
      data,
      kind === "events" ? "Events" : "Records",
      (next, size) =>
        context.navigate({
          [scope + "_offset"]: next,
          [scope + "_limit"]: size,
          reference: "",
        }),
    ),
  );
  const selected = cards.find((item) => item.selected)?.card;
  if (selected)
    setTimeout(() => {
      if (current(context) && selected.isConnected)
        selected.scrollIntoView({ block: "nearest" });
    }, 0);
}
function retryError(
  context: SavedContentContext,
  target: HTMLElement,
  error: unknown,
  action: () => void,
) {
  if (!current(context)) return;
  target.replaceChildren(
    note(
      typeof error === "object" &&
        error !== null &&
        "message" in error &&
        typeof error.message === "string"
        ? error.message
        : "Saved content unavailable.",
      true,
    ),
    button("Retry", action),
  );
}
async function evidencePreview(
  context: SavedContentContext,
  container: HTMLElement,
  identifier: string,
) {
  let generation = 0;
  const load = async (offset = 0, limit = 20) => {
    if (!current(context)) return;
    const requested = ++generation;
    container.replaceChildren(note("Loading evidence…"));
    try {
      const data = await request(context, "records", {
        ...base(context),
        kind: "events",
        evidence_id: identifier,
        offset,
        limit,
      });
      if (!current(context) || requested !== generation) return;
      container.replaceChildren(el("h4", `Evidence ${identifier}`));
      for (const record of data.items || [])
        container.append(eventCard(context, record));
      if (!data.total)
        container.append(note("No matching semantic event captured."));
      if (data.total > data.limit || data.offset)
        container.append(
          pageControls(context, data, "Evidence events", (next, size) =>
            load(next, size),
          ),
        );
      container.append(
        button("View in trace", () => jump(context, "events", identifier)),
        button("View raw evidence", () =>
          jump(context, "evidence", identifier),
        ),
      );
    } catch (error) {
      if (requested === generation)
        retryError(context, container, error, () => load(offset, limit));
    }
  };
  await load();
}
function gradeCard(
  context: SavedContentContext,
  grade: SavedGrade,
  definition: GraderDefinition | undefined,
  tone: number,
) {
  const item = el("section", undefined, "grade");
  item.dataset.graderId = grade.grader_id;
  item.dataset.tone = String(tone % 4);
  const heading = el("div", undefined, "grade-heading");
  const identity = el("div", undefined, "grader-identity");
  identity.append(
    el("span", "Evaluator", "grader-label"),
    el("h3", grade.grader_id),
  );
  heading.append(
    identity,
    badge(grade.status),
    el("span", `Score ${display(grade.score)}`),
  );
  if (known(grade.threshold))
    heading.append(el("span", `Threshold ${grade.threshold}`));
  item.append(heading);
  if (grade.issue)
    item.append(note(`Issue: ${grade.issue}`, grade.issue === "grader_error"));
  if (grade.error) item.append(note(grade.error, true));
  if (grade.reason || grade.reason_preview)
    item.append(
      el("h4", "Scoring basis"),
      el("p", grade.reason || grade.reason_preview),
    );
  if (definition?.reference)
    item.append(el("h4", "Reference criteria"), el("p", definition.reference));
  if (Array.isArray(grade.assertions) && grade.assertions.length) {
    const checksHeading = el("div", undefined, "assertions-heading");
    checksHeading.append(
      el("h4", "Assertions"),
      el(
        "span",
        `${grade.assertions.filter((check) => check.status === "passed").length}/${grade.assertions.length} checks passed`,
      ),
    );
    item.append(checksHeading);
    grade.assertions.forEach((check, index) => {
      const detail = el("details", undefined, "assertion-check");
      const summary = el("summary");
      detail.dataset.status = check.status;
      summary.append(
        el("span", `Assertion ${index + 1}`, "assertion-label"),
        el("strong", check.name || `Check ${index + 1}`),
        document.createTextNode(" "),
        badge(check.status),
      );
      detail.append(summary);
      const rules = (definition?.assertions || []).filter(
        (rule) => check.name && rule.name === check.name,
      );
      if (rules.length === 1)
        detail.append(el("h5", "Configured rule"), json(rules[0]));
      detail.append(
        el("h5", "Recorded reasoning"),
        el("p", check.reason || "No explanation reported."),
      );
      let loaded = false;
      detail.ontoggle = () => {
        if (!detail.open || loaded || !current(context)) return;
        loaded = true;
        const identifiers = [...new Set(check.evidence_ids || [])];
        detail.append(el("h5", "Evidence references"));
        if (!identifiers.length)
          detail.append(note("No evidence references reported."));
        for (const identifier of identifiers) {
          const preview = el("div", undefined, "assertion-evidence");
          detail.append(preview);
          evidencePreview(context, preview, identifier);
        }
      };
      item.append(detail);
    });
  } else if (!grade.reason && !grade.reason_preview)
    item.append(note("No scoring explanation reported."));
  const raw = el("details", undefined, "event-json");
  raw.append(el("summary", "Scoring definition & JSON"), json(grade));
  if (definition)
    raw.append(el("h4", "Selected scoring definition"), json(definition));
  item.append(raw);
  return item;
}
async function scoring(context: SavedContentContext, body: HTMLElement) {
  let data: SavedTrial;
  try {
    data = await request(context, "trial", base(context));
  } catch (error) {
    if (!current(context)) return;
    data = await request(context, "trial", {
      ...base(context),
      projection: "content",
    });
    if (!current(context)) return;
    body.append(
      note(
        "Full scoring definition is unavailable. Showing saved summary facts; open Input & output for available content.",
        true,
      ),
    );
  }
  if (!current(context)) return;
  const grades = data.result?.grades || data.grades || [];
  if (!grades.length)
    body.append(
      note(
        "No recorded Grader results. The assessment may be skipped or unavailable.",
      ),
    );
  for (const [index, grade] of grades.entries()) {
    const definition = data.graders?.find(
      (entry) => entry.id === grade.grader_id,
    );
    const card = gradeCard(context, grade, definition, index);
    body.append(card);
    if (context.params.get("focus") === grade.grader_id) {
      card.className += " referenced";
      setTimeout(() => {
        if (current(context) && card.isConnected)
          card.scrollIntoView({ block: "nearest" });
      }, 0);
    }
  }
}
async function render(context: SavedContentContext) {
  const root = el("div", undefined, "trial-detail");
  const body = el("div", undefined, "detail-content");
  const requested = context.params.get("tab");
  const selected: keyof typeof tabs = Object.hasOwn(tabs, requested || "")
    ? (requested as keyof typeof tabs)
    : "events";
  root.append(body);
  const load = async () => {
    if (!current(context)) return;
    body.replaceChildren();
    try {
      if (selected === "conversation") await conversation(context, body);
      else if (selected === "grades") await scoring(context, body);
      else await records(context, body, selected);
    } catch (error) {
      retryError(context, body, error, load);
    }
  };
  await load();
  return root;
}
function comparisonIds(params: URLSearchParams): string[] {
  let identifiers: unknown;
  try {
    identifiers = JSON.parse(params.get("compare") || "[]");
  } catch {
    throw new Error("Invalid Trial comparison selection.");
  }
  if (
    !Array.isArray(identifiers) ||
    identifiers.length < 2 ||
    identifiers.length > 5 ||
    identifiers.some(
      (identifier) => typeof identifier !== "string" || !identifier,
    ) ||
    new Set(identifiers).size !== identifiers.length
  ) {
    throw new Error("Select 2–5 distinct Trials from one Task to compare.");
  }
  return identifiers as string[];
}
function compareRow(
  table: HTMLElement,
  title: string,
  items: ComparisonItem[],
  renderCell: (
    cell: HTMLTableCellElement,
    item: ComparisonItem,
    index: number,
  ) => void,
) {
  const row = el("tr");
  const heading = el("th", title);
  heading.scope = "row";
  row.append(heading);
  items.forEach((item, index) => {
    const cell = el("td");
    renderCell(cell, item, index);
    row.append(cell);
  });
  table.append(row);
}
function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical);
  if (value !== null && typeof value === "object")
    return Object.fromEntries(
      Object.keys(value as Record<string, unknown>)
        .sort()
        .map((key) => [
          key,
          canonical((value as Record<string, unknown>)[key]),
        ]),
    );
  return value;
}
async function compare(context: SavedContentContext) {
  const identifiers = comparisonIds(context.params);
  const root = el("section", undefined, "trial-comparison");
  root.append(
    note("Same Task · Saved results · No automatic quality judgment"),
  );
  const results: ComparisonItem[] = await Promise.all(
    identifiers.map(async (trial) => {
      try {
        return {
          data: await request(context, "trial", {
            batch: context.params.get("batch"),
            trial,
            projection: "content",
          }),
          trial,
        };
      } catch (error) {
        return {
          error: error instanceof Error ? error : new Error(String(error)),
          trial,
        };
      }
    }),
  );
  if (!current(context)) return root;
  const successful = results.filter(
    (item): item is Extract<ComparisonItem, { data: SavedTrial }> =>
      !!item.data,
  );
  if (new Set(successful.map((item) => item.data.result?.task_id)).size > 1)
    throw new Error("Comparison requires Trials from the same Task.");
  for (const key of [
    "task_fingerprint",
    "grader_fingerprint",
    "policy_version",
  ] as const) {
    if (
      new Set(successful.map((item) => item.data.result?.[key] ?? "unknown"))
        .size > 1
    )
      throw new Error(
        "Trial definitions differ. Open each Trial separately instead of comparing incompatible results.",
      );
  }
  const inputs = successful.map((item) => turnsOf(item.data));
  const shared =
    inputs.length === results.length &&
    inputs.every((turns) => Array.isArray(turns)) &&
    inputs.every(
      (turns) =>
        JSON.stringify(canonical(turns)) ===
        JSON.stringify(canonical(inputs[0])),
    );
  if (shared)
    root.append(
      el("h3", "Shared configured input"),
      inputBlock(successful[0].data),
    );
  const table = el("table", undefined, "compare-table"),
    head = el("thead"),
    header = el("tr");
  header.append(el("th", "Field"));
  results.forEach((item) => {
    const cell = el(
      "th",
      `Trial #${item.data?.result?.iteration ?? item.trial}`,
    );
    cell.scope = "col";
    header.append(cell);
  });
  head.append(header);
  table.append(head);
  const body = el("tbody");
  table.append(body);
  compareRow(body, "Execution", results, (cell, item) =>
    cell.append(
      item.error
        ? note(item.error.message, true)
        : badge(item.data.result?.execution_status),
    ),
  );
  compareRow(body, "Assessment", results, (cell, item) =>
    cell.append(
      item.error
        ? note("Unavailable")
        : badge(item.data.result?.assessment_status),
    ),
  );
  compareRow(body, "Evaluation", results, (cell, item) =>
    cell.append(
      item.error
        ? note("Unavailable")
        : badge(item.data.result?.evaluation_status),
    ),
  );
  compareRow(body, "Duration", results, (cell, item) =>
    cell.append(el("span", seconds(item.data?.result?.duration))),
  );
  compareRow(body, "Tokens (input/output)", results, (cell, item) =>
    cell.append(
      el(
        "span",
        `${display(item.data?.result?.token_usage?.input_tokens)}/${display(item.data?.result?.token_usage?.output_tokens)}`,
      ),
    ),
  );
  if (!shared)
    compareRow(body, "Configured input", results, (cell, item) =>
      cell.append(item.data ? inputBlock(item.data) : note("Unavailable")),
    );
  compareRow(body, "Observed answer", results, (cell, item) =>
    cell.append(item.data ? outputBlock(item.data) : note("Unavailable", true)),
  );
  const graderIds = [
    ...new Set(
      successful.flatMap((item) =>
        (item.data.result?.grades || item.data.grades || []).map(
          (grade) => grade.grader_id,
        ),
      ),
    ),
  ];
  for (const identifier of graderIds)
    compareRow(body, identifier, results, (cell, item) => {
      const grade = (item.data?.result?.grades || item.data?.grades || []).find(
        (entry) => entry.grader_id === identifier,
      );
      if (!grade) {
        cell.append(note("Not present"));
        return;
      }
      cell.append(
        badge(grade.status),
        el(
          "p",
          `Score ${display(grade.score)}${known(grade.threshold) ? " / threshold " + grade.threshold : ""}`,
        ),
      );
      if (grade.issue) cell.append(note(`Issue: ${grade.issue}`));
      if (grade.reason_preview) cell.append(el("p", grade.reason_preview));
    });
  compareRow(body, "Inspect", results, (cell, item) =>
    cell.append(
      button("Scoring", () =>
        context.navigate({ trial: item.trial, tab: "grades", reference: "" }),
      ),
      button("Trace", () =>
        context.navigate({ trial: item.trial, tab: "events", reference: "" }),
      ),
    ),
  );
  const scroll = el("div", undefined, "compare-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", "Trial comparison table");
  scroll.append(table);
  root.append(scroll);
  return root;
}

export { render as renderSavedContent, compare as compareTrials };
export function clearSavedContent() {
  pending.clear();
}
