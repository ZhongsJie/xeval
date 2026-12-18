# Agent 评估领域

xeval 是衡量 Agent 能力与行为的 Evaluation Harness。核心术语遵循 [Anthropic：Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)；词汇定义不代表对应能力已经实现。

## 评估结构

**Evaluation / Eval（评估）**：向 AI 系统提供输入，运用评分逻辑衡量成功程度的测试；可以包含多轮交互。
_Avoid_：把 Evaluation 专门定义为一次独立评分活动。

**Task（评测任务）**：具有确定输入与成功标准的单个测试，也称 problem 或 test case。同一个 Task 可以尝试多次，并由多个 Grader 检查不同方面。
_Avoid_：用 Task 指代一次执行记录。

**Trial（试次）**：Agent 对一个 Task 的一次尝试。重复 Trial 用于观察非确定性行为与可靠性。
_Avoid_：Run；将同一尝试中的网络重连计为新 Trial。

**Grader（评分器）**：对 Agent 表现的某个方面进行评分的逻辑；可以基于代码、模型或人工判断，检查 Transcript 或 Outcome。
_Avoid_：将所有 Assertion 各自称为独立 Grader。

**Assertion / Check（断言）**：Grader 内部检查具体条件的规则；一个 Grader 可以包含多个 Assertion。

**Transcript / Trace / Trajectory（执行轨迹）**：一个 Trial 的完整交互记录，包括输出、工具调用、可获得的推理、过程结果与其他交互。采集不全的记录只构成部分 Transcript，不等于完整轨迹。
_Avoid_：用最终回答替代 Transcript；将未观察到的内部活动当作已知。

**Outcome（最终环境状态）**：Trial 结束时环境中的实际状态，例如数据库里是否存在预订。Agent 声称完成或调用了工具，不能单独证明 Outcome 达成。
_Avoid_：将通过/失败标签、最终回答或评分结论称为 Outcome。

**Evaluation Harness（评估执行框架）**：从头到尾组织评估的基础设施，负责提供指令和工具、并发执行 Task、记录步骤、评分和汇总结果。

**Agent Harness / Scaffold（Agent 执行框架）**：使模型作为 Agent 行动的系统，处理输入、协调工具调用并返回结果。评估 Agent 时，评估的是该系统与模型的组合。

**Evaluation Suite（评测集）**：围绕共同能力或行为目标组织的一组 Task。
_Avoid_：将 Suite 与一次批量执行混同。

## 本项目的辅助术语

**Target Agent（目标 Agent）**：被评估的 Agent Harness 与模型的组合，包括影响行为的指令、工具和配置。

**Batch（执行批次）**：一次执行安排中计划的 Trials 及其记录集合；这是 xeval 的组织概念，不是 Anthropic 核心术语中的额外测试层级。

**Session（会话）**：目标系统关联交互的上下文。Session 的标识与 Trial 的标识具有不同含义。

**Environment（环境）**：Agent 在 Trial 中能够观察或改变的资源和状态。独立 Trial 的起始条件应隔离，避免前次尝试的残留影响结果。

**Evidence（原始证据）**：实际采集的交互或环境观察记录，是评分及追溯的依据；不意味着已覆盖完整 Transcript 或已观察 Outcome。

**Event（通用评估事件）**：从原始证据解释得到的执行事实，并保留与原始记录的关联。

**Grade（评分结果）**：一个 Grader 给出的结论及其断言结果、理由与证据引用；与 Trial 的执行状态和 Outcome 分开。

**Metric（指标）**：在明确任务范围、试次数和分母下汇总的量；至少一次成功的 pass@k 与每次都成功的 pass^k 衡量不同性质。

**Agent Adapter（Agent 适配器）**：Evaluation Harness 与目标 Agent 协议交互和采集证据的接入边界。

## 执行与评分记录

**Execution record（执行记录）**：一个 Trial 的执行事实及其观测覆盖，与评分结论分开。
_Avoid_：把评分服务取消或失败当作目标 Agent 执行取消或失败。

**Assessment record（评分记录）**：针对某次 Trial 的已保存事实进行的一次独立评分记录，包含所用标准与各项 Grade；同一 Trial 可以有多份评分记录。
_Avoid_：用新的评分记录覆盖原执行事实或已有评分。

**Trial result（试次结果）**：一个 Trial 的执行事实与某次明确选定评分的联合结果。
_Avoid_：将试次结果或评分标签称为 Outcome。
