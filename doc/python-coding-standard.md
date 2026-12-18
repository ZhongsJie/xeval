# Python 编码规范

适用范围：`src/`、`tests/` 和仓库维护的 Python 工具。新增、修改、重构和审查这些代码时均须遵循。

依据 [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html)，
结合 xeval 当前 Python 版本、模块职责、Ruff 配置和已有文档合同制定。
核对日期：2026-10-29。本规范是仓库内的执行依据；Google 指南作为设计参考，
具体差异以本规范为准。语言规则沿用 [AGENTS.md](../AGENTS.md) 的 Code language。

## 1. 适用方式与项目差异

改动时检查所有受影响的符号及调用合同；不因现有代码存在相同写法就继续引入不清晰的实现。
旧代码按本次改动范围逐步整理，避免把功能修改扩展为无关的全仓库格式重写。

| 项目 | xeval 约定 | 与 Google 指南的关系 |
| --- | --- | --- |
| 格式与静态检查 | 使用项目配置的 Ruff lint/format | 不引入 Pylint、额外格式化器作为提交前提 |
| Python 行宽 | 100 字符；docstring 摘要仍最多 80 字符 | Google 默认 80；项目保留当前 Ruff 配置 |
| 导入方式 | 完整包路径，允许直接导入类型、异常和函数 | 不强制全部改为仅导入模块 |
| 类型语法 | Python 3.11+，内置泛型和 `T \| None` | 以 pyproject.toml 支持版本为约束 |
| 文档覆盖 | 全部生产模块、类和公开调用接口有 docstring | 沿用项目更严格的覆盖要求，详见第 4 节 |
| 测试 | pytest、异步测试和模拟 HTTP | 简单测试无需仪式性 docstring |

`pyproject.toml`、`uv.lock`、`.pre-commit-config.yaml` 是工具与版本的权威配置。
修改这些配置时同步核对本规范，不能仅凭规范文字声称某项检查已经自动启用。

## 2. 命名与领域表达

- 模块、函数、参数、属性使用 snake_case；类和异常使用 PascalCase；常量使用 UPPER_SNAKE_CASE。
- 名称说明对象和用途：使用 `evaluation_model`、`template_definition`、`capture_status`，
  在需要区分角色时使用 `agent_client`、`evaluation_model_client`，避免含糊的 `judge`、`obj`、`tmp`。
- 短作用域内含义唯一时可以使用 `path`、`event`、`task`、`error`；不必机械地给每个局部变量添加领域前缀。
- 除常规迭代下标、`self`、`cls` 和已注明的数学公式符号外，优先使用完整名称；不覆盖 `id`、`list` 等内置名称作为局部变量。
- 内部实现使用单下划线前缀。对外数据字段确实需要 `id`、`input` 等名称时，保留清晰的 schema 合同。
- 领域术语遵循 [CONTEXT.md](../CONTEXT.md)：Task、Trial、Grade、Transcript、Outcome 各有独立含义。
  新增标识不再使用 Run 表示 Trial；`xeval run` 作为命令名保留。

## 3. 导入、排版与表达式

- 使用 `xeval.domain.models` 等完整包路径；标准库、第三方库和项目导入由 Ruff 排序。
  避免星号导入、相对导入和含糊别名。需要体现来源时导入模块；少量常用类型可以直接导入。
- 默认把导入放在模块顶部；可选依赖、入口启动成本或循环依赖确需局部导入时，使原因和作用域明确。
  出现循环依赖先审视模块职责，不用大量延迟导入掩盖依赖方向。
- 使用 4 空格缩进；换行、空行、括号、尾逗号和引号交给 Ruff format。通过括号自然换行。
- 一个表达式完成一件易读的事。推导式保持单层迭代和简单筛选；多层循环或复杂条件写成普通语句。
  三元表达式只表达简单二选一，复杂分支使用 if/elif/else。
