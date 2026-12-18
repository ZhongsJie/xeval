# Tool-call validation examples

这两个正例分别验证 `directory-search(type=user, keyword=林示例)` 和
`group-search(member_names=[林示例])`，并要求同次调用有明确成功的关联结果。
只读查询，不提交业务写操作。工具参数以目标实际合同为准。

```sh
uv run --frozen xeval validate examples/tool-call-validation
uv run --frozen xeval run --task examples/tool-call-validation --config xeval.toml
```

缺少 call_id、关联结果或明确状态时为 indeterminate；不会只因工具名出现而通过。
每题要求同名工具恰好一次调用；要容许多次查询时，应按成功标准调整 count。
不自动回复确认，未匹配交互为 blocked。

字段、实验身份和重评分说明见 [工具验证、实验比较与重评分](../../doc/evaluation-workflows.md)。
