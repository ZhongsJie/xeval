---
name: xeval report workspace
description: A compact workspace for inspecting recorded evaluation evidence.
colors:
  page: "#f8fafc"
  surface: "#ffffff"
  text: "#172b3a"
  muted: "#64748b"
  accent: "#0f766e"
  success: "#15803d"
  failure: "#dc2626"
  warning: "#d97706"
  line: "#e2e8f0"
  control-line: "#7c8a9b"
  selected: "#eaf5f2"
  hover: "#f1f5f9"
  success-soft: "#f0fdf4"
  failure-soft: "#fef2f2"
  failure-ink: "#b91c1c"
  warning-soft: "#fffbeb"
  warning-ink: "#92400e"
  grader-teal-surface: "#e6f4f1"
  grader-teal-text: "#115e59"
  grader-blue-surface: "#eaf1fd"
  grader-blue-text: "#1e40af"
  grader-violet-surface: "#f1edfc"
  grader-violet-text: "#5b21b6"
  grader-slate-surface: "#edf2f7"
  grader-slate-text: "#334155"
typography:
  display:
    fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif'
    fontSize: "25px"
    fontWeight: 450
    lineHeight: 1.35
    letterSpacing: "-0.02em"
    fontFeature: "tabular-nums"
  title:
    fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif'
    fontSize: "24px"
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: "-0.025em"
  headline:
    fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif'
    fontSize: "20px"
    fontWeight: 550
    lineHeight: 1.4
  body:
    fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif'
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  table-body:
    fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif'
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif'
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.5
  code:
    fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.7
rounded:
  trial-marker: "3px"
  badge: "4px"
  field: "5px"
  control: "6px"
  surface: "7px"
  popover: "8px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-6: "24px"
  space-8: "32px"
components:
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.table-body}"
    rounded: "{rounded.control}"
    padding: "6px 10px"
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.surface}"
    typography: "{typography.table-body}"
    rounded: "{rounded.control}"
    padding: "6px 10px"
  icon-button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.field}"
    padding: "6px"
    height: "32px"
  field:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.field}"
    padding: "6px 10px"
  badge-success:
    backgroundColor: "{colors.success-soft}"
    textColor: "{colors.success}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  badge-danger:
    backgroundColor: "{colors.failure-soft}"
    textColor: "{colors.failure-ink}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  badge-warning:
    backgroundColor: "{colors.warning-soft}"
    textColor: "{colors.warning-ink}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  badge-neutral:
    backgroundColor: "{colors.hover}"
    textColor: "{colors.muted}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  kpi:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.surface}"
    padding: "16px 18px"
  batch-item-active:
    backgroundColor: "{colors.selected}"
    textColor: "{colors.accent}"
    rounded: "{rounded.control}"
    padding: "12px 10px"
  preview-trigger:
    textColor: "{colors.text}"
    typography: "{typography.table-body}"
    padding: "0"
  finding:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.table-body}"
    rounded: "{rounded.control}"
    padding: "14px"
  popover:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.popover}"
    padding: "18px"
---

## Overview

Creative north star: “Failure workspace”.

The selected failure workspace uses a light slate page, white working surfaces and restrained teal actions. Compact text, quiet borders and tabular numerals support comparison of saved evaluation records. It is an investigation interface: recorded evidence determines what can be said about a failure.

The implemented frontend is React with strict TypeScript. A typed imported `saved-content.ts` module renders saved content and comparisons within React-owned sections; it is bundled with the application and has no standalone script or window global. Local assets support the packaged offline report. English interface labels use sentence case; original prompts and Agent evidence retain their language.

**Key Characteristics:**

- Dense, aligned records with bounded previews.
- White surfaces separated by borders; shadows reserved for floating layers.
- Explicit Trial identity and independent Execution, Assessment and Result states.
- Visible scope, denominators and source references.

## Colors

A cool neutral scaffold carries a restrained teal accent and explicit semantic states. The frontmatter is the normative palette extracted from `frontend/report/src/style.css`.

