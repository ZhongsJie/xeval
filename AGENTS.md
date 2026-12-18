# Repository instructions

## Code language

Use English for identifiers, docstrings, comments, CLI messages, progress labels,
and generated report labels. Preserve user-provided prompts and original Agent
evidence in their original language. Documentation may use Chinese.

## Python coding standard

Before adding, modifying, refactoring, or reviewing Python under `src/`, `tests/`,
or repository Python tooling, read and follow the
[Python coding standard](doc/python-coding-standard.md).
It is the repository authority for naming, imports, typing, complete docstring
coverage, async/resource contracts, and required verification. Its explicit local
adaptations take precedence over the linked Google style guide. Keep these rules
self-contained in the repository rather than relying on locally installed skills.

## CodeGraph

Prefer the configured CodeGraph tools for structural questions: context/explore
for an area, search for symbol definitions, callers/callees for dependencies,
trace for complete flows, and impact for change reach. Use native text search for
literal strings or within files already identified. Trust fresh index results;
read only files flagged as pending sync when the index is stale. If CodeGraph
reports that the repository is not initialized, ask before running
`codegraph init -i`.

## Example layout

Store YAML cases under `examples/`, grouped by type. Preserve a separate
directory for each Task case, with its `task.yaml` and owned resources together.
Reuse the existing Task, demo, interaction and tool-validation type directories;
keep offline fixture cases in `examples/fixtures/`, Suite definitions in
`examples/suites/` and gate policies in `examples/gates/`. Update relative
references, tests and CI when moving cases. Internal runtime templates and
tool/CI configuration are not example cases.

## Commit messages

Every commit subject must use `type(module): content`, with exactly one of
`feat`, `chore`, `fix`, or `refactor` as the type. The module is required and
identifies the primary affected area, such as `report`, `evaluation`, `cases`,
or `config`. Write a concise English description of the resulting change.
Use `feat` for new behavior, `fix` for corrections, `refactor` for restructuring
without behavior changes, and `chore` for maintenance, documentation, or tooling.
For example: `fix(evaluation): assess all turns in conversation tasks`.
Apply this format when creating, amending, or rewriting commits; validate the
subject before committing. Rewriting published history or force-pushing requires
explicit user authorization for that scope.
