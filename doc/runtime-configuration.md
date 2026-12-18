# 统一运行配置

运行时只读取一个 TOML 文件，默认是当前工作目录的 `xeval.toml`，可通过
`--config PATH` 指定。Agent 连接、凭据、协议选项和评分模型配置按层级管理。
Task YAML 继续只描述测试输入、评分标准和交互策略。

## 快速开始

```sh
cp config/xeval.example.toml xeval.toml
# Edit xeval.toml to set real credentials and service addresses.
uv run xeval run --task examples/demo --config xeval.toml --repeat 3
```

本地 `xeval.toml` 已被 Git 忽略，不要将真实凭据填入受版本管理的示例文件。
复制前确认没有需要保留的同名文件。代码规则任务可省略整个 evaluation_model 节。

| 模板 | 用途 |
| --- | --- |
| [xeval.example.toml](../config/xeval.example.toml) | 本机 x-agent 3001 端口及用户指定的 Qwen 评分模型 |
| [testlab.example.toml](../config/testlab.example.toml) | TestLab gateway 路径，只含 Agent 配置 |
| [workstation.example.toml](../config/workstation.example.toml) | 工作台协议及附加请求头，只含 Agent 配置 |

每个模板都是完整独立文件，不会叠加读取。工作台或 TestLab 运行 LLM 评分任务时，
将 evaluation_model 节一并写入所选的同一个文件。

## 层级与字段

```toml
[agent]
adapter = "xagent"
base_url = "http://127.0.0.1:3001"

[agent.auth]
id_token = "replace-with-agent-token"

[agent.http]
verify_tls = true
use_environment_proxy = false

[agent.http.headers]
x-custom-header = "shared-value"

[agent.send]
origin = "xeval"
# path = "/v1/agent/chat/sendMessages"

[agent.send.headers]
x-custom-header = "send-only-value"

# [agent.session]
# path = "/v1/agent/chat/sessionId"
# [agent.events]
# path = "/v1/agent/chat/sessions/{sessionId}/streamEvents"

[agent.options]
memory_level = "disabledPrefetch"
reasoning_effort = "on"
approval_policy = "manual"
use_selected_branch = false
skill_names = []

[agent.options.knowledge_base]
names = []
retrieval_strategy = "smart"

[agent.tool_aliases]
"mcp__server__oa-search" = "oa-search"

[evaluation_model]
base_url = "https://example.com/v1"
model = "your-evaluation-model"
verify_tls = true
timeout = 60
concurrency = 2
temperature = 0
max_tokens = 2048
token_limit_parameter = "max_tokens"
max_input_chars = 32000
max_response_chars = 16000

[evaluation_model.auth]
api_key = "replace-with-evaluation-model-key"

[evaluation_model.headers]
x-workspace-id = "your-workspace-id"
```

| 层级 | 含义 |
| --- | --- |
| `agent` | 被测 Agent 的 adapter、base_url |
| `agent.auth` | Agent 身份凭据 id_token，必填且非空 |
| `agent.http` | TLS、代理和所有端点共用 headers |
| `agent.send` | 消息端点 path、origin 和仅发送端点使用的 headers |
| `agent.session` | 可选会话分配 path；工作台禁止设置 |
| `agent.events` | 可选事件流 path，必须包含恰好一个 `{sessionId}` |
| `agent.options` | 发送给目标 Agent 的行为选项 |
| `agent.tool_aliases` | 工具名称的显式映射 |
| `evaluation_model` | 用于 LLM 评分的模型地址、模型名和调用限制 |
| `evaluation_model.auth` | 评分模型 API Key，可省略以访问无认证本地服务 |
| `evaluation_model.headers` | 评分接口额外请求头，值不进入快照或 repr |

路径相对 base_url，必须以单个 `/` 开头，不含主机、查询串或 fragment。
Agent base_url 只能是 origin；评分模型 base_url 可含 `/v1` 等 API 路径。
工作台默认 send 路径为 `/service_api/api/v1/workstationMng/sendMessages`，
事件流为 `/stream_events_api/api/v1/workstationMng/sessions/{sessionId}/streamEvents`。
直连默认前缀为 `/v1/agent/chat`。send.headers 同名值覆盖 http.headers，
均不能覆盖 id-token、Host、Content-Length、Transfer-Encoding。Header 值为非空 ASCII，
不能含控制字符。凭据与 header 值不会写入结果配置快照。