### Primary

- **Teal accent** (`accent`): actions, links, active navigation, selected borders and keyboard focus.
- **Selected wash** (`selected`): the chosen Batch, Trial and evidence reference.

### Semantic

- **Success** (`success`, `success-soft`): completed or passed status text and paired soft surfaces.
- **Failure** (`failure`, `failure-soft`, `failure-ink`): failure counts and distribution segments use the base; small danger text uses the deeper ink on the soft surface.
- **Warning** (`warning`, `warning-soft`, `warning-ink`): warning icons use the base; warning and unknown-state messages use the deeper ink and soft surface.

### Neutral

- **Slate page** (`page`) and **white surface** (`surface`): distinguish the workspace canvas from working regions.
- **Deep slate** (`text`) and **muted slate** (`muted`): primary reading and subordinate metadata.
- **Divider** (`line`): quiet region and row boundaries. **Control border** (`control-line`): stronger interactive field/button boundaries.
- **Hover wash** (`hover`): hover states, neutral badges and Trial markers.

**The Independent States Rule.** Execution, Assessment and Result remain separate, text-labeled facts; one status must not stand in for another.

## Typography

The locally bundled Inter Latin variable face serves English and numerals. The fallback stack supplies Chinese through available system sans faces. Code and saved evidence use the monospace role. The type sizes are an observed compact hierarchy, not a geometric scale.

- **Display**: KPI numerals with tabular figures; the mobile override reduces them to (24px).
- **Title**: page title; the small-screen override is (23px).
- **Headline**: general secondary heading. The drawer title uses (21px), weight (550), reduced to (20px) on small screens.
- **Body / table body**: ordinary text and dense records. Paragraphs use a looser line height (1.65).
- **Label**: auxiliary metadata and table headings. Names use restrained emphasis (450); section and tab emphasis uses (500).
- **Code**: wrapped evidence and saved text; long content scrolls within its region.

Keep domain terms Task, Trial, Batch and Grader intact. Numerical comparisons use tabular numerals. Small-screen text fields and evidence previews increase to (16px) where implemented.

## Layout

The report has a left Batch rail and a right details workspace. The borderless toggle sits at the top-left of expanded navigation; when collapsed it moves inline before the breadcrumb without increasing its line height. Desktop collapse fully hides the rail and removes the main offset; the preference persists locally. On mobile the same control opens the overlay, Escape restores toggle focus, and the main content is inert while navigation is open. The rail is fixed at (240px); main content offsets by its width with (28px) desktop padding. The Batch identity precedes four full-Batch KPI cards, health counts, view navigation and the working table. Filters change the records being inspected, not the scope advertised by the full-Batch metrics.

The Task/Trial grid uses one semantic HTML table with shared column sizing, headers and nested Trial rows. It is not a set of independent row cards or an ARIA grid. Headers are sticky and rows target (62px) height. Input and Output stay single-line and truncated; full content belongs in a floating preview. The scroll container bounds both horizontal scanning and vertical table scrolling. Column visibility, order and width share the table state.

Desktop Task identity and Details action columns are sticky at opposite edges. At widths at or below (600px), **both become static** and scroll with the table, freeing the viewport for metric columns. Header stickiness remains for the other columns.

At or below (1200px), the rail becomes (216px) and main padding tightens. At or below (900px), it becomes an optional overlaid (248px) rail; the main offset clears and the table height is capped at (55dvh). At or below (600px), KPI cards become two columns, toolbars wrap, findings become one column, trace navigation runs horizontally, and the Trial dialog fills the viewport. Coarse pointers receive (44px) targets for common controls. The minimum body width is (320px).

The investigation dialog is anchored right, normally `min(880px, calc(100vw - 70px))`, with a wider mode and larger widths from (1800px). Its header and tabs stay outside the independently scrolling body. Safe-area padding applies on small screens.

## Elevation & Depth

