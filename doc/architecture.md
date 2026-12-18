# xeval 架构

更新：2026-11-01，P0-REGRESSION-027。
本文描述当前实现；术语以 [CONTEXT.md](../CONTEXT.md) 为准。

## 设计选择

采用模块化单体、CLI 和本地离线产物。模块按变化来源组织：Agent 协议、
执行生命周期、评分实现、判定政策、持久化格式和 HTML 展示各有独立职责。
暂不引入数据库、动态插件平台、远端调度或通用沙箱。

当前支持 HTTP/SSE Agent、确定性与模型评分、多轮、显式交互、并发、取消和停止条件。
已支持固定 Suite、结果对比与回归门禁；业务环境隔离、独立 Outcome 采集和人工评分尚未实现。
回归门禁只判断显式阈值，不自动批准发布。

## 模块与依赖

| Module | 职责 | 主要入口 |
| --- | --- | --- |
| Domain | 任务、规则、规范化事实、执行与评分记录 | `domain/tasks.py`、`rules.py`、`events.py`、`results.py` |
| Application | 批次调度、执行后评分、只读目录查询 | `application/batch.py`、`scheduler.py`、`trial.py`、`service.py` |
| Execution | 会话、多轮、时限、交互、停止、证据采集 | `execution/lifecycle.py:capture_trial` |
| Adapter | 远端协议、关联标识、重连、规范化、回复封装 | `adapters/base.py:AgentAdapter` |
| Evaluation | 观测投影、评分实现、评分编排、判定与统计 | `evaluation/assessment.py`、`graders.py`、`runners.py`、`policy.py`、`aggregation.py` |
| Storage | 本地格式、当前模型校验、原子写入及追加证据 | `storage/artifacts.py:ArtifactStore`、`storage/evidence.py:EvidenceWriter` |
| Viewer | 固定前端资源、本地只读 HTTP 服务 | `viewer/server.py`、`viewer/static/` |
| Config / CLI | 校验外部输入、构造应用依赖、输出结果 | `config/loading.py`、`runtime.py`、`cli/commands.py` |

Domain 不依赖 HTTP、评分模型或 HTML。Execution 不调用评分器或报告。
Evaluation 不驱动 Agent。Viewer 不发起执行或评分。
Application 是执行、评分和查询的组合位置；评分取消不会改写执行事实。

JSON 字段匹配属于通用规则语义，位于 `domain/matching.py`；停止策略和断言共用，
执行器无需依赖评分实现。`config/agent.py` 保存当前 x-agent 协议族的已解析设置，
Task 发现不再拥有连接设置；未来新协议应新增自己的设置类型和显式工厂映射。

## 执行与评分生命周期

```text
Validated Task + Connection
  -> capture_trial
     -> AgentAdapter
     -> append Evidence / Events
     -> save Transcript + ExecutionRecord
     -> close evidence handles
  -> assess_execution(saved Trial)
     -> load validated artifacts
     -> build one GradingContext
     -> run selected GraderRunner implementations
     -> save independent AssessmentRecord
  -> project_trial
     -> result.json presentation projection
  -> summarize_batch
     -> summary.json
```

`capture_trial` 可单独执行，不需要模型客户端或 HTML。
`assess_execution` 可单独调用，对已有 Trial 评分，不连接目标 Agent。
纯代码评分不需要网络或凭据；模型评分仍需要显式注入评分模型。
CLI 提供 run/regrade/compare/gate、task/suite/grader 查询和固定 report 前端；重评与可比性合同见 [评估工作流说明](evaluation-workflows.md)。

### 执行事实

ExecutionRecord 保存 Trial 身份、Task 指纹、轮次、会话、执行状态、提交接受状态、
停止原因、观测覆盖、耗时和 Agent 用量。成功 end 或明确条件停止不证明业务 Outcome。

每个 Trial 使用一个独立 Session；所有 turns 在该 Session 内按顺序执行。
每轮时限独立重置；整体时限跨轮次持续计时。停止条件优先结束整个 Trial。
终态和交互控制读取规范化字段，不读取 `Event.data`。

执行失败、超时或取消后保存已捕获证据并尝试停止已知会话。
存储失败必须向上传播，不能伪装成 Agent 或评分不通过。

### 独立评分记录

AssessmentRecord 保存独立 ID、来源 Trial、执行内容摘要、评分配置指纹、政策版本、
评分状态和 Grades。每次重评分配新目录，不覆盖执行、旧评分或既有 result.json。
替换评分任务时只允许更换 graders，其余任务定义必须与捕获时一致。

保存模板完整定义、原始内容哈希和来源；重新加载时恢复已固定模板，
不要求任务目录或原模板文件继续存在。

评分服务故障、证据不足和评分取消通过 Grade.issue 区分；意外程序错误记录为
assessment error 并向上传播。无论评分如何结束，已保存 ExecutionRecord 都保持原样。

TrialResult 是 ExecutionRecord 与一次 AssessmentRecord 的展示投影，
不是第二份可变执行事实。评分取消单列 assessment_status，CLI 返回 130，
调度器停止后续试次，但不把已完成的 Agent 执行改成 cancelled。

## 扩展接口

### AgentAdapter

- `open_session() -> SessionContext`：已分配会话包含非空 session_id；
  None 显式声明需要首次提交创建远端会话，不再使用空字符串哨兵。
- `submit(context, prompt) -> SubmissionReceipt`：单次提交，返回明确接受和会话身份；
  SubmissionError 区分 rejected 与 unknown，不自动重发。
