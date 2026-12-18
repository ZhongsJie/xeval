# xeval

[简体中文](README.zh-CN.md)

xeval runs repeatable evaluations of agents and model APIs. Use it to inspect execution evidence, measure tool selection, and track regressions across versions.

| Workflow | What xeval evaluates |
| --- | --- |
| Agent evaluation | Runs YAML tasks against an agent, records responses and execution events, and scores them with rules and optional LLM graders. |
| Model API evaluation | Sends dataset inputs through a JSON request template and checks structured tool calls against the expected tool. Supports Responses, Chat Completions, and Messages APIs. |

## Install

Use Python 3.11+ and [uv](https://docs.astral.sh/uv/). From this repository:

```sh
uv sync --frozen
uv run --frozen xeval --help
```

## Evaluate an agent

Copy `config/xeval.example.toml` to `xeval.toml` if you do not already have a local config. Set `[agent]` to point to a running agent and configure `[evaluation_model]` for the demo's LLM grader. These services use separate credentials. The other adapter examples and the complete settings are documented in the [runtime configuration guide](doc/runtime-configuration.md).

```sh
uv run --frozen xeval validate examples/demo
uv run --frozen xeval run --task examples/demo --config xeval.toml
```

Validation checks the task and its templates locally. A run sends the task to the agent. Use `--repeat` to collect independent trials and `--concurrency` to limit parallel execution. With `--no-grade`, you can collect evidence first and score it later with `xeval regrade .xeval/<batch-id> --config xeval.toml`.

For regression testing, use a versioned Suite with `run --suite`, compare batches with `xeval compare`, and apply thresholds with `xeval gate`. See the [Suite and regression gate guide](doc/regression-gates.md).

## Evaluate a model API

The weather example uses a Chat Completions gateway. Set the target URL in its task YAML, the model in its request template, and `MODEL_GATEWAY_AUTHORIZATION` to the full authorization header value (`Bearer <api_key>`).

```sh
uv run --frozen xeval run --task examples/model-evals/weather-tool --excel report.xlsx
```

A task with `kind: model-eval` uses its sibling `dataset.yaml` by default. Use `--dataset` to supply another dataset or point `--task` at a directory of model tasks to compare them in one report. See the [model evaluation example](examples/model-evals/README.md).

## View results

```sh
uv run --frozen xeval report
```

The local report workspace reads results from `.xeval` by default. Use `--source results` when runs write to a different directory. Agent reports show inputs, outputs, scores, and execution evidence. The **Model evaluations** view shows per-task, per-input, and per-trial results and offers an Excel download. You can open a specific model report with `xeval report --model-eval PATH/TO/report.json`. See the [report viewer guide](doc/report-viewer.md).

## Documentation and development

- [Examples](examples/README.md), [grading templates](doc/evaluation-templates.md), and [tool checks, comparison, and regrading](doc/evaluation-workflows.md)
- [Documentation index](doc/README.md), [development](doc/development.md), and [Python coding standard](doc/python-coding-standard.md)

Run `make check` for Python lint, formatting checks, and tests. Run `make frontend` to build the report frontend or `make executable` to package a standalone CLI for the current platform.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of conduct](CODE_OF_CONDUCT.md)

[Apache License 2.0](LICENSE)
