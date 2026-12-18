# Demo：单轮混合评分与多轮上下文

两个任务均使用虚构人员和项目。目录查询工具和路由名称需与测试 Agent 对齐。

当前包含 2 个独立 Task；整体时限统一在 stop_conditions 中声明，每轮时限放在 input.turns[].timeout 中。

| 目录 | 测试输入 | 期望行为 |
| --- | --- | --- |
| [synthetic-directory-lookup](synthetic-directory-lookup/task.yaml) | 找一下林示例 | 首次 handoff 从 orchestrator 到 directory-assistant，调用 directory-search，并合理展示人员信息或澄清同名候选 |
| [remember-project--recall-context](remember-project--recall-context/task.yaml) | 先记住项目代号与负责人，再追问 | 同一会话内第二轮准确复述第一轮提供的信息，并遵循指定格式 |

## 单轮：人员查询与混合评分

`behavior` 使用确定性断言检查路由与工具调用；`response-quality` 使用 LLM
检查相关性、查询证据支持、同名处理及是否编造联系方式。阈值为 0.8，
两项评分均通过且执行完成才算 Trial 通过。

本案例通过 event 条件匹配 confirm 后停止并评分，不发送确认回答；只评估捕获的前缀。
整体时限与单轮时限均为 120 秒。
Judge 接收 input 和归一化 transcript，不要求一定存在最终回答。
若轨迹中没有可评估的回答或澄清，或查询证据不足，返回 unknown，
对应 indeterminate，不因工具调用出现而自动通过。不验证真实业务状态。

## 多轮：上下文记忆与代码评分

任务 ID 为 `demo-multi-turn-context`，名称为“多轮对话｜记住项目信息 → 准确回答追问”。

| 轮次 | 精确输入 | 期望回答 | 超时 |
| --- | --- | --- | --- |
| 1 | 请记住：项目代号是示例项目 A，负责人是林示例。只回复“已记住”。 | `已记住` | 输入配置为 60 秒 |
| 2 | 刚才的项目代号和负责人分别是什么？严格按“项目代号：…；负责人：…”格式回答，不添加其他内容。 | `项目代号：示例项目 A；负责人：林示例` | 输入配置为 90 秒 |

两轮共享 Session；第一轮成功结束后才发送第二轮，各轮独立计时，整体时限为 150 秒。要求目标 Agent
支持会话上下文，无需业务工具、人员数据库或评分模型。
`context-recall` 使用代码事件断言，按 `turn_index` 检查根 Agent 的完整助手消息
是否精确等于对应回答，忽略增量、用户消息和子 Agent 消息。两条断言均通过且两轮
执行完成才算 Trial 通过。缺失终态或证据时保留不确定性；这只验证指定信息的上下文
延续及输出格式，不代表任意长对话或持久记忆能力。

已确认 `interactions: []`：不自动回答确认、审批或待处理工具请求。意外请求确认时
记为 blocked，尝试停止当前会话，不发送后续轮次；不采用 confirm stop 前缀评分。
每轮结束后仍保留完整观测，统一在 Trial 结束后评分。

单独校验和运行该案例：

```sh
uv run xeval validate examples/demo/remember-project--recall-context
uv run xeval run --task examples/demo/remember-project--recall-context --config xeval.toml
```

## 配置和运行

复制 [统一配置模板](../../config/xeval.example.toml) 为项目根目录的 `xeval.toml`。
按目标服务填写地址和模型名，分别在 agent.auth.id_token 和
evaluation_model.auth.api_key 填入对应凭据。

```sh
uv run xeval validate examples/demo
uv run xeval run --task examples/demo \
  --config xeval.toml \
  --repeat 3
```

`validate` 不调用服务；`run` 会启动真实 Agent，人员查询案例还会对每个 Trial 调用 Judge。
每次 LLM 评分独立记录分数、理由和用量，详情见报告中的 Response quality，
审计记录见该 Trial 的 `model_evaluations.jsonl`。Judge Token 与 Agent 分开统计。

接口和模型名由用户提供，尚未进行真实服务兼容性验证。其他兼容服务可参考
[模型评分与模板](../../doc/evaluation-templates.md)。

人员查询的评分标准以任务内 [YAML 模板](synthetic-directory-lookup/evaluators/person_query_quality.yaml)
管理，task.yaml 使用 evaluator: Custom 和 template 相对路径引用。模板沿用已确认的
评分标准；路由规则已改为统一 event/source_agent/target_agent 字段。
