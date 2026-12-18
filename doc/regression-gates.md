# Suite、结果对比与回归门禁

本页描述当前实现：先固定评测范围，执行生成独立批次，再离线比较并应用门禁。
compare/gate 不连接 Agent 或评分模型，不修改输入产物。门禁结论不代表统计显著性或发布批准。

## 固定 Suite

在 examples/suites 目录维护 YAML，避免把 Suite 文件混入 Task 目录：

```yaml
---
kind: suite
id: person-smoke
name: 人员查询冒烟集
version: "1"
owner: agent-team
purpose: smoke
tasks:
  - id: demo-directory-lookup
    path: ../demo/synthetic-directory-lookup
```

id、version、owner、purpose 与非空 tasks 必填。version 使用字符串；purpose 为
smoke、regression 或 capability。每个成员声明唯一 Task ID 和来源 path。
path 相对 Suite YAML 所在目录解析，支持单文件、Task package 或分组目录；
完整校验对应来源后精确选择 ID，不从多个目录悄悄收集同 ID 的第一条任务。
缺失成员、重复 ID、非法 Task 或模板在运行前报错。

```sh
uv run --frozen xeval suite validate examples/suites/demo-smoke.yaml --json
uv run --frozen xeval suite show examples/suites/demo-smoke.yaml --json
uv run --frozen xeval run --suite examples/suites/demo-smoke.yaml --config xeval.toml --repeat 3 --json
```

run 必须显式指定 `--task PATH` 或 `--suite FILE`，两者互斥且必须指定一个。
`--task` 接受 Task 文件、package 或目录，并支持 --tag；`--suite` 只接受 Suite YAML。
不再接受位置路径，也不按文件内容或目录推断来源类型。旧命令 `run PATH` 需迁移为
`run --task PATH`；原自动识别的 Suite 文件需改为 `run --suite FILE`。
正式 Suite 不接受额外 --tag 筛选，防止固定范围被悄悄缩小。需要不同范围时定义另一份 Suite。
Suite 不内嵌连接、凭据或动态执行代码。

每批保存 suite.json，含定义与解析后的 Task 指纹；experiment.json 和 summary.json
中的 experiment.suite 同时保留定义。任务内容变化仍改变 Task/Suite 内容指纹，
版本号不能掩盖内容变化。Task 顺序、owner、name 或来源路径调整不改变内容可比性；
Suite id、version、purpose 改变会阻止受控比较。内容原地改变不会自动递增维护者声明的版本。
只有一边有 Suite 定义时 suite 为未知控制；两边都没有时兼容已有批次。

## 比较基线与候选

