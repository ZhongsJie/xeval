"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

function node(tag = "div", text = "") {
  return {
    tagName: tag.toUpperCase(),
    textContent: text,
    children: [],
    attributes: {},
    dataset: {},
    append(...items) {
      this.children.push(...items);
    },
    replaceChildren(...items) {
      this.children = items;
    },
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    focus() {
      this.focused = true;
    },
    click() {
      this.onclick?.();
    },
    reportValidity() {
      return true;
    },
  };
}
function text(element) {
  return [element.textContent, ...element.children.map(text)].join(" ");
}
function all(element) {
  return [element, ...element.children.flatMap(all)];
}
function setup(query = "batch=batch&trial=t1", api = async () => ({})) {
  const module = { exports: {} };
  const source = readFileSync(
    path.join(__dirname, "../src/saved-content.ts"),
    "utf8",
  );
  const { code } = require("esbuild").transformSync(source, {
    format: "cjs",
    loader: "ts",
    target: "es2022",
  });
  vm.runInNewContext(code, {
    module,
    exports: module.exports,
    URLSearchParams,
    setTimeout() {},
    document: {
      createElement: (tag) => node(tag),
      createTextNode: (value) => node("#text", value),
    },
  });
  const changes = [],
    requests = [];
  let active = true;
  return {
    details: {
      render: module.exports.renderSavedContent,
      compare: module.exports.compareTrials,
    },
    changes,
    requests,
    deactivate() {
      active = false;
    },
    context: {
      params: new URLSearchParams(query),
      navigate(value) {
        changes.push(value);
      },
      isCurrent() {
        return active;
      },
      api(route, params) {
        requests.push({ route, params });
        return api(route, params);
      },
    },
  };
}
function content(iteration = 1) {
  return {
    result: {
      trial_id: "t" + iteration,
      iteration,
      task_id: "task",
      task_fingerprint: "task-hash",
      grader_fingerprint: "grade-hash",
      policy_version: "1",
      execution_status: "completed",
      assessment_status: "completed",
      evaluation_status: "failed",
      duration: 0,
      token_usage: { input_tokens: 0, output_tokens: null },
      grades: [
        {
          grader_id: "quality/custom",
          status: "failed",
          score: 0,
          threshold: 0.8,
          reason_preview: "Missing department",
        },
      ],
    },
    configured_turns: [{ prompt: "<script>input()</script>" }],
    output: "<img src=x onerror=bad()>",
    output_state: "available",
  };
}

test("content distinguishes empty and unavailable answers and treats input as text", async () => {
  const data = content();
  data.output = "";
  data.output_state = "empty";
  const instance = setup("batch=b&trial=t&tab=conversation", async () => data);
  const root = await instance.details.render(instance.context);
  assert.match(text(root), /<script>input\(\)<\/script>/);
  assert.match(text(root), /Empty observed answer/);
  assert.doesNotMatch(text(root), /Input tokens|Output tokens/);
  assert.ok(
    !all(root).some(
      (item) => item.tagName === "SCRIPT" || item.tagName === "IMG",
    ),
  );
  assert.equal(instance.requests[0].params.projection, "content");
  data.output = null;
  data.output_state = "unavailable";
  data.output_error = "Saved answer unavailable";
  assert.match(
    text(await instance.details.render(instance.context)),
    /Saved answer unavailable/,
  );
});

test("conversation exposes attempted turns and partial capture without nested Grade data", async () => {
  const data = content();
  Object.assign(data.result, {
    planned_turns: 3,
    capture_complete: false,
    termination_reason: "turn_timeout",
    stop_result: "stop timed out",
    turns: [
      {
        turn_index: 1,
        execution_status: "completed",
        duration: 0,
        terminal_observed: true,
      },
      {
        turn_index: 2,
        execution_status: "error",
        duration: 2.5,
        terminal_observed: false,
        error: "Recorded failure",
      },
    ],
  });
  data.task = { tags: ["<b>routing</b>"] };
  const instance = setup("batch=b&trial=t&tab=conversation", async () => data);
  const root = await instance.details.render(instance.context);
  assert.match(
    text(root),
    /Attempted \/ planned turns.*2\/3.*Capture coverage.*Partial/,
  );
  assert.match(text(root), /turn_timeout.*stop timed out/);
  assert.match(text(root), /not a complete execution trace/);
  const table = all(root).find(
    (item) => item.className === "turn-status-table",
  );
  assert.match(
    text(table),
    /1.*completed.*0\.00s.*Yes.*2.*error.*Recorded failure.*2\.50s.*No/,
  );
  assert.match(text(root), /<b>routing<\/b>/);
  assert.doesNotMatch(text(root), /Missing department|quality\/custom/);
});

