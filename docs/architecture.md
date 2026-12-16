# rsTimes 代码结构

从[公开 Python 入口](../src/rstimes/__init__.py)查调用方式，从下表决定代码归属。
`import rstimes` 推迟载入 pandas 与 Polars，访问对应入口时才加载。

## 第一层导航 · 职责与双向隔离

| 层次 | 负责什么 | 隔离边界 |
| --- | --- | --- |
| `crates/rstimes-core` | 日期、单位、解析与格式化的共同语义 | 不依赖 PyO3 或 Polars，不接收宿主特化开关 |
| `crates/rstimes-polars` | 基于 core 的 Polars 原生列计算与插件参数协议 | 不依赖 PyO3 或 NumPy，worker 只读取 Rust 字段与 typed buffers |
| `rust/` 顶层共享模块与 [`src/rstimes/_core/`](../src/rstimes/_core/) | PyO3 参数准备、真实协议、异常、缓存与 Python 适配 | 在宿主完成 Python 工作，Expr 先冻结快照，worker 禁止重新 attach |
| `rust/{pydt,pddt,pldt}/` 与 `src/rstimes/_{pddt,pldt}/` | 单一容器薄壳、宿主委托与结果包装 | 出口优化留在本端，不复制微改共享算法 |

两个独立 crate 均声明 `#![forbid(unsafe_code)]`。进入宿主后仍优先安全 Rust。
共享层接收有业务含义的值、容量与规则。各端自行决定读取时点、回调、有效位和失败阶段。

## 第二层导航 · 实时模块索引

新增或移动模块时先查这些根入口，实际声明和导出以源码为准。

- [core 模块](../crates/rstimes-core/src/lib.rs)列出纯 Rust 算法。
- [Polars 模块](../crates/rstimes-polars/src/lib.rs)列出列运算与 wire 协议。
- [宿主入口](../rust/lib.rs)列出共享桥接、接收者与扩展注册。[插件导出](../rust/pldt/plugins.rs)连接 SDK。
- [Python 共享包](../src/rstimes/_core/__init__.py)说明各适配模块的分工。

## 新代码归位

按顺序判断。若一个入口同时包含几类工作，分开准备、计算和交付。

1. 只需要日期字段、整数或纯算法？放入 `crates/rstimes-core`。
2. 需要 Polars 原生列或表达式计算，且无需 Python？放入 `crates/rstimes-polars`。
3. 多端共用 Python 协议或 PyO3 准备？查 `src/rstimes/_core/` 或 `rust/` 顶层共享模块。
4. 只有某个容器需要的包装或委托？放入对应的 `rust/{pydt,pddt,pldt}/` 或 `src/rstimes/_{pddt,pldt}/`。

## 共享能力表

表中 core 模块相对 `crates/rstimes-core/src/`，Python 的 `_core` 相对 `src/rstimes/`。

| 问题或能力域 | 首查共享处 | 必须保留的差异与配对 |
| --- | --- | --- |
| 单位、有效位、批量配对 | `epoch`、`precision`、`batch_shape`、[range_generate](../crates/rstimes-core/src/range_generate.rs) | `physical_range` 的下限由调用端传入。[Pddt](../rust/pddt/range.rs) 为 NaT 留出 MIN，从 MIN+1 开始。[Pldt](../rust/pldt/range.rs) 以独立有效位保留 MIN。 |
| 日历、周期、时区、序列 | `calendar`、`calendar_query`、`civil`、`period`、`range_calendar`、`range_generate`、[zone](../crates/rstimes-core/src/zone/regional.rs) | 共用 DST 候选、周期边界和 snap。宿主保留真实时区回调，worker 使用原生区域规则，分别核容器容量。 |
| 文本、数值解析与格式化 | [parser](../crates/rstimes-core/src/parser/)、[宿主解析](../rust/parser/)、[数值规则](NumericParsing.md) | [formatting.py](../src/rstimes/_core/formatting.py) 仅准备 strptime 输入。strftime 输出查 [format](../crates/rstimes-core/src/format/) 和 [strftime_output](../rust/strftime_output.rs)。降级保留首次 default 准备结果与失败阶段。 |
| 真实协议、缓存、懒加载 | `_core/optional.py`、`_core/localization.py`、`rust/{interop,python_cache,host_zone,localization}.rs` | 区分主动请求与被动识别。锁外准备可重入对象，按 C05.2 保留告警升错后的重试。 |
| 批量缓冲、Expr、错误 | [error](../crates/rstimes-core/src/error.rs)、[Polars 内核](../crates/rstimes-polars/src/)、[error_context](../rust/error_context.rs) | 同步核对下方 ISO 缓冲和插件版本。区分创建、推 schema 与物化错误，保留可靠位置。 |
| Delta 纳秒值与三种载体 | [CanonicalRecord](../crates/rstimes-core/src/delta/value.rs)、[宿主 Delta](../rust/delta/)、[Polars 打包](../rust/pldt/arithmetic.rs) | 共用 17 字段顺序与范围，各入口独立校验载体，见下方 C22.2 对照。 |
| 状态、复制、子类协议 | [Python 协议](../src/rstimes/_core/protocol.py)、`rust/{protocol,state}.rs`、`_pddt/state.py` 与 `_pldt/state.py` | 区分新日期构造和恢复。深复制保留 memo 图关系，核心载荷与业务状态分开。 |
| 时间字段变换与比较 | [date_transform::roles](../crates/rstimes-core/src/date_transform.rs)、`rust/{date_input,date_parts,temporal_operand,temporal_target,pydt_compare}.rs`、`_core/pydt_calendar.py` | 共享分量角色与顺序，保留各端目标资格、精度和反向比较协议。 |