显式填写两次运行的 experiment 身份和环境控制条件，见 [实验身份](evaluation-workflows.md#实验身份与可比性)。

```sh
uv run --frozen xeval compare .xeval/BASELINE .xeval/CANDIDATE \
  --variable target_version --json --output reports/comparison.json
```

保留原有顶层 status、variable、differences、unknown；新增：

- quality_status：regressed、improved、mixed、unchanged、insufficient_evidence 或 not_comparable。
- tasks：逐 ID 对齐，显示 regressed/recovered/unchanged/inconclusive/definition_changed/added/removed。
- baseline/candidate：各任务 planned/started/passed/failed/unknown、执行/评分状态分布、
  每个 Grader 的平均分与覆盖、平均 Trial 执行耗时和 Agent/评分模型 Token。
- delta 与 score_delta：候选减基线；耗时单位秒，Token 比较使用每 Trial 均值，
  不把 repeat 更多产生的总用量误报为单次成本增加。
- aggregate：全部启动试次加权指标；macro_pass_rate：Task 等权通过率。
- experiments：两边声明的完整实验 manifest，便于追溯差异。

通过率分母为 started，unknown 比例分母为 planned。unknown 包括执行/评分不完整、
indeterminate、not_evaluated 以及未启动试次。确定失败与基础设施异常分别展示。
Token 缺失保留 null，并显示覆盖数；只有全部启动试次上报时才提供可比较的用量均值。
未调用模型的已捕获试次，其模型 Token 为已知零。分数覆盖不足时不输出平均分。
跨 Task 不汇总同名 Grader 的分数，避免把不同 rubric 混合。

任务内容/评分指纹不同、成员增删或实验条件未知时，数值差异仅作描述，不输出质量提升结论。
采样未完成、结论不确定或输入为 regrade 时，quality_status 为 insufficient_evidence。
完整、可比的独立 run 按 Task 通过率升降标记退步和恢复；分数变化单独展示，
不把有限样本的观察变化声明为统计显著改善。

compare 退出码保持原合同：可比为 0，差异/未知为 1，配置/读取错误为 2。
即使观察到退步，可比批次的 compare 仍返回 0；需要质量判定时使用 gate。

## 声明门禁

示例 [examples/gates/regression.yaml](../examples/gates/regression.yaml)：

```yaml
---
schema_version: 1
min_pass_rate: 1.0
max_unknown_rate: 0.0
max_regressed_tasks: 0
min_trials_per_task: 3
critical_tasks: [demo-directory-lookup]
max_mean_duration_increase_ratio: 0.2
max_mean_agent_tokens_increase_ratio: 0.2
max_mean_model_tokens_increase_ratio: 0.2
```

除 schema_version 外均可省略。默认要求全部通过、无 unknown、无退步任务，
每 Task 两边至少各一次；critical_tasks 缺省为空，资源增长限制缺省不启用。
示例要求各至少三次，关键任务的所有计划试次都通过，均值资源增长不超过 20%。
关键 Task ID 不在候选范围中属于配置错误，不会忽略。

```sh
uv run --frozen xeval gate .xeval/BASELINE .xeval/CANDIDATE \
  --policy examples/gates/regression.yaml --variable target_version \
  --output reports/gate.json --json
```

门禁先检查可比性，再检查独立样本、每 Task 的计划完成度和最低样本数。
同一批次或重用相同 Trial ID、regrade、未启动试次、基线 unknown 都不能通过证据前提。
候选 unknown 可以通过显式 max_unknown_rate 容忍，但仍保守地计为未通过；
max_regressed_tasks 按观察通过率下降计数，不把 unknown 当成功。
资源门禁要求两边覆盖完整；零基线只允许与已知零比较，零到正数无法给出有限增长比例，
返回证据不足。框架不内置目标价格或未经确认的业务门槛。

输出包含完整 policy、逐项 checks、原因、actual/limit 与 comparison：

| status | 退出码 | 含义 |
| --- | --- | --- |
| passed | 0 | 所有前提和配置阈值满足 |
| failed | 1 | 有足够输入，但阈值未满足 |
| insufficient_evidence | 1 | 样本、独立性、基线结论或所需指标覆盖不足 |
| not_comparable | 1 | 实验条件不同或未知 |
| 配置/读取错误 | 2 | 无效输入；诊断写 stderr，不输出伪造结论 |

证据前提不满足时优先标记证据不足，而不是将基础设施问题归为 Agent 质量退步。
--output 对有效的通过、失败、阻断结果都保存 JSON；无效输入不写报告。
输出必须位于源批次目录之外，不能覆盖输入摘要、产物或 policy。

## CI

[ci.yml](../.github/workflows/ci.yml) 在 push、PR 和手动触发时执行 Python/前端检查、
Suite 校验和本地模拟 smoke，然后将两份独立结果交给可复用门禁。
模拟 smoke 验证框架流程，不代表真实 Agent 的业务能力验收。

可在本地重现数据生成与门禁：

```sh
uv run --frozen python -m tests.ci_smoke /tmp/xeval-smoke
uv run --frozen xeval gate /tmp/xeval-smoke/baseline /tmp/xeval-smoke/candidate \
  --policy examples/gates/regression.yaml --variable target_version \
  --output /tmp/xeval-smoke/gate.json --json
```

真实评估由调用者显式运行，并在同一次 GitHub workflow 中上传两份命名 artifacts；
每份 artifact 根目录需要 summary.json。可复用工作流不依赖原始证据文件，不重放或重新评分：

```yaml
jobs:
  regression:
    needs: evaluate
    uses: ./.github/workflows/regression.yml
    with:
      baseline-artifact: baseline-results
      candidate-artifact: candidate-results
      policy: examples/gates/regression.yaml
      variable: target_version
      report-artifact: business-regression-gate
```

[regression.yml](../.github/workflows/regression.yml) 下载本次 workflow 的两个 artifacts，
运行 gate，并在有效失败时仍上传 JSON。配置或下载失败的诊断保留在 job 日志。
不传 variable 的变化可用空字符串；复用多次时为 report-artifact 指定不同名称。
实现采用 GitHub 官方 [artifact 传递](https://docs.github.com/en/actions/concepts/workflows-and-actions/workflow-artifacts)
及 [复用 workflow](https://docs.github.com/en/actions/sharing-automations/reusing-workflows) 机制。

框架 CI 没有真实凭据，不隐式运行付费模型；真实业务环境准备与调用授权由实际评估 workflow 管理。
