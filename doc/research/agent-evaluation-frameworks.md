# Agent 评估框架源码调研

调研日期：2026-10-29。本文为架构设计的证据材料，不表示下述建议已在 xeval 实现。调查对象均为用户提供的本地源码，只读外部仓库；未运行其服务或安装依赖。文章方法论由主架构文档统一讨论，本文重点核对代码边界。

## 调研范围与可复查版本

| Project | Local checkout | Origin | HEAD |
| --- | --- | --- | --- |
| Autoevals | `/Users/zhongsjie/Documents/Repository/Eval-Repository/autoevals` | `git@github.com:braintrustdata/autoevals.git` | `586cc167eb625d84b11581936b1e11619ec0d15a` |
| Harbor | `/Users/zhongsjie/Documents/Repository/Eval-Repository/harbor` | `git@github.com:harbor-framework/harbor.git` | `3095f96e5cc813783dc50c9c7970bc225fb7627b` |
| Phoenix | `/Users/zhongsjie/Documents/Repository/Eval-Repository/phoenix` | `git@github.com:Arize-ai/phoenix.git` | `d5cbcf287e11cdb62fa00ec4525adebd8125efd6` |

读取时三个工作区均无未提交变更。下文使用固定 commit 的 GitHub 源码链接，避免后续主干变化使证据失效。这里只选取和 xeval 最相关的模块，不构成完整功能或性能评测。

## Autoevals：借鉴评分器合同与评分依据

### Autoevals 已核实事实

