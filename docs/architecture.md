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

公开入口优先原生直出：独立计算由 Rust 直出并配存根；原生父类的标量方法在保留绑定与子类语义时可由原生基类承载；第三方容器按阶段收口自有准备与计算（`Expr` 保持准备冻结与 SDK 注册分离），Python 仅留最薄宿主委托与 SDK 接线；异常、懒加载等共享支持按职责保留。

## 共享能力表

表中 core 模块相对 `crates/rstimes-core/src/`，Python 的 `_core` 相对 `src/rstimes/`。

| 问题或能力域 | 首查共享处 | 必须保留的差异与配对 |
| --- | --- | --- |
| 单位、有效位、批量配对 | `epoch`、`precision`、`batch_shape`、[range_generate](../crates/rstimes-core/src/range_generate.rs)（含 `endpoint` 端点坐标与请求单位校验） | `physical_range` 的下限由调用端传入。[Pddt](../rust/pddt/range.rs) 为 NaT 留出 MIN，从 MIN+1 开始；[Pldt](../rust/pldt/range.rs) 以独立有效位保留 MIN。`precision` 同时提供二进制浮点到微秒的单次精确舍入。 |
| 日历、周期、时区、序列 | `calendar`、[calendar_query](../crates/rstimes-core/src/calendar_query.rs)（含 `is_whole_second_invariant`）、[civil](../crates/rstimes-core/src/civil.rs)（微秒/字段拆装与整小时固定步长快路）、[period](../crates/rstimes-core/src/period.rs)（`round_up` 半偶数进位、整秒不变/无操作判定与宽边界）、[boundary_count](../crates/rstimes-core/src/boundary_count.rs)（`diff` 词表单一事实源）、`range_calendar`、`range_generate`、[zone](../crates/rstimes-core/src/zone/regional.rs) | 共用 DST 候选、周期边界、整秒不变与 snap。宿主经 `date_input::whole_second_zone` 仅放行精确标准时区并保留真实时区回调；worker 使用原生区域规则，分别核容器容量。 |
| 文本、数值解析与格式化 | [parser](../crates/rstimes-core/src/parser/)（含 [iso_factory](../crates/rstimes-core/src/parser/iso_factory.rs) 标量/列共享严格 ISO 与 [formatted](../crates/rstimes-core/src/parser/formatted.rs) 去重数值指令表）、[宿主解析](../rust/parser/)、`rust/numeric_epoch.rs`、[数值规则](NumericParsing.md) | [formatting.py](../src/rstimes/_core/formatting.py) 仅准备 strptime 输入。strftime 与文本/浮点秒输出查 [strftime_plan](../crates/rstimes-core/src/format/strftime_plan.rs)（单遍流式原生渲染与系统回退预展开）、[temporal_output](../crates/rstimes-core/src/format/temporal_output.rs)（单次精确 `seconds_float`、`write_signed_year` 与缓冲复用 `ctime_text`）及 [strftime_output](../rust/strftime_output.rs)。降级保留首次 default 准备结果与失败阶段。 |
| 真实协议、缓存、懒加载 | `_core/optional.py`、`_core/localization.py`、`rust/{interop,python_cache,host_zone,localization}.rs` | 区分主动请求与被动识别。锁外准备可重入对象，按 C05.2 保留告警升错后的重试。孤立代理选择器/单位经 `date_input` 走安全预览 `ValueError`。 |
| 批量缓冲、Expr、错误 | [error](../crates/rstimes-core/src/error.rs)、[Polars 内核](../crates/rstimes-polars/src/)、[error_context](../rust/error_context.rs) | 同步核对下方 ISO 表、`timedf` / `utctimedf` 的九组列数据与独立掩码（数据合计 17B/行） 与插件版本。Pddt 统一 `InputBytes` 直读与无 GIL 批写；Pldt eager 查询/日历分量/时区/标量广播/`pl.Null`/带 `default` 字符串走单次提取直出，Expr worker 独立解码线协议、零 Python 接触。 |
| Delta 纳秒值与三种载体 | [CanonicalRecord](../crates/rstimes-core/src/delta/value.rs)、[宿主 Delta](../rust/delta/)、[Polars 打包](../rust/pldt/arithmetic.rs) | 共用 17 字段顺序与范围，各入口独立校验载体，见下方 C22.2 对照。 |
| 状态、复制、子类协议 | [Python 协议](../src/rstimes/_core/protocol.py)、`rust/{protocol,state}.rs`、`_pddt/state.py` 与 `_pldt/state.py` | 区分新日期构造和恢复。深复制保留 memo 图关系，核心载荷与业务状态分开。 |
| 时间字段变换与比较 | [date_transform::roles](../crates/rstimes-core/src/date_transform.rs)、`rust/{date_input,date_parts,temporal_operand,temporal_target,pydt_compare}.rs` | 共享分量角色与顺序，保留各端目标资格、精度和反向比较协议。 |

## 跨语言修改要成对核对

- **ISO 表**　[queries.rs](../rust/pddt/queries.rs) 按列写入本机字节序的年、周、星期。
  [ops.py](../src/rstimes/_pddt/ops.py) 按每元素 8/4/4 字节解包，长度为 n 时三列偏移为 0、8n、12n。
  同时核对[字段类型与缺失](decisions/isocalendar-year-int64-20261123.md)。
