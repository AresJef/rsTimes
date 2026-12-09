# rsTimes 1.1.1 代码结构

Python 用户从 `rstimes` 导入类或函数。Python 层接入 pandas、Polars 和它们的公开对象，Rust 处理解析、日期字段、单位与日历计算。先找要看的入口，再跟到对应实现。[Python 根入口](../src/rstimes/__init__.py) · [Rust 扩展注册](../rust/lib.rs)

| 入口 | 从这里看 | 下一层 |
| --- | --- | --- |
| Delta | [公开接口](../src/rstimes/delta.pyi) | [Rust 时长运算与状态](../rust/delta/) |
| Parser 与 Configs | [公开解析函数、配置与存根](../src/rstimes/parser.pyi) | [解析入口](../rust/parser.rs) · [词表、扫描、ISO 与解析结果](../rust/parser/) |
| Pydt | [Python 接口](../src/rstimes/pydt.py) | [标量日期运算](../rust/pydt.rs) |
| Pddt | [pandas 日期索引与访问器](../src/rstimes/pddt.py) | [整列准备、运算和查询](../rust/pddt/) |
| Pldt、Series.pldt、Expr.pldt | [Polars 类与命名空间](../src/rstimes/pldt.py) | [Polars 计算、字段与插件](../rust/pldt/) |

改一个日历规则时，先确认它适用的接收者，再查[共享日历](../rust/calendar.rs)、[字段查询](../rust/calendar_query.rs)或[单位精度](../rust/precision.rs)。eager 调用交付结果列，惰性表达式需要在 select 或 collect 中物化。公开返回类型、有效位、时区和错误阶段以[批准契约](decisions/README.md)为准。测试在 [tests](../tests/)，正式性能所用的公开调用在 [benchmarks/release](../benchmarks/release/)。
