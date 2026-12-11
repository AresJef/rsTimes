# rsTimes 1.1.2 代码结构

Python 用户继续从 `rstimes` 及公开子模块导入类和函数。`import rstimes` 推迟载入 pandas 与 Polars，访问依赖对应后端的入口时才加载。内部的 [`_core/`](../src/rstimes/_core/) 处理共享协议与可选后端，[`_pddt/`](../src/rstimes/_pddt/) 和 [`_pldt/`](../src/rstimes/_pldt/) 承载各自的容器适配。[Python 根入口](../src/rstimes/__init__.py)

## Rust workspace

| Crate | 职责与依赖边界 |
| --- | --- |
| `rstimes-core` | 共享解析、日历、单位、时区和格式化。依赖树无 PyO3、Polars，crate 根声明 `#![forbid(unsafe_code)]`。[共享内核](../crates/rstimes-core/src/lib.rs) |
| `rstimes-polars` | 在共享内核上执行 Polars typed-buffer 运算。依赖树无 PyO3、NumPy，crate 根声明 `#![forbid(unsafe_code)]`。[Polars 内核](../crates/rstimes-polars/src/lib.rs) |
| `rstimes` | 薄 PyO3 宿主层负责 Python 参数准备、转换、异常及扩展注册。Polars Expr 在宿主入口冻结配置，worker 使用 Rust 数据与原生缓冲。[宿主扩展](../rust/lib.rs) · [Polars 插件导出](../rust/pldt/plugins.rs) |

共享内核的 [`RegionalZone`](../crates/rstimes-core/src/zone/regional.rs) 统一 DST 候选、周期边界和 snap。宿主适配保留真实 Python 时区回调，Polars worker 使用原生区域实现。[`date_transform::roles`](../crates/rstimes-core/src/date_transform.rs) 为标量、pandas 和 Polars 共用分量角色与顺序。Delta 的 [`CanonicalRecord`](../crates/rstimes-core/src/delta/value.rs) 统一 17 个规范字段的顺序和范围校验。Python Delta 的 v2 状态四元组第三项是 17 个整数的元组，该位置拒绝 `bytes(144)`。Polars Binary 伴随列和标量 Delta Expr 使用 136 字节的小端记录。Python pickle 归约的私有重建实参在同一记录前加 8 字节标记，生成 144 字节载荷，并单独传递业务状态。

Polars 插件参数由 [`rstimes-polars::wire`](../crates/rstimes-polars/src/wire.rs) 及各运算的原生参数类型定义。宿主的 [`py_serde.rs`](../rust/py_serde.rs) 在接线时将同一份可序列化数据变成 SDK kwargs。worker 用该协议解码，错误文本在 SDK 导出边界处理内嵌 NUL。原 `boundary.rs` 的区域规则已归入共享内核，宿主不再保留 3.13 专用的旧哈希分支。批量 Python 输出先收集至 Rust 缓冲，再创建完整列表，移除了直接写入 `PyListObject` 布局的路径。

## 按公开入口找实现

| 入口 | 从这里看 | 下一层 |
| --- | --- | --- |
| Delta | [公开接口](../src/rstimes/delta.pyi) | [宿主状态](../rust/delta/) · [共享时长运算](../crates/rstimes-core/src/delta/) |
| Parser 与 Configs | [公开解析函数、配置与存根](../src/rstimes/parser.pyi) | [宿主入口](../rust/parser.rs) · [词表、扫描、ISO 与解析结果](../crates/rstimes-core/src/parser/) |
| Pydt | [Python 接口](../src/rstimes/pydt.py) | [标量日期适配](../rust/pydt/mod.rs) |
| Pddt | [pandas 日期索引与访问器](../src/rstimes/pddt.py) | [Python 容器适配](../src/rstimes/_pddt/) · [整列准备、运算和查询](../rust/pddt/) |
| Pldt、Series.pldt、Expr.pldt | [Polars 类与命名空间](../src/rstimes/pldt.py) | [Python 容器与命名空间适配](../src/rstimes/_pldt/) · [Polars 宿主层](../rust/pldt/) · [原生计算](../crates/rstimes-polars/src/) |

改一个日历规则时，先确认它适用的接收者，再查[共享日历](../crates/rstimes-core/src/calendar.rs)、[字段查询](../crates/rstimes-core/src/calendar_query.rs)或[单位精度](../crates/rstimes-core/src/precision.rs)。eager 调用交付结果列，惰性表达式需要在 `select` 或 `collect` 中物化。公开返回类型、有效位、时区和错误阶段见[批准契约](decisions/README.md)。测试在 [tests](../tests/)，正式性能所用的公开调用在 [benchmarks/release](../benchmarks/release/)。

Pydt、Pddt 和 errors 在 Python 实现中内联 PEP 561 注解。Delta、Parser 及 Pldt 的扩展或动态表面通过存根交付。维护 Pldt 时，在运行时定义维护 docstring，在 [`pldt.pyi.in`](../tools/stubs/pldt.pyi.in) 维护存根声明，并在 [`pldt_docs.toml`](../tools/stubs/pldt_docs.toml) 维护接收者专用差量。运行 [`generate_pldt_stubs.py`](../tools/generate_pldt_stubs.py) 生成存根。`--check` 核验生成结果与已提交的 `src/rstimes/pldt.pyi` 逐字节一致（含文档版本链接），并核验 `Pldt`、`Series.pldt`、`Expr.pldt` 三个接口的运行时签名投影。

私有 [`_native.pyi`](../src/rstimes/_native.pyi) 保留手工类型签名。[`check_typing.py`](../tools/check_typing.py) 动态自省已安装扩展的全部顶层函数和导出类，与存根及其公开再导出声明双向核验签名，并检查 Python 直接 FFI 调用点的参数绑定。公开文档门禁按模块优先读取安装包中的 `.pyi`，缺少时读取带内联注解的 `.py`。
