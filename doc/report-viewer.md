# 本地报告前端与 CLI 查询

评估执行只保存 JSON/JSONL。`xeval report` 启动随工具分发的固定前端，读取当前目录的 `.xeval`，
不需要 Agent 连接、评分配置、Node 或外网。它不会运行任务、评分或修改评估产物。

```sh
uv run --frozen xeval report
uv run --frozen xeval report --source results --port 8000 --no-open
```

默认监听 `http://127.0.0.1:8000`，自动打开浏览器；`--no-open` 仅打印地址。
前台运行，按 Ctrl+C 关闭；端口占用时选择其他 `--port`，不会终止占用进程。
尚无结果时展示空状态，不创建结果目录。每 5 秒发现新完成的批次，无需重启服务。
首版不显示正在执行的 Trial 实时事件。

## 浏览结果

点击页头的侧栏图标折叠报告列表，右侧结果区域使用释放出的全部宽度；再次点击展开。
按钮始终可见，提供悬停提示、无障碍标签与键盘操作。折叠状态在当前浏览器中保存，
刷新后恢复；浏览器不允许本地存储时仍可正常切换。

左侧搜索和切换批次，顶部展示独立的执行、评分活动和评测结论摘要。默认 Tasks 按 Task 聚合，
展开后在相同列中显示 Trial：Task 是均值/结果分布，Trial 是单次观测，不适用的可靠性字段显示 `—`。
All Trials 支持跨 Task 的紧凑执行列表；Overview、Scoring、Reliability 提供批内分析和定位入口。

- Task 显示 pass@k、pass^k、已启动/计划次数；k 默认当前批次 repeat，可在 Reliability k 中修改。
- 指标复用 all_started 估计，包含同一 Task 在本批中全部启动试次，不随列表搜索、筛选或分页改变。
  样本不足显示 Unknown 和 n/k 提示，已知零仍显示 0%。不跨批合并，也不把重评分计为新的执行。
- Token 默认按 `inputToken/outputToken` 展示。Task 使用完整批内已知样本均值，各侧有独立覆盖数；缺失不补零，
  不从总 token 反推，不随搜索或分页改变。Trial 同列显示实际用量。
- Columns 可显示/隐藏与重排基础列，按 Grader ID 选择 Result、Score、Checks，恢复默认；
  不合并不同 Grader 分数。自定义宽表仅在表格容器横向滚动，详情解释不占用列表行。
- 搜索、执行/评分/评测状态与 Grader 分数条件在同一 Trial 上组合；排序作用于完整匹配集后再分页。
  Unstable 仅表示健康执行且完成评分的 Trial 中同时观测到 passed 和 failed，不是未来稳定性保证。
- 每处分页独立设置 Rows per page（10/20/50/100，默认 20），按所在对象计数；更改大小回到该列表第一页。
- Inspect 按需打开完整输入/输出、评分及证据。选中同一 Task 的 2–5 个 Trial 可并排比较输出与各 Grader 结果。
- 单个输入/输出产物损坏时局部显示不可用；结构损坏的 summary 仍作为安全的批次级错误，不跳过坏记录伪造统计。

Trial Inspector 在宽屏保留列表上下文，窄屏全屏阅读；支持按当前筛选排序 Previous/Next。
Inspect 默认打开 Diagnosis；用户选择的当前详情分区保存在 URL 中。
语义事件按记录顺序、实际轮次分组。
消息、工具参数与结果、handoff 路由、公开计划、交互与终态无需逐项展开 JSON 即可阅读。
Event JSON 作为补充诊断入口；Open source evidence 跳转至来源，仅展开所选原始记录及坏行。
Tab、k、记录页和证据引用保留在 URL，支持刷新、浏览器前进/返回与直接链接。

Trial 详情提供：

- Task 标签、配置输入、观测回答、已尝试轮次与停止原因。
- 分页执行轨迹，按轮次、工具和 handoff 展示，可进入来源证据。
- Grader/Assertion 结论、分数、所选评分定义、模板与证据引用。
- 分页原始证据；损坏 JSONL 行保留行号和错误，不静默丢弃。

输入、回答和证据按文本显示，不执行其中的 HTML。分页最多 200 项，HTTP 默认 50 项，前端显式默认 20 项。
新 Task/Trial compact 查询只读摘要，不加载逐条全文、模板或证据；全文通过选中详情按需读取。
`/api/trials` 默认预览接口保留 800 字符 input/output 和 400 字符原因的有界读取合同。
链接保留批次、Trial 和结果筛选，支持刷新、直接链接与浏览器返回。

run 和 regrade 分开标记。重评分复用原执行，不作为新的独立试次；来源必须位于选定 source 内。
查看外置重评分时选取同时包含评分目录与原执行的共同根目录。缺失、越界或损坏产物会显示错误。