test("Trace uses selected events only and row-size changes preserve evidence paginator state", async () => {
  const instance = setup(
    "batch=b&trial=t&tab=events&event_kind=tool_result&turn_index=2&event_limit=10&evidence_limit=50",
    async () => ({
      items: [
        {
          line: 7,
          data: {
            kind: "tool_result",
            turn_index: 2,
            evidence_id: "e7",
            output: false,
            input: 0,
            status: "success",
          },
          error: null,
        },
      ],
      total: 30,
      offset: 0,
      limit: 10,
    }),
  );
  const root = await instance.details.render(instance.context);
  assert.equal(instance.requests.length, 1);
  assert.equal(instance.requests[0].route, "records");
  assert.equal(instance.requests[0].params.event_kind, "tool_result");
  assert.match(text(root), /Turn 2.*Tool result.*Input.*0.*Result.*false/);
  const size = all(root).find(
    (item) => item.attributes["aria-label"] === "Events rows per page",
  );
  size.value = "100";
  size.onchange();
  assert.equal(instance.changes[0].event_limit, 100);
  assert.equal(instance.changes[0].event_offset, 0);
  assert.ok(!Object.hasOwn(instance.changes[0], "evidence_limit"));
  all(root)
    .find((item) => item.textContent === "Open source evidence")
    .click();
  assert.equal(instance.changes[1].reference, "e7");
  assert.equal(instance.changes[1].event_kind, "");
});

test("reference positioning excludes conflicting filters and highlights selected record", async () => {
  const instance = setup(
    "batch=b&trial=t&tab=events&reference=e7&event_kind=message&turn_index=3&event_offset=12",
    async () => ({
      items: [
        {
          line: 9,
          data: {
            kind: "tool_call",
            evidence_id: "e7",
            input: { name: "李伟" },
          },
          error: null,
        },
      ],
      selected_line: 9,
      total: 10,
      offset: 0,
      limit: 20,
    }),
  );
  const root = await instance.details.render(instance.context);
  assert.equal(instance.requests[0].params.reference, "e7");
  assert.ok(!Object.hasOwn(instance.requests[0].params, "event_kind"));
  assert.ok(all(root).some((item) => item.className?.includes("referenced")));
  const group = all(root).find((item) => item.className === "trace-turn");
  assert.equal(group.tagName, "DETAILS");
  assert.equal(group.open, true);
  assert.ok(
    group.children.some((item) => item.className?.includes("referenced")),
  );
});

test("Trace turn groups collapse independently and retain unknown turn diagnostics", async () => {
  const instance = setup(
    "batch=b&trial=t&tab=events&event_offset=20",
    async () => ({
      items: [
        {
          line: 21,
          data: { kind: "message", turn_index: 2, output: "Visible message" },
        },
        { line: 22, data: { kind: "end", turn_index: 2 } },
        { line: 23, data: null, error: "Invalid JSON record" },
      ],
      total: 50,
      offset: 20,
      limit: 20,
    }),
  );
  const root = await instance.details.render(instance.context);
  const groups = all(root).filter((item) => item.className === "trace-turn");
  assert.equal(groups.length, 2);
  assert.match(
    text(groups[0]),
    /Turn 2.*Continued from previous page.*Visible message/,
  );
  assert.match(
    text(groups[1]),
    /Unknown turn.*Invalid event record.*Invalid JSON record.*may continue/,
  );
  groups[0].open = false;
  assert.equal(groups[1].open, true);
});

test("scoring falls back to saved Grade facts without claiming no Graders configured", async () => {
  const instance = setup("batch=b&trial=t&tab=grades", async (_, params) => {
    if (!params.projection) throw new Error("Scoring config unavailable");
    return content();
  });
  const root = await instance.details.render(instance.context);
  assert.match(text(root), /Full scoring definition is unavailable/);
  assert.match(text(root), /quality\/custom.*Score 0.*Threshold 0\.8/);
  assert.doesNotMatch(text(root), /No Graders configured/);
});

test("assertions load exact evidence IDs lazily and do not fetch the whole trace", async () => {
  const data = content();
  data.result.grades[0].assertions = [
    {
      name: "Tool matched",
      status: "failed",
      reason: "Missing call",
      evidence_ids: ["source/one", "source/one"],
    },
  ];
  const instance = setup("batch=b&trial=t&tab=grades", async (route) =>
    route === "trial"
      ? { ...data, graders: [] }
      : { items: [], total: 0, offset: 0, limit: 20 },
  );
  const root = await instance.details.render(instance.context);
  assert.equal(instance.requests.length, 1);
  const check = all(root).find((item) => item.className === "assertion-check");
  check.open = true;
  check.ontoggle();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(instance.requests.length, 2);
  assert.equal(instance.requests[1].params.evidence_id, "source/one");
  assert.match(text(root), /No matching semantic event captured/);
  assert.ok(all(root).some((item) => item.textContent === "View raw evidence"));
});

