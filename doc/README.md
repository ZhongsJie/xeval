# 项目文档

## 共识与演进

| Document | Responsibility |
| --- | --- |
| [统一术语](../CONTEXT.md) | Task、Trial、Grader、Evidence、Transcript、Outcome 等领域词汇 |
| [系统架构](architecture.md) | 已有能力、目标模块、接口合同、判定与统计原则 |
| [Roadmap](roadmap.md) | 实施依赖、纵向切片、阶段出口和暂缓事项 |
| [开源研究](research/agent-evaluation-frameworks.md) | 固定版本源码证据与采用/不采用建议 |

## 使用与交付

| Document | Responsibility |
| --- | --- |
| [主 README](../README.md) | 当前命令、运行结果及报告使用 |
| [案例构建实践](case-construction.md) | 从真实对话召回、归因、采样、人工确认到评测集维护的流程；不代表已实现能力 |
| [模型评分与模板](evaluation-templates.md) | 内置/自定义评估器、统一观测与模型评分审计 |
| [Suite 与回归门禁](regression-gates.md) | 固定评测集、逐任务对比、质量阈值与 CI artifacts |
| [连接配置](runtime-configuration.md) | 分层 TOML、Agent/评分模型凭据、options 与迁移说明 |
| [Python 编码规范](python-coding-standard.md) | 命名、类型、文档、异步资源合同和 Google 风格的项目适配 |
| [开发与构建](development.md) | 本地检查、打包和提交检查 |

术语以 CONTEXT.md 为准；目标架构与现有实现不一致时，先按文档中的“已实现/待实施”标记判断。改变成功标准、统计分母或存储格式时，需要同步更新架构与使用文档，不能仅修改报告文案。

模型评估与内置指标见 [声明式评估模板](evaluation-templates.md)。

- [本地报告前端与 CLI 查询](report-viewer.md)：固定前端、API、案例/评分器查询和 HTML 迁移。