## 跨批次比较

左侧通过 Batch reports 与 Batch comparison 切换工作区，保留报告 URL 中的浏览上下文及已选 A/B；
从当前报告首次进入比较时，当前 Batch 会作为 Baseline A。比较侧栏展示已选 Baseline A 与 Candidate B，
点击任一项可打开对应选择器；Batch summary 与 Task comparison 链接可直接定位到相应分区。

两个批次选择器以摘要呈现当前选择，点击 Change 展开搜索和候选列表，每页最多 5 项，支持 Previous/Next。
选定批次后列表收起，也可点击 Close 或按 Escape 收起；Escape 将焦点返回选择器按钮。
两侧必须选择不同批次，Swap A / B 可交换基线与候选。A/B 选择保存在 URL 中；
Task 搜索、定义筛选及选择器的本地交互状态在离开比较工作区后重置。
差值统一为 B − A，通过率差值单位为百分点（pp）；交换 A/B 后差值方向相应反转。

Batch summary 按评测、Task 与 Trial 分组，以 A、B、Difference 列并排展示；
窄屏保持汇总可读，Task 指标表可在自身容器内横向滚动。
全批汇总使用两侧各自完整的 Task/Trial 集合，不受下方 Task 搜索、定义筛选或分页影响：

- Trial pass rate 是 passed / started；Trials 分别列出 started、planned 与 passed。
- Tasks total 是保存的 Task 数，started 是至少启动一次的 Task 数。
  Tasks all started Trials passed 要求至少启动一次且所有已启动 Trial 均通过；未启动的计划 Trial 不参与该判定。
- Task 表按精确 Task ID 配对并保留两侧并集；仅一侧存在时标明 Only in A/B，缺失侧显示 `—`。
  同名不等于同一 Task，ID 相同也不保证定义相同。
- 每个 Task 的输入 token、输出 token、耗时均值分别使用本侧全部已启动 Trial 中该指标的已知观测，
  独立显示 known/total 覆盖数；耗时单位为秒。缺失不补零，两侧均值任一未知时差值为 Unknown。

Task 定义状态依据保存的身份信息：缺侧为 Task absent，批内混合身份为 Mixed saved identity，
缺少指纹版本或 Task 指纹为 Unknown definition，版本不一致为 Fingerprint version differs；
仅版本一致且指纹相等时显示 Same definition，否则为 Changed definition。
Comparison context 汇总所有非 Same definition 的 Task；Review Tasks 定位到 Task 表并筛选 Needs review，
同时清空 Task 搜索。Task 表也可按 ID/名称搜索，并在 All definitions 与 Needs review 间切换；
无匹配项时可用 Clear filters 恢复全部定义并清空搜索。搜索或切换定义筛选会回到第一页。
评分、策略、工具、连接、并发或 repeat 记录的缺失与差异收在可展开的 Other comparison conditions 中。
这些是可比性提示；即使 Task 指纹相同，其他执行条件仍可能不同，
观测差异本身不能归因为 Agent 改进或退化。不同 Task 集合与 repeat 次数也会影响批次汇总。

## 终端查询

这些命令执行后退出，不需要启动前端；`--json` 输出可单独解析，诊断写 stderr。

```sh
xeval report list .xeval --json
xeval report show .xeval/BATCH --json
xeval task list examples/demo --search 人员 --json
xeval task show examples/demo --id demo-directory-lookup --json
xeval task validate examples/demo --json
xeval grader list
xeval grader show GoalAccuracy --json
xeval grader show code --json
```

Task show 使用精确 ID，可先用 list 确认；PATH 支持单文件、Task package 和分组目录。
Task 查询会完整校验选定范围，重复 ID、损坏 Task 或模板导致退出 2。
Grader 目录包含 code、六个具名模型模板与 Custom 通用模板入口。