- 默认参数使用不可变值；集合默认值在函数内创建，Pydantic/dataclass 使用 default_factory。
  模块常量与调用状态分开，Trial、会话、并发计数由对应实例持有。
- 用 `is None` 区分缺失和合法的 `0`、`False`、空集合。JSON 比较保持布尔和数值的语义差异。

## 4. Docstring 与注释

本节完整承接原 AGENTS.md 的 Python docstring 合同，不降低覆盖范围。

- 每个生产模块、类、异常、公开函数、方法、生成器和属性必须有 docstring。
  非简单私有辅助函数也必须有；仅当名称和类型已完整说明一个小型私有函数时才可省略。
- 使用三双引号；摘要一行、不超过 80 字符、以句号结束。详细说明前空一行。
  摘要说明调用者能观察到的行为，避免逐行复述实现。
- 按需使用 Google 风格的 Args、Returns、Yields、Raises、Attributes 节。
  类型已在注解中表达时不机械重复；重点说明输入约束、返回/产出含义、相关异常、副作用、资源所有权和生命周期。
- 改变行为时同时更新文档。装饰器、覆写方法描述调用者实际看到的合同；属性说明其代表的值。
  生成器使用 Yields，并说明提前结束时的资源清理方式。
- 注释解释不明显的限制、取舍和原因。过期注释随代码一起改；让代码本身表达显然的步骤。
- 测试模块与直接表达断言的简单测试函数无需形式化 docstring。
  fixture、fake、helper 及具有特殊准备、生命周期、外部依赖或调用方式的测试应说明这些条件。
- 完成前逐个核对受影响符号的文档覆盖和准确性；Ruff 通过不能代替人工核对。

示例中的类型与行为均显式声明：

```python
async def assess(
    self,
    request: EvaluationRequest,
) -> ModelAssessment:
    """Assess selected observations using the configured model.

    Args:
        request: Rendered prompts containing only the selected observations.

    Returns:
        A validated assessment with separately reported token usage.

    Raises:
        ModelEvaluationError: If the provider fails or returns an invalid verdict.
        asyncio.CancelledError: If the caller cancels the request.
    """
```

## 5. 类型、模型与接口

- 生产公开接口、模块间接口及非简单私有函数声明参数和返回类型，包括明确的 `-> None`。
  `self`、`cls` 通常无需重复注解；测试函数的直接 fixture 参数无需批量补注解。
- 使用 `list[str]`、`dict[str, ...]`、`T | None`。返回结构有稳定业务含义时定义模型或 dataclass，
  只需读取时优先用 Sequence、Mapping 等接口表达调用约束。
- `Any` 用在尚未归一化的外部接口等确实未知的场合；跨模块传递前校验并收窄。
  稳定的业务结构避免不断扩张的 `dict[str, Any]`。
- 配置、Task、模板和外部响应在进入业务逻辑时校验；校验规则与对应模型放在一起。
  使用显式分支/异常处理不可信输入，生产校验不依赖可被优化移除的 assert。
- Protocol 说明可替换实现必须满足的行为；接口文档包括错误模式、并发约束和资源所有权。
  业务模型不依赖 HTTP 客户端、模型供应商或 HTML 渲染。
- 小接口承载明确职责。重复逻辑在其所属模块集中处理；避免只转发参数、无独立合同的包装层。
  具体职责遵循 [架构说明](architecture.md)，不另建同义领域模型。

## 6. 异常、取消与资源

- 使用有明确含义的异常并以 Error 结尾。在能处理错误的层捕获具体类型，try 块覆盖必要操作即可。
  宽泛捕获仅用于明确的 Trial 隔离或清理位置，并记录、转换或重新抛出错误。
- 供应商调用错误、观测不足、明确的评分失败分别表达；不要把程序错误或存储失败伪装为评分不通过。
  记录可理解的错误位置与类别，避免在错误文本、日志或异常链中输出凭据和原始敏感输入。
