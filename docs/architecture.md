# rsTimes 1.1.2 代码结构

Python 用户继续从 `rstimes` 及公开子模块导入类和函数。`import rstimes` 推迟载入 pandas 与 Polars，访问依赖对应后端的入口时才加载。内部的 [`_core/`](../src/rstimes/_core/) 处理共享协议与可选后端，[`_pddt/`](../src/rstimes/_pddt/) 和 [`_pldt/`](../src/rstimes/_pldt/) 承载各自的容器适配。[Python 根入口](../src/rstimes/__init__.py)

## Rust workspace

| Crate | 职责与依赖边界 |
| --- | --- |
| `rstimes-core` | 共享解析、日历、单位、时区和格式化。依赖树无 PyO3、Polars，crate 根声明 `#![forbid(unsafe_code)]`。[共享内核](../crates/rstimes-core/src/lib.rs) |
| `rstimes-polars` | 在共享内核上执行 Polars typed-buffer 运算。依赖树无 PyO3、NumPy，crate 根声明 `#![forbid(unsafe_code)]`。[Polars 内核](../crates/rstimes-polars/src/lib.rs) |
| `rstimes` | 薄 PyO3 宿主层负责 Python 参数准备、转换、异常及扩展注册。Polars Expr 在宿主入口冻结配置，worker 使用 Rust 数据与原生缓冲。[宿主扩展](../rust/lib.rs) · [Polars 插件导出](../rust/pldt/plugins.rs) |

## 按公开入口找实现

| 入口 | 从这里看 | 下一层 |
| --- | --- | --- |
| Delta | [公开接口](../src/rstimes/delta.pyi) | [宿主状态](../rust/delta/) · [共享时长运算](../crates/rstimes-core/src/delta/) |
| Parser 与 Configs | [公开解析函数、配置与存根](../src/rstimes/parser.pyi) | [宿主入口](../rust/parser.rs) · [词表、扫描、ISO 与解析结果](../crates/rstimes-core/src/parser/) |
| Pydt | [Python 接口](../src/rstimes/pydt.py) | [标量日期适配](../rust/pydt/mod.rs) |
| Pddt | [pandas 日期索引与访问器](../src/rstimes/pddt.py) | [Python 容器适配](../src/rstimes/_pddt/) · [整列准备、运算和查询](../rust/pddt/) |
| Pldt、Series.pldt、Expr.pldt | [Polars 类与命名空间](../src/rstimes/pldt.py) | [Python 容器与命名空间适配](../src/rstimes/_pldt/) · [Polars 宿主层](../rust/pldt/) · [原生计算](../crates/rstimes-polars/src/) |

改一个日历规则时，先确认它适用的接收者，再查[共享日历](../crates/rstimes-core/src/calendar.rs)、[字段查询](../crates/rstimes-core/src/calendar_query.rs)或[单位精度](../crates/rstimes-core/src/precision.rs)。eager 调用交付结果列，惰性表达式需要在 `select` 或 `collect` 中物化。公开返回类型、有效位、时区和错误阶段见[批准契约](decisions/README.md)。测试在 [tests](../tests/)，正式性能所用的公开调用在 [benchmarks/release](../benchmarks/release/)。

改 Polars 签名时，更新 [`tools/stubs/`](../tools/stubs/) 中的模板与签名来源，再运行 [`tools/generate_pldt_stubs.py`](../tools/generate_pldt_stubs.py) 生成 [`src/rstimes/pldt.pyi`](../src/rstimes/pldt.pyi) 的 Pldt、Series、Expr 三处存根块。[`src/rstimes/_native.pyi`](../src/rstimes/_native.pyi) 的类型注解由开发者手工维护，脚本通过 AST 核验受审 FFI 参数形状及调用点的参数绑定。CI 运行 `tools/generate_pldt_stubs.py --check`，核验生成结果的字节一致性、三个接口及 FFI 边界。
