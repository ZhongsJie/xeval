# 声明式评估模板

LLM 评分由 YAML 模板声明，统一使用本项目的公开观测模型，不解释具体 Agent
原始字段。HTTP 客户端只接收渲染后的 EvaluationRequest，不依赖 Task 或 Agent 协议。
设计参考本地 autoevals 的 prompt/choice_scores 声明及 deepeval 的分维度指标；

## 内置评估器

Task 的 `graders` 中配置 `type: llm` 和 `evaluator`：

```yaml
graders:
  - id: completion
    type: llm
    evaluator: TaskCompletion
    threshold: 0.8
    reference: The task-specific expected deliverables and supporting facts.
  - id: factuality
    type: llm
    evaluator: Factuality
    threshold: 0.9
    reference: The reviewed authoritative reference facts.
```

以上为配置片段，reference 需要按任务填写，不会自动加入现有案例。
多个评估器分别产生 Grade，全部通过且执行完成才算 Trial 通过。

| evaluator | 评估维度 | 必需观测/配置 |
| --- | --- | --- |
| TaskCompletion | 目标与观测结果的完成程度；调用工具不等于完成 | input、output、transcript、终态 |
| GoalAccuracy | 用户可见回答是否准确、完整地满足目标 | input、output；只评价可见回答，不读取隐藏步骤 |
| StepEfficiency | 公开步骤的重复、冗余和必要性 | input、steps、终态；不声称观测到了所有内部操作 |
| PlanQuality | 明确声明的公开计划是否完整、合理、有序 | input、plan；不从执行过程或思考中猜测计划 |
| PlanAdherence | 公开执行是否遵循公开计划，偏离是否有依据 | input、plan、steps、终态 |
| Factuality | 回答事实是否得到参考事实支持 | input、output、reference；不是联网事实核查 |

内置模板统一输出 0–1 分数，默认阈值 0.7，等于阈值通过。
模板中的 criteria 给出具体尺度，可在 Task 的 rubric 中补充业务标准。
confirm 停止只代表任务配置的评估检查点；没有 Agent 终态时，TaskCompletion、
StepEfficiency、PlanAdherence 返回 indeterminate，不将前缀当完整执行。
没有公开计划时，PlanQuality/PlanAdherence 不调用模型，返回 indeterminate。
参考事实不足、环境状态不可观测等情况由模型返回 unknown，不伪造结论。

## 自定义 YAML

每个任务独立管理模板：

```text
my-task/
  task.yaml
  evaluators/
    answer_quality.yaml
```

`task.yaml` 中声明：

```yaml
id: policy-answer
name: 制度咨询｜查询制度 → 返回有依据的说明
input:
  turns:
    - prompt: 请说明制度要求

graders:
  - id: answer-quality
    type: llm
    evaluator: Custom
    template: evaluators/answer_quality.yaml
    threshold: 0.8
    reference: 此处填写经过审核的事实依据。
    parameters:
      response_language: 中文

interactions: []
```

该示例不默认停止 confirm；交互策略需要按具体任务确认。
模板相对 task.yaml 所在目录解析，不依赖命令执行目录，不允许跳出任务目录。
运行前会读取并验证模板，固定该批次使用的内容；无效路径、变量、类型在执行前报错。

`evaluators/answer_quality.yaml`：

```yaml
---
name: AnswerQuality
version: "1"
description: Reference-grounded response quality.
required: [input, output, reference]
criteria: |
  Evaluate relevance, factual support and requested language.
  Score 1 for a directly relevant response fully supported by the reference,
  0.5 for material omissions or unsupported details, and 0 for contradiction.
  Return unknown when the reference cannot establish the relevant facts.
prompt: |
  Task: {{input}}
  Visible response: {{output}}
  Reference facts: {{reference}}
  Requested language: {{parameters.response_language}}
  Scoring criteria: {{criteria}}
```