- 异步取消默认向上传播；在 Trial 编排处转换为取消结果时，保留已采集记录并停止后续工作。
  异步函数中使用可等待的 I/O；并发、超时和排队行为由对应拥有者明确管理。
- 谁创建资源谁负责关闭；注入的 HTTP 客户端默认由调用方拥有。
  文件使用上下文管理器；异步流、客户端和任务在超时、异常、取消下也必须完成约定清理。
- 序列化凭据使用私密字段，快照与 repr 明确排除。header/凭据只送往所属目标，
  Agent 连接和 evaluation_model 连接保持独立。

## 7. 本项目的数据与配置约束

- 适配器把厂商事件转换为统一 Event；评估器使用统一观测和捕获完整性信息。
  原始 Evidence 用于诊断和协议控制，不作为评估器的厂商字段依赖。
- Transcript、评分结论和实际 Outcome 分开；unknown、未上报 Token 与零值分开。
  新增评分和统计逻辑应说明所需观测、分母、阈值以及证据不足时的结果。
- 运行参数从分层 TOML 加载，Task 和评估模板使用 YAML；解析、校验、默认值和路径解析集中在所属模块。
  Task 自有资源按任务目录解析，不以配置逻辑控制实际 Agent 工作目录。
- 模板是数据声明，替换变量不执行用户代码；输出给 HTML 的观测和配置文本必须转义。
  模板审计记录与原始 Agent 记录分别保存，报告生成只读取已有产物。

仓库维护的评估模板文件统一使用 `snake_case.yaml`，例如 `task_completion.yaml`、
`person_query_quality.yaml`。Task 中的 evaluator 类型标识及模板 name 使用 PascalCase，
例如 `TaskCompletion`；通过显式映射关联资源文件，不把类型名当作文件名。
这条命名约定适用于评估模板，不改变 Task package 目录已有的业务命名规则。

## 8. 测试、审查与完成条件

Python 变更报告完成前必须运行：

```sh
uv run --frozen pytest -q
uv run --frozen ruff check src tests
uv run --frozen ruff format --check src tests
```

新增用例验证外部可见行为和有意义的失败模式，不为格式或简单转发增加同构测试。
HTTP/模型流程默认使用模拟接口；本地测试不隐式依赖真实凭据、工作台或付费模型。
修改异步或持久化逻辑时，覆盖相应的取消、清理、部分结果和未知状态行为。

使用 `.pre-commit-config.yaml` 中已有 hooks 检查改动文件，审阅自动修复。
纯文档变更执行适用文档检查即可；未修改 Python 时不要求仅为规范文档重跑完整测试。
当前未配置独立类型检查器、Pylint 或 docstring 覆盖检查，不能声称 Ruff 已覆盖这些规则。

审查每个受影响模块时确认：命名和职责清楚、输入输出类型明确、异常/所有权有合同、
文档随行为更新、必要测试有结果、配置与凭据没有泄漏。规范文本不替代运行证据；
无法完成某项检查时写明未执行项与实际原因。

## 9. 参考与规则维护

Google 原文的相关入口：
[Imports](https://google.github.io/styleguide/pyguide.html#s2.2-imports)、
[Exceptions](https://google.github.io/styleguide/pyguide.html#s2.4-exceptions)、
[Line length](https://google.github.io/styleguide/pyguide.html#s3.2-line-length)、
[Docstrings](https://google.github.io/styleguide/pyguide.html#s3.8-comments-and-docstrings)、
[Naming](https://google.github.io/styleguide/pyguide.html#s3.16-naming)、
[Type annotations](https://google.github.io/styleguide/pyguide.html#s3.19-type-annotations)。

这些链接提供设计依据；本文的项目差异、领域规则和检查义务是 xeval 的本地约定。
新增例外应在本规范相应章节记录适用条件和原因，不用局部注释或本机技能静默放宽仓库规则。
