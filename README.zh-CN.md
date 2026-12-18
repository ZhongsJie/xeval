# xeval

[English](README.md)

xeval 用于可重复地评估 Agent 和模型 API。你可以查看执行证据、衡量工具选择的准确性，并跟踪版本间的回归。

| 工作流 | 评估内容 |
| --- | --- |
| Agent 评估 | 向 Agent 发送 YAML 任务，记录回答与执行事件，并使用规则或 LLM 评分器打分。 |
| 模型 API 评估 | 用 JSON 请求模板发送数据集输入，检查结构化工具调用是否符合预期。支持 Responses、Chat Completions 和 Messages API。 |

## 安装

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。在仓库目录中运行：

```sh
uv sync --frozen
uv run --frozen xeval --help
```

## 评估 Agent

首次使用时，将 `config/xeval.example.toml` 复制为 `xeval.toml`。在 `[agent]` 中填写已启动的 Agent 地址，并在 `[evaluation_model]` 中配置 demo 所需的 LLM 评分服务。两个服务分别配置凭据。其他适配器示例及完整字段见[运行配置](doc/runtime-configuration.md)。

```sh
uv run --frozen xeval validate examples/demo
uv run --frozen xeval run --task examples/demo --config xeval.toml
```

`validate` 在本地校验任务及模板，`run` 会实际向 Agent 发送任务。用 `--repeat` 设置独立试验次数，用 `--concurrency` 限制并发。也可以用 `--no-grade` 先采集证据，再运行 `xeval regrade .xeval/<batch-id> --config xeval.toml` 补评。

做回归测试时，可以用 `run --suite` 运行固定版本的评测集，用 `xeval compare` 比较批次，再用 `xeval gate` 按阈值判定。详见 [Suite 与回归门禁](doc/regression-gates.md)。

## 评估模型 API

天气示例使用 Chat Completions 网关。请在任务 YAML 中配置目标 URL，在请求模板中配置模型，并将 `MODEL_GATEWAY_AUTHORIZATION` 设为完整认证头值（`Bearer <api_key>`）。

```sh
uv run --frozen xeval run --task examples/model-evals/weather-tool --excel report.xlsx
```

`kind: model-eval` 的任务默认读取同目录中的 `dataset.yaml`。可通过 `--dataset` 指定其他数据集，也可将 `--task` 指向包含多个模型任务的目录，在同一报告中比较。详见[模型评估示例](examples/model-evals/README.md)。

## 查看结果

```sh
uv run --frozen xeval report
```

本地报告工作台默认读取 `.xeval`。如果执行结果写到其他目录，例如 `results`，用 `--source results` 指定。Agent 报告展示输入、输出、评分与执行证据。**Model evaluations** 页面展示任务、输入和每次试验的结果，并提供 Excel 下载。也可用 `xeval report --model-eval PATH/TO/report.json` 直接打开指定报告。详见[报告前端](doc/report-viewer.md)。

## 文档与开发

- [示例](examples/README.md)、[评分模板](doc/evaluation-templates.md)、[工具验证、实验比较与重评分](doc/evaluation-workflows.md)
- [文档索引](doc/README.md)、[开发说明](doc/development.md)、[Python 编码规范](doc/python-coding-standard.md)

`make check` 运行 Python 静态检查、格式检查和测试。`make frontend` 构建报告前端，`make executable` 打包当前平台的独立 CLI。

[贡献指南](CONTRIBUTING.md) · [安全报告](SECURITY.md) · [行为准则](CODE_OF_CONDUCT.md)

[Apache License 2.0](LICENSE)