1. `py/autoevals/score.py:10` 的 `Score` 包含 `name`、`score`、`metadata`；非空分数限定在 0–1，`None` 表示跳过。异常字段被标记弃用，错误交由调用方处理。`Scorer` 提供同步和异步调用入口，具体评分通过抽象方法实现。它是可复用评分库，不是这几个类型本身就构成端到端 Agent 执行系统。[Score / Scorer 源码](https://github.com/braintrustdata/autoevals/blob/586cc167eb625d84b11581936b1e11619ec0d15a/py/autoevals/score.py#L10)
2. `OpenAILLMClassifier._process_response` 校验预期的结构化工具调用，读取选择项和理由，将选择映射为分数，并在 metadata 中保留 choice 与 rationale。无工具调用、错误工具名、空响应都作为异常处理。[分类响应处理](https://github.com/braintrustdata/autoevals/blob/586cc167eb625d84b11581936b1e11619ec0d15a/py/autoevals/llm.py#L262)
3. `LLMClassifier` 提供模板和选择项分数映射；例如 factuality 的 YAML 将题目、参考答案和实际输出作为输入，并为多个关系类别配置不同分值。[分类器入口](https://github.com/braintrustdata/autoevals/blob/586cc167eb625d84b11581936b1e11619ec0d15a/py/autoevals/llm.py#L306)、[factuality 模板](https://github.com/braintrustdata/autoevals/blob/586cc167eb625d84b11581936b1e11619ec0d15a/templates/factuality.yaml#L1)
4. `JSONDiff` 接受独立的字符串和数字比较器，递归比较 JSON；可在不改变总体接口的情况下组合不同的局部评分逻辑。[JSONDiff](https://github.com/braintrustdata/autoevals/blob/586cc167eb625d84b11581936b1e11619ec0d15a/py/autoevals/json.py#L97)

### 从 Autoevals 得出的设计建议

- 定义统一 Grader 输入与结果合同；保留稳定名称、维度、分数、解释和 evidence 引用。先让现有静态断言适配该合同，再接入其他评分器。
- 将 rubric、参考答案和“类别到分数”的映射视为版本化评测定义，避免模型调用代码内混入每道题的评分标准。
- 模型评分必须记录评分模型、版本/可获得的模型标识、rubric 哈希、输入 evidence 引用和调用用量；否则模型变更会被误认为被测 Agent 变更。
- 只借鉴接口和可组合性，不把所有结果压成一个浮点数。xeval 的证据不足应保留 `indeterminate`，评分服务故障应独立记录，不照搬 `None = skipped` 来承载这些语义。
- 暂不默认引入 Autoevals 依赖。未来如接入，使用一个外部 grader 适配层；保持纯静态评分无需模型客户端、API Key 或网络。

## Harbor：借鉴执行、制品和验证的独立生命周期

### Harbor 已核实事实

1. `SingleStepTrial._run` 明确先运行 Agent、上传日志、采集 artifacts，再运行 verifier；shared 与 separate 两种 verifier 环境分别决定 Agent 环境何时停止。Agent 超时/非零退出被记录，并在 finally 中同步输出；verifier 有独立计时。[SingleStepTrial](https://github.com/harbor-framework/harbor/blob/3095f96e5cc813783dc50c9c7970bc225fb7627b/src/harbor/trial/single_step.py#L37)
2. `TrialResult` 同时记录 task checksum、完整 TrialConfig、AgentInfo、Agent 执行结果、VerifierResult、异常与各阶段计时。`failure_cause` 和 `reward_valid` 从异常策略推导，不将“拿到 reward”直接等同于“此测量有效”。[TrialResult](https://github.com/harbor-framework/harbor/blob/3095f96e5cc813783dc50c9c7970bc225fb7627b/src/harbor/models/trial/result.py#L75)
3. `ErrorPolicy` 将失败原因与 retry、grade 策略集中定义，区分沙箱、模型服务、Harbor、预算耗尽、拒绝、verifier 和取消；多个消费者共同使用此分类。[错误策略](https://github.com/harbor-framework/harbor/blob/3095f96e5cc813783dc50c9c7970bc225fb7627b/src/harbor/models/trial/error_policy.py#L14)
4. `Verifier.verify` 在执行前删除旧 reward 文件；reward 解析拒绝空文件和非有限数值。它从环境中的测试执行结果取得评分，而不是将 Agent 自称完成作为证据。[Verifier.verify](https://github.com/harbor-framework/harbor/blob/3095f96e5cc813783dc50c9c7970bc225fb7627b/src/harbor/verifier/verifier.py#L198)、[reward 解析](https://github.com/harbor-framework/harbor/blob/3095f96e5cc813783dc50c9c7970bc225fb7627b/src/harbor/verifier/verifier.py#L69)
5. `RegradeTrial` 使用已记录 outputs/artifacts，在独立 verifier 环境重新验证，不修改源 trial。是否可重评分取决于新 verifier 所需 inputs 是否被原 artifact manifest 覆盖；缺失或失败采集不能假装为空数据继续评分。[重评分设计](https://github.com/harbor-framework/harbor/blob/3095f96e5cc813783dc50c9c7970bc225fb7627b/src/harbor/trial/regrade.py#L1)、[覆盖校验](https://github.com/harbor-framework/harbor/blob/3095f96e5cc813783dc50c9c7970bc225fb7627b/src/harbor/trial/regrade.py#L448)

### 从 Harbor 得出的设计建议

- 将被测 Agent 执行、原始 evidence 采集、Outcome 采集与 grading 明确分阶段。远端 HTTP 会话可以暂不具备沙箱，但必须承认“新 session”不等于数据库、缓存、用户身份、工具后端等完整环境被重置。
- 定义环境能力和隔离声明：例如仅会话隔离、只读业务查询、具备 fixture/reset 的受控业务沙箱。报告明确记录实际具备哪一级，不通过配置名暗示已经实现隔离。
- 让 GradingRun 独立于 Agent Trial，基于只读记录重新评分并写入新的结果；缺失所需证据时返回不能评分，而不是重跑有副作用的任务来补齐。
- 将“被测 Agent 未完成”“采集/连接故障”“grader 故障”“环境不可用”分开，为分母、重试和诊断提供明确依据。必须同时报告原始执行状态，不能为提高成功率静默排除失败。
- 不照搬 Harbor 的错误重试表。xeval 面向有副作用的远端 sendMessages；发送已被接受或接受状态未知时，未经幂等性证明不能自动重复发送。
- 暂不引入容器、云沙箱、多种执行平台和复杂网络策略。仅在确有可验证环境状态的案例需要时增加环境驱动，避免为工具选型评估先建设通用沙箱平台。

## Phoenix：借鉴数据版本、实验对比和评估记录分离

### Phoenix 已核实事实

1. `Experiments.run_experiment` 创建实验时绑定 `dataset.id`、`dataset.version_id`，将每个 example 与每个 repetition 组成 TestCase；结果保留 dataset_version_id，并分开维护 task_runs 与 evaluation_runs。[版本和重复执行](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/__init__.py#L879)、[结果结构](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/__init__.py#L998)
2. `ExperimentEvaluationRun` 拥有自身的时间、name、annotator_kind、error/result、trace_id 和 metadata；无结果且无错误是不合法状态。Evaluator 与 EvaluationScore 使用独立协议。[评估运行模型](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/types.py#L90)
3. `evaluate_experiment` 可以对已完成实验运行新的 evaluators，并按原 dataset_version_id 取回数据；不是每次评分都重新执行任务。[独立评估入口](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/__init__.py#L1618)、[固定数据版本读取](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/__init__.py#L1670)
4. `_run_single_evaluation_sync` 将 task run 的 trace_id 传给 evaluator，评分有自己的 trace 和错误记录；它保留任务执行追踪与评分追踪的关系。[评分执行与追踪](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/__init__.py#L2007)
5. evaluator wrapper 校验输入签名，支持 input/output/expected/metadata/trace_id，并将多种返回类型标准化。绑定输入时做 deepcopy，避免评分函数直接改写共享输入。[签名与绑定](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/evaluators.py#L57)、[结果转换](https://github.com/Arize-ai/phoenix/blob/d5cbcf287e11cdb62fa00ec4525adebd8125efd6/packages/phoenix-client/src/phoenix/client/resources/experiments/evaluators.py#L116)

### 从 Phoenix 得出的设计建议

- 跨批次比较不能只依赖 task_id。应固定 Task 内容哈希、Suite 版本、执行配置指纹和 Grader 版本，只有可比配置才能默认计算回归；不同比较组仍可展示，但明确标注差异。
- 保留现有 Run 作为一次 Agent Trial 的实现名称，新增独立评分记录标识。避免照搬 Phoenix 的 task 一词：其 SDK 中 task 是可执行函数，与 xeval 的声明式 Task 语义不同。
- 给每个评分维度显示解释和 evidence 定位；模型评分调用用量与被测 Agent 用量分开，不能合并成一个不透明成本。
- Trace 是诊断入口，不等于完整环境结果。未采集业务状态就不能把工具调用成功称作 Outcome 验证通过。
- 可借鉴输入合同与隔离，但不建议当前采用基于函数参数名的动态绑定；对 YAML 用户应保留显式 schema 和前置校验。
- 暂不引入完整 Phoenix 服务、数据库、GraphQL 和前端。先把本地结果合同设计清楚，未来按需求提供标准化导出或可选追踪集成。

## 建议采用顺序与边界

以下均为面向 xeval 的设计推断，不是上述项目原作者的结论，也不是当前功能承诺。

| Priority | Adopted idea | First useful delivery | Explicit boundary |
| --- | --- | --- | --- |
| Now | 任务版本和配置指纹 | 报告区分同 ID 不同内容，保存可比较基线 | 指纹不包含凭据；远端 Agent 的未知版本必须标记未知 |
| Now | 统一 Grader 输入/结果 | 静态断言迁移，新增参数/结果检查并保留 evidence 引用 | 不用单个 score 覆盖不确定性和运行错误 |
| Next | 记录与重评分分离 | 同一 Run 用新 Grader 再评，写新记录 | 不重发 Agent 输入、不覆写原 evidence |
| Next | 环境结果验证 | 在只读或有 fixture 的案例中采集可证明的 Outcome | session 隔离不等于完整环境隔离 |
| After | 模型 grader 与人工校准 | 独立 rubric、受控样本、人工分歧复核 | 先确定金标准和可接受分歧，再扩大使用 |
| After | 对比与诊断工作流 | 按 Task/Suite/Grader 版本对齐差异，定位失败归因 | 报告 UI 不承担评分、重试或业务状态修改 |
| Later | 外部工具集成 | 需要时桥接 Autoevals 或导出 Phoenix | 不整体替换 xeval，也不预建分布式平台 |

本表仅表达研究建议的先后关系，正式阶段编号和出口条件以 [Roadmap](../roadmap.md) 为准。

实施时应自行实现当前需要的最小合同；如果未来复制源码或引入依赖，另行核对具体文件的许可与依赖约束。本次仅做设计借鉴，未复制上述仓库的实现代码。
