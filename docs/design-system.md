# xeval design system

面向 Agent 评测调查的高密度 Operate 界面。用户指定配色和字体优先，当前 React + TypeScript 迁移保持已选视觉方向。唯一 CSS token 实现在 frontend/report/src/style.css。

## 基础规范

| 用途 | 色值 |
| --- | --- |
| Page | #F8FAFC |
| Surface | #FFFFFF |
| Primary text | #172B3A |
| Secondary text | #64748B |
| Brand / focus | #0F766E |
| Success | #15803D |
| Failure | #DC2626 |
| Warning | #D97706 |
| Divider | #E2E8F0 |

浅色徽标上的小字使用配对的较深语义前景，danger #B91C1C、warning #92400E；不能机械地将品牌/状态基色用于所有背景。控件边界 #7C8A9B，分割线不承担唯一控件识别。状态必须带文字。

Inter 英文/数字字体本地打包，中文系统 sans；正文13–14px，辅助12px，标题24px，KPI25px。数字 tabular-nums，常规文本400–550权重。间距4/8/12/16/24/32；1px边框，控件小圆角，阴影仅悬浮层。无装饰渐变或自动动画。

## 组件与状态

React UI 原语为 Button、IconButton、Badge、Popover、Pager、ErrorPanel、Loading；Portal 用于不被表格裁切的预览层，dialog 用于 Trial 调查。原生按钮、表单、select 保留键盘行为。桌面控件紧凑，粗指针目标44px。focus-visible 明确，支持 reduced-motion。加载有状态宣告，空结果可清条件，错误有就近说明/Retry。

默认 Task 行约62px，名称/ID两层；Input/Output单行省略，全文在浮层。长列横向滚动只发生在表格容器，Task/Details桌面固定，≤600px随表格滚动；手机保留同一表格语义。自定义列直接使用 TanStack 的顺序、显隐、宽度状态，不能另建互不一致的列配置。

Result 不等于 Execution，也不等于 Assessment。Task 显示分布，Trial 显示单次状态。Task token为全样本已知值均值，按input/output独立覆盖；缺失不填0。Grader精确ID独立展示，无跨Grader总分。

## 规范取舍

用户指定 Inter 优先于通用字体反模式警告；产品采用 sentence case，Task/Trial/Grader保留领域专名。离线字体和本地资产优先于在线CDN建议。100条服务端分页保持有界，未引入虚拟化。浏览器验证不等同真实触屏/屏幕阅读器认证。

Scoring: 评估器标题区使用独立青/蓝/紫/灰色调，具体 token 与色值见根 DESIGN.md；颜色只区分分组，passed/failed 保持统一语义徽标。断言编号、配置规则、原始理由和证据分层展示。Trial 总耗时/Token/Capture 只在顶部状态区显示，正文保留真正的单轮指标。
