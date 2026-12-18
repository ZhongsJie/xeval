# 工具调用验证、实验身份与离线重评

本页描述当前可用功能。Task 与产物只按当前模型解析，不增加历史格式分支。

## 工具调用规则

`tool_called.config` 在只给 tool 时仍表示调用存在性；根据任务需要显式增加约束：

```yaml
kind: tool_called
name: Searches the requested person successfully
config:
  tool: oa-search
  arguments:
    type: {equals: user}
    keyword: {equals: 李伟}
    reason: {exists: false}
  count: {min: 1, max: 1}
  match: any
  result:
    status: success
    output:
      records: {non_empty: true}
```

字段合同：

| 字段 | 含义 |
| --- | --- |
| tool | 显式别名映射后的工具名 |
| arguments | 同一次调用 input 内的字段条件，条件间为 AND |
| alternatives | 非空参数条件集合列表，集合间为 OR；仍需满足 arguments |
| count.min / count.max | 所有选定同名调用的总次数，包含参数错误的调用；默认 min=1，无上限 |
| match | any / all / first；默认 any，对选定调用的参数与结果应用量词 |
| result.status | 关联工具结果明确报告的 success / error；默认 success |
| result.output | 关联工具结果 output 内的字段条件 |
| turn_index | 可选，限定从 1 开始的输入轮次 |
| scope | 可选，root / subagent；未指定时检查两者 |

需要检查参数合法替代集合时，例如：

```yaml
alternatives:
  - member_names: {equals: [李伟]}
  - member_ids: {equals: [test-user-1]}
```

禁止调用可写 `count: {min: 0, max: 0}`，此时不能同时要求参数或结果。
路径、equals、contains、exists、type 等条件与 event 规则保持相同 JSON 语义。

参数不从不同调用拼接。结果按 session、输入轮次、远端 turn ID、scope、
parent_call_id 和 call_id 关联；无 ID、无结果、多结果、调用 ID 冲突、结果早于调用、
工具名不一致或结果状态 unknown 均不能证明成功。

后端 `error: false` 是 x-agent 的明确工具结果成功标记，`error: true` 为失败；
缺少状态时保持 unknown，不从 output 中的“成功”或“失败”字样猜测。
工具状态成功也不自动证明真实业务 Outcome。

计数上限和 all 需要完整采集；断流或坏帧可能隐藏额外调用时返回 indeterminate。
已观察到超过上限或明确违反 all 的调用，可直接失败；无上限的 any 有充分证据时可通过。
first 遇到更早的坏帧时无法确定位置。精确计数对已声明的停止评估区间生效，
不声明停止之后未采集的活动。

可运行的成对正例位于 [examples/tool-call-validation](../examples/tool-call-validation/README.md)。

## 实验身份与可比性

每批运行在发送 Agent 请求之前保存 experiment.json；summary.json 同时保留 manifest。
内容包括：Task 内容与固定模板指纹、稳定任务集合指纹、脱敏连接/行为配置指纹、
目标身份指纹、工具定义指纹、评分配置/实现/政策指纹，以及 repeat/concurrency。

Task 和 Suite 内容哈希不依赖任务遍历顺序；改变 prompt、断言、参考标准或模板内容
会改变相关指纹。Task tags 为分类元数据，不参与指纹；按标签筛选改变任务集合时，
Suite 指纹仍随任务集合变化。认证 Token 与私有 header 值不进入快照或指纹。
若身份/租户影响业务行为，应单独声明脱敏的 identity，而不是依赖凭据变化区分实验。

在运行 TOML 中可显式声明：

```toml
[experiment]
target_version = "agent-build-123"
tools_version = "tools-2026-10-31"
environment_version = "fixture-v3"
identity = "test-user-role-a"
clock = "2026-10-31T00:00:00+08:00"

[experiment.tool_definitions.oa-search]
description = "Search test directory entries"
parameters = { type = "object", properties = { keyword = { type = "string" } } }
```

这些是操作者声明，不是从 URL 推断的版本；工具定义应填当前实际定义，
clock 应标识受控业务时间条件。无法确定的字段省略，保持 unknown。
不要为了让比较通过而填入未经验证的版本。

