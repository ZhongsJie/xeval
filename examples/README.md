# 案例目录

案例 YAML 统一按类型存放在 examples 中，每个 Task 案例保留独立目录，
通过 task.yaml 保存定义，模板及其他资源与案例放在一起。

| 类型 | 目录 |
| --- | --- |
| 演示 Task | [demo](demo/README.md) |
| 显式交互 Task | interactions |
| 工具调用验证 Task | [tool-call-validation](tool-call-validation/README.md) |
| 直接模型 API 测试 | [model-evals](model-evals/README.md) |
| 离线测试 Task | fixtures |
| 固定评测集定义 | suites |
| 回归门禁策略 | gates |

离线 fixture 位于 examples/fixtures/fixture-answer/task.yaml，不调用真实 Agent 服务。

复用现有类型目录，在其中添加案例目录，不在仓库根目录另建案例分类。
Task 使用 --task，固定评测集使用 --suite；examples 根目录混合多种 YAML 合同，
不能整体作为 Task 集合加载。

内置引擎模板及 CI/工具配置保持原位置。临时测试 YAML 使用测试临时目录。

团队私有案例可放在 Git 忽略的 `.local/examples/`，保持 Task 目录和自有资源在一起。
公开示例使用演示数据和占位服务地址。