Task list 显示 tags，并支持 `--tag TAG`；重复传入要求同时匹配所有标签，
可与 ID/名称 `--search` 组合。run 使用相同标签选择规则。
标签匹配区分大小写；无匹配时 list 返回空列表，run 退出 2。
完整定义、校验与兼容规则见 [Task 标签](../README.md#task-标签)。

report list 对有效空目录返回空列表，对不存在目录退出 2；部分摘要损坏时保留有效结果，
返回 warnings 并退出 1。report show 对已保存的失败评估仍返回查询成功 0，读取失败退出 2。

## 数据来源

前端读取保存的 JSON/JSONL 评测产物。运行与重评估只保存结构化数据，
报告页面由本地服务提供，不逐批生成 HTML。

## 只读 HTTP API

前端与服务同源，默认仅监听 loopback；API 不提供写入、执行或任意文件读取。

| GET route | 查询 |
| --- | --- |
| `/api/reports` | 分页批次列表与 warnings |
| `/api/report?batch=KEY` | 批次元数据与任务定义，不含 trials |
| `/api/trials?batch=KEY` | 分页 Trial、输入/输出预览、scoring 与可见 Task 的完整批内可靠性，支持 search/execution/evaluation |
| `/api/trial?batch=KEY&trial=ID` | 所选执行/评分、Task、回答和评分定义 |
| `/api/records?batch=KEY&trial=ID&kind=events` | 分页统一事件；kind=evidence 查看原始证据 |
| `/api/report?batch=KEY&projection=compact` | 无 Task 输入正文的批次身份、计数与会话模板 |
| `/api/tasks?batch=KEY` | 分页 Task 聚合、全批均值/可靠性及匹配计数；支持筛选、排序、k 与 Grader 列投影 |
| `/api/trials?batch=KEY&projection=compact` | 不打开逐条产物的紧凑 Trial；task_id 可定位展开组 |
| `/api/analysis?batch=KEY&section=overview` | 全批分布和失败最多的 Task；section=scoring 为分页 Grader 聚合 |
| `/api/trial-navigation?batch=KEY&trial=ID` | 当前匹配序列的前后 Trial 和父/子列表页位置 |
| `/api/trial?batch=KEY&trial=ID&projection=content` | 选中 Trial 输入/回答和全部紧凑评分事实；单个内容错误隔离 |

分页参数 offset 默认 0、limit 默认 50，上限 200。records 可选 reference 定位证据 ID 所在页。

`/api/report?batch=KEY&projection=compact` 的 `experiment` 额外返回保存的
`fingerprint_version`、`task_fingerprints`、`scoring_fingerprint`、`policy_version`、
`tools_fingerprint`、`connection_fingerprint` 和 `concurrency`，供跨批次可比性检查；
缺失值保留为 null，不重新计算身份。比较页分页读取完整 `/api/tasks` 后进行精确 ID 配对，
复用现有只读摘要接口，不读取 Task 输入正文或原始证据。

Tasks 及 compact Trials 可显式传 `include_previews=true`。默认仍只读取 summary；开启时在分页后读取当前可见记录的选定 assessment 输出，返回最多800字符的 input/output、截断标记、明确 Trial ID/iteration/Session ID 和 available/empty/unavailable/not_started 状态。Task 使用首个匹配 Trial，界面明确标记编号，用户可按 Trial 切换；不会自动选最新评分记录。预览仅读取所选输出，不读取原始 evidence 或评分模板，单个输出损坏局部隔离。

新版界面保留左 Batch 列表与右 Batch 详情。Input/Output 为固定高度单行预览，hover/focus/点击可阅读并选择 Trial；Session 菜单按 Trial 展示配置的安全外链。自定义列、顺序、宽度在表格内管理，Task/Details 固定两侧；每个 Trial 的完整信息在右侧抽屉查看。Diagnosis 优先展示 recorded findings 和明确 evidence 引用；没有引用时不推断失败步骤。筛选和分页使用当前作用域明确的 hash 参数；旧 offset/record_offset 别名已移除。
KEY 是相对 source 的批次目录，`.` 表示 source 自身。GET 输入错误返回 400，缺失返回 404，
越界/跨站返回 403，损坏产物返回 422；错误不包含原始产物或内部堆栈。

更新前已启动的 report 进程需要重启，确保查询服务和静态资源使用同一版本。

任务列表通过 Duration 与 Tokens (in/out) 统一 Task 均值和 Trial 实际用量的列语义。
Token 取 Agent 上报的输入与输出用量，缺失时显示 Unknown，不从总量推算；详情保留独立输入/输出指标。

## 会话跳转

在 `xeval.toml` 中配置会话链接模板：

```toml
[report]
session_url_template = "https://agent.example/workstation/{sessionId}"
```

`xeval report` 默认读取当前目录的 `xeval.toml`，也可用 `--config PATH` 指定。
配置文件不存在时使用默认值，不启用会话跳转。

Task 名稳定展开任务，Inspect 稳定打开本地报告；Inspector 中独立的 Open session 在新标签打开会话，
`{sessionId}` 使用 URL 编码后的会话 ID 替换。省略协议时默认使用 HTTPS；仅支持 HTTP/HTTPS。
未配置模板、缺少占位符或 Trial 没有 sessionId 时，不提供可点击会话跳转。

事件 stop 条件命中后，以已保存的事件前缀评估断言，不读取触发事件之后的结果。
远程停止失败或超时仅记录在 `stop_result`、停止审计和日志中，不推翻已经观察到的评估终点；
显式取消、证据持久化失败及断言不满足仍会影响结果。