可用变量：input、output、transcript、steps、plan、reference、execution、criteria、
parameters 和 parameters 下的字典路径。`criteria` 必须在 prompt 中引用。
值以 JSON 编码代入；模板中的字符串不需要再加引号。只进行一次替换，观测文本中
出现的 `{{...}}` 不会再次展开。不支持循环、条件语句、函数或对象属性访问。
`required` 声明不能为空的观测字段，且必须被 prompt 引用；所需观测缺失时不发请求。
`requires_terminal: true` 可额外要求观测到 Agent 终态。
只向模型发送 prompt 引用的数据；parameters 只有被引用的值才发送。

## 分类结果映射

类似 autoevals，可将具体评分选项写进 YAML，由程序完成分数映射：

```yaml
---
name: ReferenceConsistency
version: "1"
description: Classify reference consistency.
required: [output, reference]
criteria: |
  Select supported for reference-supported claims, partial for material gaps,
  and contradicted for claims contradicting the reference.
  If the reference cannot settle the claims, return unknown.
prompt: |
  Response: {{output}}
  Reference: {{reference}}
  Criteria: {{criteria}}
choice_scores:
  supported: 1.0
  partial: 0.5
  contradicted: 0.0
```

数值型返回：`{"status":"scored","score":0.9,"reason":"..."}`。
分类返回：`{"status":"scored","choice":"supported","reason":"..."}`。
无法评分时，分别使用 unknown 和 null score/choice。未知标签、越界分数、额外字段或
格式错误均为 indeterminate；不会接受模型自行改写 choice_scores。

## 统一观测与证据

适配器先把协议事件转换为 Event：消息角色、snapshot/delta、工具调用与结果、
handoff、交互问题及明确的公开 plan。当前 x-agent/workstation 的公开计划映射为
`type: plan` 下的字符串 steps 列表；没有该事件时不假装已有计划。
新增 Agent 适配器只需产出同一合同，无需更改评估器。

EvaluationRecord 只包含 input、output、transcript、steps、plan 和 execution。
工具的业务参数/结果仍保留其 JSON 值，但不会包含原始传输包装、请求凭据、
根用户/system 消息或隐藏 reasoning。委派给子 Agent 的用户消息保留角色与父调用关联。
工具结果仍是未必可信的观测，不能替代环境验证。

### SSE 完整事件与增量剔除

`evaluation_record.json` 与模型模板共用同一个投影，transcript 按观测顺序保存完整事件。
主输入来自 Task；`userInput` 仅选择文本归一化，不转发 agentConfig、envs 等配置。
`scope` 区分 root/subagent，`parent_call_id` 对应触发子任务的父工具调用，
`call_id` 关联工具调用与结果，`source_agent` 保留显式声明的执行 Agent。

| SSE 类型 | 统一事件 / 评估用途 |
| --- | --- |
| chat、contactCard、subagentChat | message 快照；只有根 assistant 消息参与最终输出 |
| userInput、subagentUserText | user message；根输入不重复放入 transcript，子任务输入保留 |
| thinking、subagentThinking | reasoning；只保留服务显式输出的完整内容，不推断隐藏思考 |
| toolUsed、subagentToolUsed | tool_call；工具名称、参数与调用关联 |
| toolResult、subagentToolResult | tool_result；完整结果与调用关联 |
| planUpdate、subagentPlanUpdate、plan | plan；有序标题与对齐的 plan_statuses，子计划不覆盖根计划 |
| handoff | handoff；显式 source_agent/target_agent，不从回复或思考内容猜测 |
| confirm、pendingTool、approvalRequest | interaction；公开问题与选项，停止策略仍由 Task 明确配置 |
| error、end | 错误事实及捕获终态；Token 只读取持久化 end，不累加 chat/thinking usage |

textDelta、delta、streamDelta 不进入评估记录；thinkingDelta、toolOutputDelta 同样剔除。
不把增量再拼成第二份快照，也不在缺失完整 chat 时将部分内容冒充最终输出。
完整 thinking 仅进入选用了 transcript 的模板，不作为执行步骤、计划或最终输出。
根计划采用最新的完整快照，空快照可清空旧计划；steps 不包含 message/reasoning。