```sh
uv run --frozen xeval compare .xeval/baseline .xeval/candidate --json
uv run --frozen xeval compare .xeval/baseline .xeval/candidate \
  --variable target_version --json
```

比较输出 comparable / not_comparable / unknown，同时列出差异和未知条件。
默认所有控制条件必须已知且相同；显式 variable 允许 target_version 或 tools_version
作为本次变化，其他控制仍需一致。改变工具版本时允许工具定义随之变化。
重复次数是样本量，可不同；执行并发是控制条件，必须一致。
退出码：comparable 为 0，差异或未知为 1，配置/读取错误为 2。
compare 还输出逐 Task 的通过率、评分、耗时和用量变化；质量退步本身不改变该退出合同。
需要 CI 质量判定时使用 gate。固定 Suite、对比分母与门禁阈值详见 [回归门禁](regression-gates.md)。

实验身份与指纹保存在批次摘要，可用 `xeval report show BATCH --json` 查询。
前端按批次展示执行与重评分结果；跨批次可比性由 compare 判断。
可比性不等于统计显著改善或发布批准。

## 离线重评分

```sh
# Saved Trial or batch; configuration defaults to ./xeval.toml.
uv run --frozen xeval regrade .xeval/BATCH/TRIAL --json
uv run --frozen xeval regrade .xeval/BATCH --json

# Change graders while retaining the original Task ID, input and stop/interaction policy.
uv run --frozen xeval regrade .xeval/BATCH --tasks revised-tasks --json

# Override configuration; the TOML may contain only evaluation_model.
uv run --frozen xeval regrade .xeval/BATCH --config scoring.toml --json
```

`--tasks` 可以只替换选中批次中的部分 Task；每个替换定义必须只改变 graders。
默认从保存快照恢复原模板；不要求原任务目录仍然存在。
默认读取当前工作目录的 xeval.toml，--config 可指定其他文件；文件缺失或无效返回 2。
只读取评分节，不要求 Agent 设置；纯规则任务可以使用不含 evaluation_model 的 TOML。
纯规则重评不调用模型服务；模型重评读取 evaluation_model，可能调用计费评分服务。
始终不连接目标 Agent。不接受重新发送输入或从目标补采证据。

交互终端显示按已保存 Trial 推进的进度条，包含当前任务、完成数、耗时和预计剩余时间。
进度发送到 stderr，非终端不显示；--json 的 stdout 始终为可解析的 JSON。
取消时关闭进度显示并保留部分评分报告，不把未开始的 Trial 算作已完成。

每次评分追加到原 Trial 的 `assessments/<new-id>/`，保留模板、请求、实现版本和源证据摘要。
原 execution、transcript、原评分、result.json 和批次 summary.json 均不覆盖。
独立报告默认保存在 `<SOURCE>/regrades/regrade-<id>/`；文件形式输入以父目录为 SOURCE。
`--output` 可指定报告根目录。报告通过相对 artifact_path 指向原 Trial，
展示新评分规则与结果，原始输入和 Agent 输出仍来自已捕获证据。

只对选择的已捕获 Trials 评分，未启动任务不会被伪造为已运行。评分取消保留执行状态、
保存已完成评分并停止剩余评分；退出 130。明确评分失败或未知返回 1，配置错误返回 2。
重评报告不计为新的 Agent 执行，也不与原结果合并成独立重复样本。

## 条件语义与指纹版本

条件序列化保留显式谓词，未配置与 equals:null、contains:null、false 分别表达不同规则。
新实验 manifest 的 fingerprint_version 为 explicit-predicates-v1；旧记录没有版本时，
compare 保留 unknown，并列出 fingerprint_version，不将其当作已校验的可比实验。
此修正会改变含条件 Task/Grader 的内容指纹，不改写历史执行或旧评分。
若旧评分快照已将未配置谓词与 null 混合，无法可靠恢复其显式性；本版不猜测迁移，
可保留原记录并重新执行原 Task 生成新产物。

重评分会在写入前核对摘要与所有源执行的身份，拒绝误关联和重复来源。
compare/regrade 的损坏摘要读取失败返回 2，评估失败或不可比/未知仍返回 1。