test("stale failed detail render cannot mutate its content or raise a current error", async () => {
  let reject;
  const instance = setup(
    "batch=b&trial=t&tab=events",
    () =>
      new Promise((_, failure) => {
        reject = failure;
      }),
  );
  const pending = instance.details.render(instance.context);
  await Promise.resolve();
  instance.deactivate();
  reject(new Error("Old error"));
  const root = await pending;
  assert.doesNotMatch(text(root), /Old error/);
});

test("a missing semantic trace provides a local retry within the React-owned section", async () => {
  let fail = true;
  const instance = setup("batch=b&trial=t&tab=events", async () => {
    if (fail) throw new Error("Trace unavailable");
    return { items: [], total: 0, offset: 0, limit: 20 };
  });
  const root = await instance.details.render(instance.context);
  assert.match(text(root), /Trace unavailable.*Retry/);
  fail = false;
  await all(root)
    .find((item) => item.textContent === "Retry")
    .onclick();
  assert.match(text(root), /No matching captured records/);
  assert.doesNotMatch(text(root), /Trace unavailable/);
});

test("comparison aligns all Graders by exact ID and isolates one unavailable output", async () => {
  const instance = setup('batch=b&compare=["t1","t2"]', async (_, params) => {
    const data = content(params.trial === "t1" ? 1 : 2);
    if (params.trial === "t2") {
      data.output = null;
      data.output_state = "unavailable";
      data.output_error = "Missing answer";
      data.result.grades = [
        { grader_id: "other/id", status: "passed", score: 1 },
      ];
    }
    return data;
  });
  const root = await instance.details.compare(instance.context);
  assert.equal(instance.requests.length, 2);
  assert.ok(
    instance.requests.every((item) => item.params.projection === "content"),
  );
  assert.match(text(root), /Shared configured input/);
  assert.match(text(root), /quality\/custom.*Score 0.*Not present/);
  assert.match(text(root), /other\/id.*Not present.*Score 1/);
  assert.match(text(root), /Missing answer/);
  assert.ok(!all(root).some((item) => item.tagName === "IMG"));
  all(root)
    .find((item) => item.textContent === "Trace")
    .click();
  assert.equal(instance.changes[0].tab, "events");
  assert.ok(!Object.hasOwn(instance.changes[0], "compare"));
});

test("comparison rejects invalid selections and incompatible Task definitions", async () => {
  const invalid = setup('batch=b&compare=["t1","t1"]');
  await assert.rejects(
    invalid.details.compare(invalid.context),
    /2–5 distinct Trials/,
  );
  assert.equal(invalid.requests.length, 0);
  const mixed = setup('batch=b&compare=["t1","t2"]', async (_, params) => {
    const data = content();
    data.result.task_id = params.trial;
    return data;
  });
  await assert.rejects(mixed.details.compare(mixed.context), /same Task/);
});

for (const tab of ["grades", "conversation"])
  test(`embedded ${tab} leaves Trial-wide performance to the React header`, async () => {
    const data = content();
    const instance = setup(`batch=b&trial=t&tab=${tab}`, async () => data);
    const root = await instance.details.render(instance.context);
    assert.equal(
      all(root).some(
        (item) => item.tagName === "DT" && item.textContent === "Duration",
      ),
      false,
    );
    assert.equal(
      all(root).some(
        (item) => item.tagName === "DT" && item.textContent === "Input tokens",
      ),
      false,
    );
  });

test("assertion rule previews require an unambiguous name within the selected Grader", async () => {
  for (const names of [
    ["Expected check"],
    ["Different check"],
    ["Expected check", "Expected check"],
  ]) {
    const data = content();
    data.result.grades[0].assertions = [
      {
        name: "Expected check",
        status: "passed",
        reason: "Recorded finding",
        evidence_ids: [],
      },
    ];
    data.graders = [
      {
        id: data.result.grades[0].grader_id,
        assertions: names.map((name) => ({
          name,
          kind: "event",
          config: { match: "first" },
        })),
      },
    ];
    const instance = setup("batch=b&trial=t&tab=grades", async () => data);
    const root = await instance.details.render(instance.context);
    const labels = all(root).filter(
      (item) => item.tagName === "H5" && item.textContent === "Configured rule",
    );
    assert.equal(
      labels.length,
      names.length === 1 && names[0] === "Expected check" ? 1 : 0,
    );
  }
});