评分模型请求头独立配置于 `[evaluation_model.headers]`，不会发送到 Agent。
请求头名称忽略大小写，禁止重复名称以及 Host、Content-Length、Transfer-Encoding。
若同时配置 `evaluation_model.auth.api_key` 和 Authorization 请求头，API Key 生成的
`Authorization: Bearer ...` 优先；使用自定义认证方式时省略 api_key。

## Agent options 与协议映射

| 配置字段 | 默认值 | 发送位置 |
| --- | --- | --- |
| `memory_level` | `disabledPrefetch` | data.memoryLevel 和 sessionParams.memoryLevel |
| `reasoning_effort` | 省略 | sessionParams.xReasoningEffort |
| `approval_policy` | 省略 | sessionParams.approvalPolicy；manual / auto-execute / full-access |
| `knowledge_base.names` | `[]` | sessionParams.knowledgeBaseNames |
| `knowledge_base.retrieval_strategy` | 省略 | sessionParams.knowledgeBaseRetrievalStrategy |
| `project_id` / `project_name` | 省略 | data.projectId / projectName |
| `use_selected_branch` | `false` | data.useSelectedBranch |
| `scene` | 省略 | data.scene |
| `skill_names` | `[]` | data.skillNames |
| `agent_config` | 省略 | data.agentConfig |
| `feature_switches` | 省略 | data.featureSwitches |

memory_level 取 enable 或 disabledPrefetch。数组整体替换，可选对象整体透传；
省略字段保留服务端行为。TOML 没有 null，省略可选字段即可。
模型若不接受 temperature，设置 `evaluation_model.send_temperature = false`；
默认发送 temperature=0。不要在 options 中填写凭据：options 会进入配置快照。

sessionId、conversationId、contents、feUserInputMessageId 由执行器维护，禁止覆盖。
工作台首次发送后才取得会话标识，缺失时不自动重发输入，避免重复创建远端任务。
新 session 不代表业务数据隔离；本项目不控制 Agent 实际工作目录。

## Agent 环境代理开关

```toml
[agent.http]
use_environment_proxy = false
```

false（默认）表示不从环境变量选择代理；true 表示允许 HTTP 客户端读取
HTTP_PROXY、HTTPS_PROXY、ALL_PROXY、NO_PROXY 及对应小写变量。
这不代表自动读取 macOS/Windows 的全部系统代理或 PAC 设置，也不加载项目 `.env` 文件。
需要代理时，先在启动 xeval 的进程环境中设置代理地址；直连目标可通过 NO_PROXY 排除。

该字段映射 HTTPX 的环境设置策略，启用时也会采用它支持的证书环境设置；verify_tls
仍单独控制证书验证。评分模型不受此 Agent 开关影响。

## 默认值、校验和迁移

只读取指定文件，不搜索父目录、不加载其他文件、不合并环境变量，也不插值 `${NAME}`。
可选字段按模型默认值补齐；未知字段、错误类型或无效 URL 在启动 Agent 前报错。
语法错误只显示文件路径；字段错误显示字段位置，不显示原始配置和凭据值。
`--repeat`、`--concurrency` 和 `--output` 仍是执行命令参数；Task 不放进运行配置。

### 本次评估运行日志

`xeval run` 默认将详细运行日志写入 `.xeval/run.log`。
指定 `--output results` 时，日志改为 `results/run.log`；无需另配日志路径。
每次执行以 UTF-8 覆盖该文件，只保留最近一次评估日志；各批次目录及证据不会因此删除。
日志在读取 Task 和 TOML 配置前打开，因此配置失败也有诊断记录。
命令行参数解析失败发生在日志启用前；目录或文件无法创建时命令会报错。

日志包含 UTC 时间、等级、模块、Batch/Task/Trial/turn 关联信息，以及调度、会话、
事件类别、工具名称、交互匹配和回复状态、停止、评分、耗时、报告生成等阶段。
异常保留类型与堆栈位置，省略异常消息及链中的业务值；不写认证凭据、请求头、
原始 HTTP/SSE、prompt、工具参数/结果、交互回答或模型提示内容。
详细业务证据和评分审计仍查阅对应批次产物。