## 跨语言修改要成对核对

- **ISO 表**　[queries.rs](../rust/pddt/queries.rs) 按列写入本机字节序的年、周、星期。
  [ops.py](../src/rstimes/_pddt/ops.py) 按每元素 8/4/4 字节解包，长度为 n 时三列偏移为 0、8n、12n。
  同时核对[字段类型与缺失](decisions/isocalendar-year-int64-20261123.md)。
- **Transform 插件**　[Python 版本常量](../src/rstimes/_pldt/__init__.py) `_WIRE_VERSION` 必须与 [Rust 常量](../crates/rstimes-polars/src/wire.rs) `wire::VERSION` 同步。
  [transform.py](../src/rstimes/_pldt/transform.py) 在 Expr 分支把前者写入 kwargs 的 `version`，注册 `pldt_transform`。
  [原生 operations.rs](../crates/rstimes-polars/src/operations.rs) 在推断 schema 的 `output_field` 和执行的 `pldt_transform` 分别核对后者。
  [eager 宿主](../rust/pldt/operations.rs) 直接用 Rust 版本构造 Options 并 detach 执行。修改后跑[版本配对测试](../tests/pldt/test_wire_version.py)。
- **Output 插件**　[宿主 output.rs](../rust/pldt/output.rs) 构造带版本的选项，`plugin_data()` 调用 [py_serde::to_dict](../rust/py_serde.rs) 转为 Python 字典。
  [output.py](../src/rstimes/_pldt/output.py) 将字典作为 `prepared` 注册给 `pldt_output`，[原生 output.rs](../crates/rstimes-polars/src/output.rs) 校验版本。
  SDK 错误出口由 `wire::sdk_error` 转义内嵌 NUL，保护 C 字符串边界。
- **解析**　[准备入口](../rust/parser/prepared.rs) 在 eager 路径先执行真实 default 回调，再读取活配置。
  Expr 先冻结配置，再用该快照解析 default，见 [D02](PLDT与Delta纳秒升级最终讨论决定-20261030.md#pldt-d02)。
- **Delta**　按[核心断言 C22.2](decisions/core-assertions.md)，Python v2 状态四元组第三项要求 17 个精确 Python 整数组成的元组，拒绝 144 字节串。
  Polars eager 算术直接借用原生 `TemporalOperand` 切片。只有 Expr 出口 `plugin_column`（Binary 伴随列）和 `plugin_data`（标量 Delta Expr）直接调用 `CanonicalRecord::pack_fields`，每条记录为 136 字节小端数据。
  pickle 私有重建实参另加 8 字节标记，共 144 字节，业务状态另传。

## 按公开入口找实现

| 入口 | 从这里看 | 下一层 |
| --- | --- | --- |
| Delta | [公开接口](../src/rstimes/delta.pyi) | [宿主状态](../rust/delta/) · [共享时长运算](../crates/rstimes-core/src/delta/) |
| Parser 与 Configs | [公开解析函数、配置与存根](../src/rstimes/parser.pyi) | [宿主入口](../rust/parser.rs) · [词表、扫描、ISO 与解析结果](../crates/rstimes-core/src/parser/) |
| Pydt | [Python 接口](../src/rstimes/pydt.py) | [标量日期适配](../rust/pydt/mod.rs) |
| Pddt | [pandas 日期索引与访问器](../src/rstimes/pddt.py) | [Python 容器适配](../src/rstimes/_pddt/) · [整列准备、运算和查询](../rust/pddt/) |
| Pldt、Series.pldt、Expr.pldt | [Polars 类与命名空间](../src/rstimes/pldt.py) | [Python 容器与命名空间适配](../src/rstimes/_pldt/) · [Polars 宿主层](../rust/pldt/) · [原生计算](../crates/rstimes-polars/src/) |

改一个日历规则时，先确认它适用的接收者，再查[共享日历](../crates/rstimes-core/src/calendar.rs)、[字段查询](../crates/rstimes-core/src/calendar_query.rs)或[单位精度](../crates/rstimes-core/src/precision.rs)。eager 调用交付结果列，惰性表达式需要在 `select` 或 `collect` 中物化。公开返回类型、有效位、时区和错误阶段见[批准契约](decisions/README.md)。测试在 [tests](../tests/)，正式性能所用的公开调用在 [benchmarks/release](../benchmarks/release/)。

Pydt、Pddt 和 errors 使用内联注解。Delta、Parser 和 Pldt 通过存根描述扩展或动态接口。
修改签名、生成存根和核对安装包时按[类型检查指南](type-checking.md)执行。