Working surfaces are flat: white, pale tonal fills and one-pixel separators provide hierarchy. Floating filters, previews and the mobile rail use the shared shadow (`0 12px 40px #172b3a1f`); the Trial dialog uses a left-facing shadow (`-16px 0 48px #172b3a1c`). Modal and mobile-rail backdrops use translucent slate (`#172b3a33`). Sticky desktop columns use one-pixel side shadows as dividers, removed on small screens. These depth values live in the sidecar because they are outside the frontmatter schema.

There are no automatic transitions or keyframe animations in the stylesheet. The reduced-motion media rule sets scrolling to `auto`.

## Shapes

Compact, gently rounded rectangles distinguish working surfaces, buttons, fields and badges. The frontmatter records the observed corner vocabulary. Larger regions use the surface radius; floating previews use the popover radius. The full-height Trial dialog remains square. Borders are generally (1px); active tabs use a (2px) underline. Do not inflate badges or turn dense records into rounded cards.

## Components

### Buttons and fields

Secondary buttons use white surfaces and stronger control borders; primary buttons use teal with white text and a deeper teal hover (`#115e59`). Buttons are regular-weight, compact and label-led, with inline stroke SVG icons where needed. Icon controls have accessible names. Disabled buttons reduce opacity to (0.45). Native fields retain keyboard behavior. Visible focus uses an accent outline (3px) offset by (3px); grouped search fields use a (2px) focus-within outline.

### Navigation and badges

The selected Batch uses a pale teal fill. View links and drawer tabs use an accent underline and restrained emphasis. Status badges are compact text labels with paired semantic fills and inks. Neutral states remain distinct from success and failure.

### KPI and table containers

KPI cards and table containers share white backgrounds, quiet borders and the surface radius. KPI values carry their scope and denominator. Task rows show distributions; Trial rows show one execution's states. Loading is announced with a status region and static skeletons; empty results have a recovery action; errors carry nearby messages and Retry where supported.

### Trial previews and Session links

A bounded trigger opens a portal-based full-content preview without changing row height. Output previews expose a Trial selector. Session destinations are selected per Trial and label that identity. Hover/focus inspection is supplemented by explicit activation for keyboard and touch use. Trial markers remain small tabular identifiers, not aggregate Task values.

### Investigation dialog

Trial-wide Duration, input/output tokens and Capture appear once beside Execution/Assessment in the persistent header, not inside tab bodies. Per-turn and comparison metrics retain their distinct scopes. Scoring uses alternating teal/blue/violet/slate evaluator title surfaces; evaluator ID and status text remain explicit. Assertion disclosures separate configured rules (only an unambiguous exact-name match), recorded reasoning and lazily loaded evidence. Identity tones never encode pass/fail.

The Trial drawer is a native modal `dialog` opened with `showModal()`. It presents Trial identity, separate Execution/Assessment/Result badges, Trial navigation, and Diagnosis, Trace, Input & output, Scoring and Evidence tabs. Diagnosis shows recorded findings and source-linked execution context. Missing references are stated explicitly. Saved content is mounted through the typed saved-content module and shares the same typography and surfaces.

**The Evidence Rule.** Present recorded findings and source references; do not convert missing evidence into an inferred root cause.

## Do's and Don'ts

### Do

- Do use the local Inter face for English and numerals and system sans fallbacks for Chinese.
- Do retain full Batch scope and denominators beside aggregate metrics.
- Do identify the selected Trial for Output previews, Session destinations and investigation.
- Do keep Input/Output previews bounded in the table and make full content reachable by focus or explicit activation.
- Do preserve visible keyboard focus and text labels for status.
- Do label synthetic fixture data as Synthetic data and distinguish it from real reports.

### Don't

- Don't merge Execution, Assessment and Result into a single status.
- Don't imply a Task has one aggregate Output or Session destination.
- Don't infer a root cause from absent or unlinked evidence.
- Don't use the warning base color as small warning text; use the implemented warning ink on its paired soft surface.
- Don't add decorative gradients, charts or automatic motion to the investigation workspace.
