# rsTimes 开发文档

日常开发从项目根开始。用户接口见[项目说明](../README.md)、对应安装包的 docstring 和[英文文档站](https://aresjef.github.io/rsTimes/)。

| 要做的事 | 入口 |
| --- | --- |
| 启动 demo | [演示指南](../demo/README.md) |
| 构建或跑测试 | [本机开发](development.md) · [测试规范](testing.md) |
| 找 Python 类、Rust 实现和插件 | [代码结构](architecture.md) |
| 查行为、例外和批准出处 | [开发指引](../AGENTS.md) · [核心断言](decisions/core-assertions.md) · [产品决定](decisions/README.md) |
| 查类型或自由线程支持 | [类型检查](type-checking.md) · [自由线程](free-threaded-python.md) |
| 查发行说明、迁移与恢复记录 | [2.0.0 发行说明](releases/v2.0.0.md) · [发行档案](releases/) · [证据范围](RELEASING.md) |
| 修改英文开发者网站 | 主仓独立工作树 `.local/worktrees/pages/documentation/`，修改前须获授权。 |
| 比较历史版本 | 主仓本机归档 `reference/versions/<version>/source/` 与同级 `IDENTITY.json`。 |
| 查数值文本规则 | [数值解析](NumericParsing.md) |
| 准备下一次发行 | [发行程序](RELEASING.md) |