- `stream(session)` 与 `normalize(evidence, session)`：保留原始重放，
  输出去重后的规范化事实；每个会话独立维护游标。
- `respond(session, event, response)`：接收规范化 Event，厂商关联 ID 和响应封装留在 Adapter。
- `stop(session)` 与 `aclose()`：停止远端工作及释放调用方拥有的 Adapter。

终态 Event 必须带 terminal_status；交互 Event 必须带 interaction_type。
交互匹配在规范化字段上执行，例如 `input.questions.0.text`、`tool_name`、
`input.approval_type`。`data` 仅用于 Adapter 协议控制和诊断展示。

新增协议应测试：分配后发送失败、接受状态未知、重连重放、跨轮次关联、
交互与停止、取消清理、并发会话隔离。生命周期不应新增厂商字段分支。

### GraderRunner

`run(definition, context) -> Grade`，同时提供明确实现版本。
GradingContext 包含统一 EvaluationRecord、捕获完整性、规范化事件及独立 Outcome。
调用方和实现将这些视图作为只读输入，不修改来源证据。

当前 CodeGraderRunner 与 ModelGraderRunner 共用该接口；调度通过显式映射选择实现。
新增评分实现不需要改执行生命周期。新增声明类型仍需显式扩展任务 schema，
不接受任意 Python 导入路径或动态执行用户代码。

评分编排只负责执行实现和保留取消前的结果；`evaluation/policy.py` 独立拥有
整体判定及 Trial/Task 成功定义。代码与模型评分的差异留在各自 runner。

### Outcome 与环境

当前 Outcome 默认 unknown，作为评分上下文的独立输入。
未来环境观察应先持久化带来源的独立快照，再交由评分器判定；
不把环境准备/清理放进 Agent Adapter 或 GraderRunner。
本次不添加没有真实实现的 Environment Provider 空接口。

## 产物合同

```text
<batch>/
  summary.json
  <trial>/
    config.json
    execution.json
    transcript.json
    evidence.jsonl
    events.jsonl
    interactions.jsonl       # Optional
    stops.jsonl              # Optional
    result.json
    assessments/<assessment-id>/
      config.json
      evaluation_record.json
      model_evaluations.jsonl  # Optional
      assessment.json
```

当前持久化根记录和 JSONL 记录携带 schema_version=1 元数据；读取直接使用当前模型，
不增加历史格式识别、版本分支或专门拒绝逻辑。Task 使用 graders 并明确声明 grader.type。
模型审计和公开评分视图保存在独立 assessment 目录。

ArtifactStore 集中读取与当前模型校验；JSON 完整文档用同目录临时文件、flush/fsync、
原子 replace，失败保留旧目标。原始帧与事件追加后 flush，仍不是事务数据库或
跨文件原子提交；进程硬终止可能留下未完成 Trial，不能将其当作完整结果。

## 判定、统计与报告

`evaluation/policy.py` 定义 all-graders-v1：全部 Grade 通过且执行健康才通过，
明确失败优先于 unknown。未配置 graders 为 not_evaluated。
通过计数还要求 assessment_status=completed。

`evaluation/aggregation.py` 和 `reliability.py` 负责通过率、用量覆盖、
pass@k、pass^k 与 Task 等权统计；前端只展示计算结果。
异常、取消、无法评分样本不从全部启动分母中静默剔除。

每批另存 ExperimentManifest；compare 根据显式实验变量与控制条件判断可比性，
并展示按 Task 对齐的通过率、评分、耗时与用量变化。evaluation/regression.py 负责纯计算，
application/comparison.py 校验保存计数、成员与身份一致性；gate 应用独立的声明式阈值。
Suite 定义由 config/suites.py 解析，domain/suites.py 声明；执行前固定成员、模板与指纹，
定义和指纹同时保存在 suite.json 和 experiment manifest 中。
细节与 CI 接入见 [回归门禁](regression-gates.md)。
前端按批次展示，不合并不同批次的 Task 结论，不输出因果改善或发布结论。

批次执行与重评分只保存数据，不生成 HTML。viewer/server.py 提供固定本地前端和只读 API，
复用 application/queries.py 的查询与当前模型校验。批次索引只读取摘要；列表按页读取有界输入/输出与评分预览，详情与证据按需分页加载。
Task 的 pass@k/pass^k 采用完整批内 all_started 统计，筛选不改变分母；事件详情按记录顺序平铺。
report 每 5 秒发现新完成批次；HTTP 只监听 127.0.0.1，所有文件访问限制在 source 真实目录内。
更多合同见 [报告前端](report-viewer.md)。

## 验证原则

测试穿过实际接口，覆盖现有两类 Agent、第三种无厂商字段的内存协议、
离线重评、模板源删除、评分取消与错误和原子写失败。
架构依赖检查防止 Domain 引入外部 I/O、Execution 引入评分编排或 HTML、
Viewer 引入执行入口。

真实业务 Outcome、评测集校准与真实环境的基线验收仍是后续工作，
不能由框架测试通过推导为已经完成。

## 工具验证、实验比较与重评分

P0-FOUNDATION-024 在既有接口上提供
同次参数/结果关联规则、实验 manifest 和 regrade/compare 命令。
工具规则只检查规范化事件；实验身份由操作者明确声明，缺失保持 unknown。
重评通过 artifact_path 引用原 Trial，新增评分与独立报告，不修改原执行或原结论。
前端区分执行与重评分批次；重评分不作为新的 Agent 执行。
