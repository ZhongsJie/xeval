# 模型调用测试

一次评估组合一个任务和一个数据集。可以用同一数据集比较采用不同模型或接口的任务。

```sh
uv run xeval run \
  --task examples/model-evals/weather-tool \
  --repeat 1 --concurrency 1
```

`run` 根据 `task.yaml` 的 `kind: model-eval` 选择模型执行器，默认读取同目录的
`dataset.yaml`。通过 `--dataset` 可指定另一份数据集。每次运行在 `.xeval`
（或 `--output` 指定的目录）内创建一个与 Agent 批次格式相同的 UTC 时间目录，
并在其中保存 `report.json`。传入包含多个模型任务包的目录，可在同一报告中比较这些任务。

示例使用已配置的 Chat Completions 网关。运行前将网关认证值设为环境变量
`MODEL_GATEWAY_AUTHORIZATION`，格式为 `Bearer <api_key>`。

## 任务

[task.yaml](weather-tool/task.yaml) 定义 `request.url`、`request.body_template` 和
`output`。URL 填写接口的完整地址，模板路径相对于任务 YAML 所在目录。
[request.json](weather-tool/request.json) 是完整的请求体，可直接填写接口的原生字段，
包括温度、工具定义、描述和参数 Schema。
`output.type` 指定响应解析方式，`output.check: tool_call` 检查响应中是否有同名的
结构化工具调用。评估支持非流式 JSON 响应。

| `output.type` | 常见 URL 路径 | 读取工具调用的位置 | 密钥环境变量 |
| --- | --- | --- | --- |
| `responses` | `/v1/responses` | `output[].name`（`function_call`） | `OPENAI_API_KEY` |
| `completions` | `/v1/chat/completions` | `choices[].message.tool_calls[].function.name` | `OPENAI_API_KEY` |
| `messages` | `/v1/messages` | `content[].name`（`tool_use`） | `ANTHROPIC_API_KEY` |

可用 `--api-key-env` 指定其他密钥环境变量，用 `--anthropic-version` 指定
Messages 请求的 API 版本。

## 数据集

[dataset.yaml](weather-tool/dataset.yaml) 为每条输入定义 `id`、`variables` 和
`expected_tool`。可在同一层级添加可选的 `label`（非空字符串），用于报告展示和搜索。
Body 模板中的 `{{ name }}` 或 `{{ item.name }}` 读取该条数据
的变量。模板中的占位符使用 JSON 字符串语法，例如 `"temperature": "{{ temperature }}"`。
占位符独占一个值时保留原始 JSON 类型，例如数据集中的 `0.2` 会作为数字发送，
数组变量可直接填入 `messages`。
占位符嵌在字符串中时替换为文本。整个数据集的模板会在首个请求发出前完成校验。

## 运行与结果

`--repeat` 设置每条输入的运行次数，`--concurrency` 设置整批请求的并发上限，
默认值均为 1。JSON 报告包含任务和数据集 ID，以及每次运行的输出、工具调用、轮次和
`passed`、`failed` 或 `error` 判定。省略 `--output` 时，报告写入标准输出。

退出码为 0 表示全部通过，1 表示有评估失败或请求错误，2 表示配置或报告写入错误。

## Web 报告与 Excel

使用 `xeval run` 时加上 `--excel report.xlsx` 可额外导出 Excel。
独立的 `xeval model-eval` 命令仍接受 `--output report.json` 指定 JSON 文件。运行 `uv run xeval report` 后，在报告工作台的 **Model evaluations**
入口切换到左侧报告列表。在刷新旁点击 **Download Excel** 图标即可下载。工作台通过
`--source` 指定报告目录，默认扫描 `.xeval`。

也可以直接定位一个 JSON 文件。该命令仍打开同一个工作台，可切回原有批次报告。

```sh
uv run xeval report --model-eval ".xeval/<batch-id>/report.json"
```

报告默认打开 **Tasks**，展示任务和输入统计。切到 **Trials** 可按列搜索，使用
**Columns** 选择显示的列，点击眼睛图标打开输出抽屉。耗时统计包括批次经过时间、
每轮请求耗时、平均耗时和 P95，旧报告缺少耗时的记录不计入平均值和 P95。

Excel 包含 `Summary`、`Tasks`、`Inputs`、`Trials` 和 `Responses`。通过率为通过
次数除以总次数，错误计入分母。

## 自定义请求 Header

在任务的 `request.headers` 中配置固定值或引用环境变量：

```yaml
request:
  url: https://gateway.example.com/v1/responses
  body_template: request.json
  headers:
    X-Gateway-Route: evaluation
    Authorization:
      env: MODEL_GATEWAY_AUTHORIZATION
```

环境变量提供完整的 Header 值。上例的值应包含 `Bearer` 前缀。自定义 Header
按名称覆盖默认值，名称匹配不区分大小写。引用的环境变量不存在或为空时，评估会在
发送请求前报错。请求 Header 本身不会写入评估报告。

## 用 CSV 批量维护案例

同一任务有大量输入时，可以在 `dataset.yaml` 中引用 CSV，把公共变量集中配置：

```yaml
id: weather-prompts
csv: cases.csv
defaults:
  model: example-model
  temperature: 0.0
```

```csv
id,label,prompt,expected_tool
shanghai,上海天气,查一下上海天气,get_weather
beijing,北京天气,查一下北京天气,get_weather
```

CSV 路径相对于数据集 YAML。可以用 Excel 或其他电子表格工具批量编辑，再保存为 CSV UTF-8。
`id` 和 `expected_tool` 为必填列，`label` 可省略，其余列用作请求模板变量。非空单元格
以文本覆盖同名默认值，空单元格沿用默认值。需要数字、布尔值或数组时，可在 YAML
的 `defaults` 中保留类型，每条案例需要不同的结构化值时则使用内联 YAML 格式。

将上述文件放到任务目录，原有 `xeval run --task PATH` 命令会自动使用它。也可以用
`--dataset path/to/dataset.yaml` 切换数据集。CSV 格式错误和重复输入 ID 会在请求模型前报告。

表头与任务字段名称不同时，在 `dataset.yaml` 中添加平铺的 `columns` 映射。
左边是 CSV 表头，右边是任务使用的字段名：

```yaml
id: weather-prompts
csv: cases.csv
columns:
  案例编号: id
  案例名称: label
  用户问题: prompt
  预期工具: expected_tool
defaults:
  model: example-model
  temperature: 0.0
```

```csv
案例编号,案例名称,用户问题,预期工具,备注
shanghai,上海天气,查一下上海天气,get_weather,内部核对
```

有 `columns` 时只读取映射中的列，例如上面的 `备注` 不参与执行。每个目标字段只能
对应一个表头，且映射必须提供 `id` 和 `expected_tool`。`prompt` 对应请求模板中的
`{{ prompt }}`。运行时先校验映射和输入，再渲染请求模板；缺少模板变量时会显示数据集
和案例 ID。省略 `columns` 时直接使用表头作为字段名。