- **`timedf` / `utctimedf` 列式缓冲**　[exports.rs](../rust/pddt/exports.rs) 的 `_pddt_time_table` 缓存同日计算结果，返回九组独立的 `(PyByteArray, PyByteArray)`，每组包含列数据和长度等于行数的缺失掩码。九列数据合计 17 字节/行（`Int64` 年 8B、6 个 `Int8` 字段各 1B、`Int16` 年内日 2B、`Int8` `tm_isdst` 1B）。[ops.py](../src/rstimes/_pddt/ops.py) 按 `_TM_KEYS` / `_TM_DTYPES` 逐列配对，交由 [compat.py](../src/rstimes/_pddt/compat.py) 的 `_integer_frame` 装配为可空 `IntegerArray` 列。pandas 缓冲能力探测通过时直接零拷贝装配。
- **各端出口直出边界**　Pddt 全链路统一消费不可变快照 `InputBytes`（已移除旧 `pack_ticks`），固定区原生 `strftime` 经 [rust/pddt/strftime.rs](../rust/pddt/strftime.rs) 释 GIL 写入共享 UTF-8 缓冲，固定时长/日期相减经 [operands.rs](../rust/pddt/operands.rs) 无 GIL 直写原生刻度，Polars `Duration` 操作数直接跨 Arrow 读取（无 `to_numpy()` 中转）。Pldt eager 路径直接消费已校验目标列、日历分量、已准备时区、`pl.Null` 列与带 `default` 单次提取结果，并在跨 Arrow C schema 导出前守卫嵌套类型与含 NUL 字段名；Expr worker 始终独立解码线协议，严禁接触 Python 对象。
- **`diff` 词表导出**　[boundary_count.rs](../crates/rstimes-core/src/boundary_count.rs) 定义 `Bucket::SPELLINGS` 与 `Inclusive::SPELLINGS`，由 [rust/lib.rs](../rust/lib.rs) 导出为 `_DIFF_UNITS` / `_DIFF_INCLUSIVE` 供创建期校验共用。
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
| Pydt | [公开存根](../src/rstimes/pydt.pyi) · [Python 薄壳](../src/rstimes/pydt.py) | [标量日期适配](../rust/pydt/mod.rs) |
| Pddt | [Public stub](../src/rstimes/pddt.pyi) · [pandas 日期索引与访问器](../src/rstimes/pddt.py) | [Python 容器适配](../src/rstimes/_pddt/) · [整列准备、运算和查询](../rust/pddt/) |
| Pldt、Series.pldt、Expr.pldt | [Polars 类与命名空间](../src/rstimes/pldt.py) · [完整静态文档](../src/rstimes/pldt.pyi) | [Python 容器与命名空间适配](../src/rstimes/_pldt/) · [Polars 宿主层](../rust/pldt/) · [原生计算](../crates/rstimes-polars/src/) |

改一个日历规则时，先确认它适用的接收者，再查[共享日历](../crates/rstimes-core/src/calendar.rs)、[字段查询](../crates/rstimes-core/src/calendar_query.rs)或[单位精度](../crates/rstimes-core/src/precision.rs)。eager 调用交付结果列，惰性表达式需要在 `select` 或 `collect` 中物化。公开返回类型、有效位、时区和错误阶段见[批准契约](decisions/README.md)。测试在 [tests](../tests/)，正式性能所用的公开调用在 [benchmarks/release](../benchmarks/release/)。

The stubs for `__init__`, `delta`, `parser`, `pydt`, `pddt` and `pldt` define the
public signatures and full documentation. Runtime help uses one-line summaries.
The pure Python module `errors.py` keeps its annotations and docs inline.

The handwritten `pddt.pyi` owns the arithmetic overloads. Its nine pandas
override exceptions (`TY053–TY061`) cover the same contracts as the original
implementation. [Caller checks](../tests/typing/public_valid.py) verify that
date subtraction returns a `TimedeltaIndex` and shifts preserve the subclass.

Pldt 的[生成器](../tools/generate_pldt_stubs.py)从 [tools/stubs](../tools/stubs/) 读取声明、按实现类组织的英文母版 `pldt_sources.toml` 和角色投影规则 `pldt_docs.toml`。运行期只保留实现摘要。生成器用运行期 AST 核对摘要、签名与注册，`--check` 逐字节核对存根。[安装包文档检查](../tools/check_public_docs.py)按实际归属核对摘要，验证完整投影和版本链接并运行 doctest。wheel 携带展开后的存根，母版留在开发树。

`Pydt` 通过不可变的原生基类 `_PydtBase` 真继承 `datetime`。基类直接提供方法、类工厂和只读属性，`pydt.py` 保留构造、协议委托和实例状态恢复等 Python 边界。`pydt.pyi` 是公开签名与完整示例的唯一声明来源，`_native.pyi` 只声明基类继承关系和活跃私有桥。文档与类型门禁按实际描述符核对摘要、绑定和参数，比较与哈希槽按 `datetime` 签名单独核验。
修改签名、生成存根和核对安装包时按[类型检查指南](type-checking.md)执行。