仅 `run` 启用文件日志，`validate`、`report` 等命令不会覆盖它。
日志不写入标准输出，不影响 `--json`；完成、失败和取消后会关闭文件并恢复 logger 状态。
同一批次内并发 Trial 通过关联 ID 区分；多个进程同时运行时请使用不同 output，
同一目录的固定日志不提供跨进程协调或历史轮转。

旧 `--connection`、`--judge`、`--env-file` 已删除。迁移方式：

1. 将连接 YAML 的内容放到 `[agent]` 及其子节。
2. 将 `.env` 中实际凭据填入 agent.auth.id_token、agent.send.headers 等对应字段。
3. 将 Judge YAML 放到 `[evaluation_model]`，API Key 放到 `[evaluation_model.auth]`。
4. 用 `--config xeval.toml` 替换旧参数。旧文件不再读取；保管好历史凭据文件。

报告命令只读保存的结果，不需要配置文件或凭据。任务评分方式见
[模型评分与模板](evaluation-templates.md)，完整运行示例见 [demo](../examples/demo/README.md)。

## 评分模型错误诊断

评分请求失败时，CLI、Grade reason 和报告详情会显示同一份诊断：实际配置的 POST 端点、
底层异常类型/系统错误码、请求超时、当前客户端的环境代理策略，以及对应的修改建议。
报告按行保留信息；model_evaluations.jsonl 的完成记录保存相同错误。

| 诊断 | 优先检查 |
| --- | --- |
| DNS lookup failed | evaluation_model.base_url 的域名、DNS、VPN |
| Connection refused | 评分服务地址/端口、服务是否启动、网关监听与防火墙 |
| Network or host unreachable | 路由、VPN、防火墙及目标网络访问权限 |
| TLS certificate verification failed | 服务证书链、域名及客户端信任；修复证书，不默认关闭校验 |
| Connection establishment timed out | 地址/端口/网络；确实连接慢时才增加 evaluation_model.timeout |
| 响应等待超时 | 评分服务负载、timeout、max_tokens、concurrency |
| HTTP 400/422 | model、token_limit_parameter、send_temperature 与接口兼容性 |
| HTTP 401/403 | evaluation_model.auth.api_key、附加认证 headers、模型/工作空间权限 |
| HTTP 404/426 | base_url 是否为普通 HTTP 模型接口；程序会追加 /chat/completions |
| HTTP 429 | evaluation_model.concurrency、配额和服务限流 |
| HTTP 5xx | 模型服务/网关状态；504 也检查响应超时 |

评分模型的默认客户端忽略环境代理，HTTP_PROXY/HTTPS_PROXY 不生效，且当前没有
evaluation_model 代理配置项。需要代理的网络应先提供可直连的服务地址/网络或网关；
agent.http.use_environment_proxy 只影响 Agent。注入 HTTP 客户端时，诊断使用该客户端的实际策略，
不会把“允许读取环境代理”表述为“一定经过代理”。

异常链只显示类型和数字错误码，不输出任意异常文本、响应正文、API Key、header 值或
评分输入。库没有保留可分类底层原因时会明确显示无法确定具体原因，不将所有 ConnectError
都猜测为 DNS 或认证问题。不会自动重试请求或更改配置。

## 评分模型 TLS 证书校验

```toml
[evaluation_model]
verify_tls = true
```

verify_tls 是严格布尔值，默认 true；显式设为 false 可关闭评分模型 HTTPS 证书校验。
该字段独立于 agent.http.verify_tls，写入模型配置快照，也在请求错误的 Settings 中显示。
项目创建的模型 HTTP 客户端按此设置初始化；通过 Python 接口注入的客户端保持调用方的
TLS 配置和所有权，项目不会重置或关闭它。该配置不改变模型客户端的环境代理策略。

## 独立评分记录目录

ARCH-FOUNDATION-023 起，执行与评分独立持久化。执行事实保存在 Trial 的
execution.json；本文提及的 evaluation_record.json 和 model_evaluations.jsonl
位于 `<trial>/assessments/<assessment-id>/`。每次重评新建目录，保存完整模板快照、
评分实现版本和内容指纹；原 Task 模板文件删除后，仍可从快照评分。
评分取消单列 assessment_status，不改写 execution_status。旧格式不兼容。
