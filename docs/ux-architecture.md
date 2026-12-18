# Evaluation workspace architecture

本文件描述当前从头重设计的 React + TypeScript 界面。

## 页面层级

左侧 Batch 列表，右侧依次为 Batch 身份、四项 Full Batch KPI、独立错误计数、Overview / Tasks / All Trials / Scoring / Reliability、表内工具栏、匹配结果和主分页。桌面导航常驻；≤900px 收起为可关闭的覆盖层，主内容 inert。

## Task 与 Trial

默认列 Task、Input、Output、Result、Trials、Tokens in/out、Session、Details。Task 显示全样本分布、平均输入/输出 Token 和覆盖数；Trial 显示实际观测，不适用字段为 —。桌面身份和操作列固定；≤600px 取消两端固定，让长文列有完整可滚动视口。Input/Output 单行截断，悬浮、聚焦、点击可读全文。Task 的 Output 和 Session 必须按 Trial 选择，并标识 Tn，不能将一次执行当作整个 Task 的输出。Task 预览选择不覆盖真实 Trial 行。未启动 Task 可单独查看完整配置输入。

展开仅加载所选 Task 的匹配 Trials，子分页在需要时紧随子记录。主表仅有底部分页，提供10/20/50/100条。Columns 和表头来自同一列模型，支持显隐、重排、鼠标/触摸/键盘调整宽度、精确 Grader ID 的 Result/Score/Checks。必需列不可隐藏，最多20个 Grader ID，v2 localStorage 偏好恢复与容错。

## 调查抽屉

每个 Trial 进入原生 modal dialog，桌面约880px、宽屏1000px，可扩展；手机全宽。Result、Execution、Assessment 分别表达。Diagnosis 优先展示原始评分检查与理由，再通过明确 evidence 引用加载执行上下文；无引用时明确无法定位，禁止推断原因。Trace、Input & output、Scoring、Evidence 按需读取。前后导航基于完整匹配排序集，可跨页；关闭后恢复 Inspect 焦点。键盘方向键切换分区，Escape 关闭。

## React / TypeScript 模块

- app.tsx：Batch 导航、页面分区、摘要和列偏好。
- table.tsx：TanStack Table core、Task/Trial 判别联合行、筛选和选择比较。
- previews.tsx：React portal、按 Trial 选择的全文与 Session。
- drawer.tsx / diagnosis.ts：调查路径、证据上下文与详情分区。
- data.tsx / state.ts：类型化 API、有限请求缓存、过期响应保护、URL 与列模型。
- types.ts：API 映射、领域投影、组件共享合同、SavedContentContext。

React DOM createRoot 直接运行。React、状态/API 模块及其 TS 测试使用 strict。保存内容 DOM 渲染已迁入 TypeScript 模块 saved-content.ts，直接执行 TypeScript strict 检查，并与其他源码统一打包；不再通过独立 details.js 或 window 全局对象加载。React 管理 Tab 和宿主容器，内容模块管理其后代；effect 清理保护过期响应。原有实际证据与比较回归已移入新前端测试目录。

## 状态与 API

Hash 维护 Batch、视图、筛选、排序、各作用域条目数/offset、Trial、分区和证据定位，只使用当前作用域参数，旧 offset/record_offset 别名不再支持。筛选必须由同一 Trial 满足；Task 均值和可靠性不缩小分母。比较限制同 Task 2–5 Trial。列表/详情错误局部呈现，未知、空、0、缺失各自区分。

只读 API 保持既有契约；此前新设计新增的 include_previews=true 仅作用于 Task/compact Trial，分页后最多800字符摘要。/api/task-input 读取所选 Task 全输入。React 迁移未进一步更改后端、CSP、Host/Origin/source 边界。资产本地打包，报告运行不需要 Node 或 CDN。

Trial 顶部状态区统一展示总 Duration、Tokens in/out 与 Capture，所有 Tab 共用；Input/output 与 Scoring 不再渲染旧的总指标块。Scoring 的评估器有独立色调标题区，断言通过编号、原始配置规则（仅唯一同名匹配）、理由和证据区分层次。

侧栏开关无外围边框，展开时位于侧栏左上角，折叠后位于面包屑前；不增加主区域顶部留白或面包屑行高。桌面完全隐藏导航并释放主区域左偏移，偏好本地保存；移动端同一开关控制覆盖层，Escape返回开关焦点。