streamStart/streamEnd、thinkingStart/thinkingEnd、liveStatus、hook、memoryPrefetch、
memoryOperation、contextCompose、clearBoundary、compactBoundary、cost、streamClosed、
ping 和未知类型只保留在原始 Evidence，不作为评分语义事件。
streamEnd 不结束 Trial，只有带 eventId 的 end 能证明执行终态。
原始 SSE 与归一化增量仍可用于排查和规则检查，不发送给评估模型。

确定性断言统一采用 `kind`、可选 `name` 和必填的强类型 `config`。
`tool_called` 使用 `config.tool`，`text` 使用 `config.contains`，
`event` 使用 `config.where`、`config.match` 和 `config.require`。
`config.match` 默认 `any`，也支持 `first` 和 `all`；`config.where` 可省略，
`config.require` 必须非空。类型专属字段不得平铺在外层，旧格式不兼容；
外层与 config 内的未知字段均会在执行前拒绝。

```yaml
graders:
  - id: routing
    type: code
    assertions:
      - kind: event
        name: First handoff
        config:
          match: first
          where:
            kind: {equals: handoff}
          require:
            source_agent: {equals: orchestrator}
            target_agent: {equals: xquick}
      - kind: tool_called
        config:
          tool: oa-search
      - kind: text
        config:
          contains: completed
```

迁移时将每条断言的类型专属字段原样移入 config，kind 与 name 保留在外层。
Python 构造同样使用 `ToolCalled(kind="tool_called", config={"tool": "oa-search"})`，
或传入对应的配置模型；不提供平铺参数属性或兼容转换。
字段谓词的 equals、type、contains 等语法、评分分母与证据完整性语义保持不变。

确定性断言也使用统一字段：`kind: event` 的 config.where/config.require 可检查
`kind: handoff`、source_agent、target_agent 等；`kind: text` 只检查公开助手输出；
`tool_called` 可通过 arguments/count/result 增加同次调用与关联结果约束，见 [评估工作流说明](evaluation-workflows.md)。旧 raw_event/raw_text 不再支持，不能按厂商 raw 字段评分。
交互响应选择器属于协议控制配置，不作为评分输入。

每个 Trial 保存 `evaluation_record.json`。每个模型 Grade 记录 evaluator、模板定义、
version、SHA256、score、threshold、reason、model 和独立用量；完整渲染请求与回复追加
到 `model_evaluations.jsonl`。原始 Agent 证据仍独立保存用于诊断。
[本地报告前端](report-viewer.md)只读取已有产物，不调用模型。
需要重新评分时使用 [离线重评分](evaluation-workflows.md#离线重评分)。

## 配置与运行

评分模型的连接/headers/凭据仍位于 [统一 TOML 配置](runtime-configuration.md)，
模板不携带 API Key，也不选择另一个服务。现有 inline rubric 是内置 Custom 模板的
简写，include 只控制该简写的输入范围；显式 YAML 模板以内含的变量声明为准。

```sh
uv run xeval validate examples/demo
uv run xeval run --task examples/demo --config xeval.toml --repeat 3
```

正式采用评分标准前，应以人工标注的正反例校准模板与阈值。模型评分不构成对真实业务
状态或评估器可靠性的独立证明。

## 模板命名

内置与项目示例模板统一使用 snake_case.yaml，例如 task_completion.yaml、
plan_adherence.yaml、person_query_quality.yaml。evaluator 标识与模板 name 使用
PascalCase，例如 TaskCompletion。两者由加载器显式映射，文件名不决定评分逻辑。

## 独立评分记录目录

ARCH-FOUNDATION-023 起，执行与评分独立持久化。执行事实保存在 Trial 的
execution.json；本文提及的 evaluation_record.json 和 model_evaluations.jsonl
位于 `<trial>/assessments/<assessment-id>/`。每次重评新建目录，保存完整模板快照、
评分实现版本和内容指纹；原 Task 模板文件删除后，仍可从快照评分。
评分取消单列 assessment_status，不改写 execution_status。旧格式不兼容。

## 工具调用关联规则

完整的 `tool_called.config` 参数、次数、量词、同轮 call_id 关联及证据不足语义，
见 [工具验证、实验比较与重评分](evaluation-workflows.md#工具调用规则)。默认只设置 tool 仍是存在性检查。
