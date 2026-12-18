# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

AI developers, Agent engineers and evaluation-platform users inspect saved Agent/LLM evaluations and repeated executions.

## Product Purpose

xeval is an evaluation harness. Its report workspace helps users identify failed or inconsistent Tasks, inspect the relevant Trial, and trace recorded assessment findings to execution events and original evidence. Success means understanding a recorded failure and the decision that needs investigation, without treating an unsupported inference as fact.

## Operating Context

Evaluation Batch → Task → Trial → Execution Trace → Assessment Result. A Batch can contain 100 Tasks with five Trials each. One Task can have multiple Graders. The existing report server reads saved artifacts on loopback; the packaged report must remain usable offline without a Node runtime.

## Capabilities and Constraints

- Task aggregation, Trial filtering and complete-set sorting, independent Execution/Assessment/Result states, selected-k reliability, recorded Grader results, assertions and evidence links already exist.
- Task metrics use the full started sample set; input/output token means remain independent and display as input/output. Unknown is distinct from zero and failure.
- Every Trial opens in a drawer. Task input/output previews must not increase table row height; longer content is revealed on hover/focus or explicit activation.
- The Human confirmed on 2026-11-03 that Output previews and external Session destinations are selected per Trial. They must not imply a single aggregate output or session for a Task.
- The Human permits a frontend framework. Preserve existing public API behavior; additive bounded read projections may support the new interface. No execution, regrading, editing, or invented root-cause attribution is authorized by this UI work.
- Session links use the configured HTTP(S) template and safely encoded session identifier. Evidence stays within the chosen report source.

## Brand Commitments

The product name is xeval. Generated UI labels are English; original prompts and Agent evidence retain their original language. The Human specified a new light palette and Inter for English/numerals, with a system sans fallback for Chinese. The previous report's visual design is explicitly rejected as a design reference.

## Evidence on Hand

`CONTEXT.md`, `doc/report-viewer.md`, persisted local reports and offline synthetic evaluation fixtures. No new customer claims, performance trends, model costs, or automatic explanations of Agent intent may be fabricated.

## Product Principles

- Show the scope and denominator of every aggregate.
- Keep execution facts separate from assessment processing and evaluation conclusions.
- Make conclusions traceable to actual recorded evidence.
- Preserve investigation context across filtering, pagination and Trial navigation.
- Reserve table space for scanning, and drawer space for explanation.

## Accessibility & Inclusion

Keyboard-operable tables, previews and drawers; visible focus; semantic text for statuses; responsive layouts. The requested palette's muted text and warning color require suitable contrasting surfaces rather than assuming every color is valid for small text.
