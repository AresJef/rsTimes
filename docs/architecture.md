# rsTimes 代码结构

从[公开 Python 入口](../src/rstimes/__init__.py)查调用方式，从下表决定代码归属。
`import rstimes` 推迟载入 pandas 与 Polars，访问对应入口时才加载。

## 分层与代码归属

| 层次与入口 | 归属与边界 |
| --- | --- |
| [纯 Rust 共享核](../crates/rstimes-core/src/lib.rs) | `crates/rstimes-core` 统一日期、单位、解析和格式化算法，只接收业务值、容量与规则，不依赖 Polars，不设宿主特化开关。 |
| [Polars 列核](../crates/rstimes-polars/src/lib.rs) | `crates/rstimes-polars` 复用共享核，处理列计算、类型推断和插件协议，不依赖 Python 或 NumPy。宿主在表达式建图时冻结配置，[插件注册](../rust/pldt/plugins.rs)留在宿主。工作线程独立解码，只读 Rust 字段和有类型的缓冲区，禁止接触 Python 对象或重新附着解释器。 |
| [Rust 宿主](../rust/lib.rs)与 [Python 适配](../src/rstimes/_core/__init__.py) | 跨端协议、参数准备、缓存与异常归 `rust/` 顶层和 `src/rstimes/_core/`。容器专有读取、回调、有效位、失败阶段、委托与出口优化归 `rust/{pydt,pddt,pldt}/` 和 `src/rstimes/_{pddt,pldt}/`，不复制共享算法。 |

自有计算优先由 Rust 原生直出，同阶段集中准备，去掉空转发的 Python 壳与多次跨 FFI 往返。保留真实继承、绑定、子类语义和宿主委托。批量计算直接处理原生缓冲，不逐行调用公开标量类。

- `Pydt` 经不可变的 `_PydtBase` 真继承 `datetime`。基类提供方法、工厂和只读属性，`pydt.py` 保留构造、协议委托与状态恢复。
- `Pddt` 从不可变快照 `InputBytes` 读取。[固定区格式化](../rust/pddt/strftime.rs)写入共享 UTF-8 缓冲，[固定时长与日期相减](../rust/pddt/operands.rs)直写刻度。两条原生路径均由 [`buffer::run_native`](../rust/pddt/buffer.rs) 按输入字节数调度，小批量保持附着，达到阈值才脱离解释器执行。Polars `Duration` 操作数经 Arrow 直读。
- `Pldt` 即时计算直接消费已校验的目标列、日历分量、时区、标量广播、空列与带 `default` 的单次提取结果。惰性表达式分开处理参数冻结与 SDK 注册。

## 底座加固与并发安全原语

- 两个独立 Rust 包均禁用 PyO3 并声明 `#![forbid(unsafe_code)]`。宿主新增或实改 `unsafe` 时以 `// SAFETY:` 说明借用、所有者保活等不变量并配单测。手写 `extern "C" fn` 与 C 槽的业务逻辑由 `catch_unwind` 直接或经辅助函数保护，也可走 PyO3 蹦床，禁止 panic 跨 FFI。[Capsule 析构](../rust/pldt/export.rs)须在保护内执行 `drop(owner)`。
- 批量缓冲用 `try_reserve` 或 `try_reserve_exact`，区分容量越界和分配失败，后者在 Python 即时出口报 `MemoryError`。[Polars 输入](../crates/rstimes-polars/src/input.rs)遇 `DataType::Null` 直接生成目标类型的全空列，逐行中间缓冲零分配。[Rows::numeric](../crates/rstimes-polars/src/finish.rs)接管已有数值向量，另备来源元数据。
- 外部输入与 Arrow 按定义模块的真实类核身份，校验和使用取同一快照。导出 Arrow C 模式前检查嵌套类型和字段名，阻止内嵌 NUL 进入 C 字符串。顶层列名含 NUL 时，[导出时](../rust/pldt/export.rs)可临时隐藏列名，导入后在新列壳上恢复原名。SDK 错误文本由 `wire::sdk_error` 转义 NUL。
- [时区来源](../rust/host_zone.rs)按外部对象身份用有界弱引用缓存，替换和淘汰的条目在锁外释放。标准基类和不可变描述符用强引用保活，可变子类的实际绑定仍逐次读取。
- [get_or_prepare](../rust/python_cache.rs)在初始化锁外完成可重入的 Python 准备，禁止锁内 `import` 和 `PyOnceLock::get_or_try_init`。失败不发布，嵌套调用先成功则复用其结果。[Configs](../rust/parser/config.rs) 并发写入与读写冲突报 `RuntimeError`。
- 运行期用 `from collections import abc as _abc` 经父包加载，纯静态导入放在 `if TYPE_CHECKING:` 下，避免 CPython 3.13 冷启动时父包尚未注册子模块的[并发竞态](../tests/guards/test_python_guards.py)。[错误上下文](../rust/error_context.rs)的 Rust 测试为每个候选创建独立的匿名模块字典，不共享 `sys.modules` 条目。
- Polars 插件派生 `Deserialize` 的具名字段结构体须自行标注 `#[serde(deny_unknown_fields)]`。透明包装和无标签枚举追到实际承载字段的内层结构体检查，手写字节协议独立校验。

## 共享能力表

表中共享核模块相对 `crates/rstimes-core/src/`，Python 的 `_core` 相对 `src/rstimes/`。

| 问题或能力域 | 首查共享处 | 必须保留的差异与配对 |
| --- | --- | --- |
| 单位、有效位、批量配对 | `epoch`、`precision`、`batch_shape`、[range_generate](../crates/rstimes-core/src/range_generate.rs)（含 `endpoint` 端点坐标与请求单位校验） | `physical_range` 的下限由调用端传入。[Pddt](../rust/pddt/range.rs) 为 NaT 留出 MIN，从 MIN+1 开始；[Pldt](../rust/pldt/range.rs) 以独立有效位保留 MIN。`precision` 同时提供二进制浮点到微秒的单次精确舍入。 |
| 日历、周期、时区、序列 | `calendar`、[calendar_query](../crates/rstimes-core/src/calendar_query.rs)（含 `is_whole_second_invariant`）、[civil](../crates/rstimes-core/src/civil.rs)（微秒/字段拆装与整小时固定步长快路）、[period](../crates/rstimes-core/src/period.rs)（`round_up` 半偶数进位、整秒不变/无操作判定与宽边界）、[boundary_count](../crates/rstimes-core/src/boundary_count.rs)（`diff` 词表单一事实源）、`range_calendar`、`range_generate`、[zone](../crates/rstimes-core/src/zone/regional.rs) | 共用 DST 候选、周期边界、整秒不变与 `snap`。宿主经 `date_input::whole_second_zone` 仅放行精确标准时区并保留真实时区回调；工作线程使用原生区域规则，分别核容器容量。 |
| 文本、数值解析与格式化 | [parser](../crates/rstimes-core/src/parser/)（含 [iso_factory](../crates/rstimes-core/src/parser/iso_factory.rs) 标量/列共享严格 ISO 与 [formatted](../crates/rstimes-core/src/parser/formatted.rs) 去重数值指令表）、[宿主解析](../rust/parser/)、`rust/numeric_epoch.rs`、[数值规则](NumericParsing.md) | [formatting.py](../src/rstimes/_core/formatting.py) 仅准备 strptime 输入。strftime 与文本/浮点秒输出查 [strftime_plan](../crates/rstimes-core/src/format/strftime_plan.rs)（单遍流式原生渲染与系统回退预展开）、[temporal_output](../crates/rstimes-core/src/format/temporal_output.rs)（单次精确 `seconds_float`、`write_signed_year` 与缓冲复用 `ctime_text`）及 [strftime_output](../rust/strftime_output.rs)。降级保留首次 `default` 准备结果与失败阶段。 |
| 真实协议、缓存、懒加载 | `_core/optional.py`、`_core/localization.py`、`rust/{interop,python_cache,host_zone,localization}.rs` | 区分主动请求与被动识别。按 C05.2 保留告警升错后的重试。选择器或单位确需 UTF-8 编码时，孤立代理编码失败按[异常标准 D1](decisions/exception-standard-20261226.md)保留原因链。 |
| 批量缓冲、Expr、错误 | [error](../crates/rstimes-core/src/error.rs)、[Polars 内核](../crates/rstimes-polars/src/)、[error_context](../rust/error_context.rs) | 核对下方列缓冲布局、独立掩码与插件版本。 |
| Delta 纳秒值与三种载体 | [CanonicalRecord](../crates/rstimes-core/src/delta/value.rs)、[宿主 Delta](../rust/delta/)、[Polars 打包](../rust/pldt/arithmetic.rs) | 共用 17 字段顺序与范围，各入口独立校验载体，见下方 C22.2 对照。 |
| 状态、复制、子类协议 | [Python 协议](../src/rstimes/_core/protocol.py)、`rust/{protocol,state}.rs`、`_pddt/state.py` 与 `_pldt/state.py` | 区分新日期构造和恢复。深复制保留 `memo` 图关系，核心载荷与业务状态分开。 |
| 时间字段变换与比较 | [date_transform::roles](../crates/rstimes-core/src/date_transform.rs)、`rust/{date_input,date_parts,temporal_operand,temporal_target,pydt_compare}.rs` | 共享分量角色与顺序，保留各端目标资格、精度和反向比较协议。 |

## 跨语言修改要成对核对

- **ISO 表**　[queries.rs](../rust/pddt/queries.rs) 按列写入本机字节序的年、周、星期。
  [ops.py](../src/rstimes/_pddt/ops.py) 按每元素 8/4/4 字节解包，长度为 n 时三列偏移为 0、8n、12n。
  同时核对[字段类型与缺失](decisions/isocalendar-year-int64-20261123.md)。
- **`timedf` / `utctimedf` 列式缓冲**　[exports.rs](../rust/pddt/exports.rs) 的 `_pddt_time_table` 缓存同日计算结果，返回九组独立的 `(PyByteArray, PyByteArray)`，每组包含列数据和长度等于行数的缺失掩码。九列数据合计 17 字节/行（`Int64` 年 8B、6 个 `Int8` 字段各 1B、`Int16` 年内日 2B、`Int8` `tm_isdst` 1B）。[ops.py](../src/rstimes/_pddt/ops.py) 按 `_TM_KEYS` / `_TM_DTYPES` 逐列配对，交由 [compat.py](../src/rstimes/_pddt/compat.py) 的 `_integer_frame` 装配为可空 `IntegerArray` 列。pandas 缓冲能力探测通过时直接零拷贝装配。
- **变换插件**　[Python 版本常量](../src/rstimes/_pldt/__init__.py) `_WIRE_VERSION` 必须与 [Rust 常量](../crates/rstimes-polars/src/wire.rs) `wire::VERSION` 同步。
  [transform.py](../src/rstimes/_pldt/transform.py) 在 Expr 分支把前者写入 `kwargs` 的 `version`，注册 `pldt_transform`。
  [原生 operations.rs](../crates/rstimes-polars/src/operations.rs) 在推断列类型的 `output_field` 和执行的 `pldt_transform` 分别核对后者。
  [即时执行宿主](../rust/pldt/operations.rs) 直接用 Rust 版本构造 `Options` 并脱离解释器执行。修改后跑[版本配对测试](../tests/pldt/test_wire_version.py)。
- **输出插件**　[宿主 output.rs](../rust/pldt/output.rs) 构造带版本的选项，`plugin_data()` 调用 [py_serde::to_dict](../rust/py_serde.rs) 转为 Python 字典。
  [output.py](../src/rstimes/_pldt/output.py) 将字典作为 `prepared` 注册给 `pldt_output`，[原生 output.rs](../crates/rstimes-polars/src/output.rs) 校验版本。
- **解析**　[准备入口](../rust/parser/prepared.rs) 在即时路径先执行真实 `default` 回调，再读取活配置。
  Expr 先冻结配置，再用该快照解析 `default`，见 [D02](PLDT与Delta纳秒升级最终讨论决定-20261030.md#pldt-d02)。
- **Delta**　按[核心断言 C22.2](decisions/core-assertions.md)，Python v2 状态四元组第三项要求 17 个精确 Python 整数组成的元组，拒绝 144 字节串。
  Polars 即时算术直接借用原生 `TemporalOperand` 切片。Expr 的 `plugin_column`（二进制伴随列）和 `plugin_data`（标量 Delta）均用 `CanonicalRecord::from(*fields).pack()` 序列化，每条记录为 136 字节小端数据。
  pickle 私有重建实参另加 8 字节标记，共 144 字节，业务状态另传。

### 七组闭集与十个原生元组

[宿主注册](../rust/lib.rs)把共享核的规范拼写导出到 `_native`，[原生存根](../src/rstimes/_native.pyi)逐项声明。每行左右依次对应，公开参数按[参数标准](decisions/param-type-standard-20261226.md)选用。

| 语义 | 共享核拼写来源 | `_native` 元组 |
| --- | --- | --- |
| 存储单位（通用、Polars） | `epoch::Unit::SPELLINGS`、`epoch::Unit::POLARS_SPELLINGS` | `_STORAGE_UNITS`、`_POLARS_STORAGE_UNITS` |
| 差值单位（列、Pydt） | `boundary_count::Bucket::SPELLINGS`、`boundary_count::Bucket::PYDT_SPELLINGS` | `_DIFF_UNITS`、`_PYDT_DIFF_UNITS` |
| 差值包含端 | `boundary_count::Inclusive::SPELLINGS` | `_DIFF_INCLUSIVE` |
| 范围包含端 | `range_generate::Inclusive::SPELLINGS` | `_DATE_RANGE_INCLUSIVE` |
| ISO 输出精度 | `temporal_output::TIMESPEC_SPELLINGS` | `_ISO_TIMESPECS` |
| Pydt 舍入频率 | `period::Period::PYDT_ROUND_SPELLINGS` | `_PYDT_ROUND_FREQS` |
| 夏令时策略（歧义、不存在） | `zone::policies::Ambiguous::SPELLINGS`、`zone::policies::Nonexistent::SPELLINGS` | `_AMBIGUOUS_STRATEGIES`、`_NONEXISTENT_STRATEGIES` |

[类型工具](../tools/check_typing.py)动态发现原生元组，并只读检查 7 个 Python 文件中 10 处运行期词表的 AST。列频率允许开放语法，`_pddt/range.py` 的 `_ROUNDING_STEPS` 仅覆盖快路，排除在闭集之外。

## 按公开入口找实现

| 入口 | 从这里看 | 下一层 |
| --- | --- | --- |
| 根包与异常 | [根包存根](../src/rstimes/__init__.pyi) · [异常内联定义](../src/rstimes/errors.py) | [根包懒加载](../src/rstimes/__init__.py) · [异常上下文](../rust/error_context.rs) |
| Delta | [公开存根](../src/rstimes/delta.pyi) | [宿主状态](../rust/delta/) · [共享时长运算](../crates/rstimes-core/src/delta/) |
| Parser 与 Configs | [公开存根](../src/rstimes/parser.pyi) | [宿主入口](../rust/parser.rs) · [词表、扫描、ISO 与解析结果](../crates/rstimes-core/src/parser/) |
| Pydt | [公开存根](../src/rstimes/pydt.pyi) · [Python 薄壳](../src/rstimes/pydt.py) | [标量日期适配](../rust/pydt/mod.rs) |
| Pddt | [公开存根](../src/rstimes/pddt.pyi) · [pandas 日期索引与访问器](../src/rstimes/pddt.py) | [Python 容器适配](../src/rstimes/_pddt/) · [整列准备、运算和查询](../rust/pddt/) |
| Pldt、Series.pldt、Expr.pldt | [生成模板](../tools/stubs/) · [完整静态存根](../src/rstimes/pldt.pyi) · [运行期薄壳](../src/rstimes/pldt.py) | [Python 容器与命名空间适配](../src/rstimes/_pldt/) · [Polars 宿主层](../rust/pldt/) · [原生计算](../crates/rstimes-polars/src/) |

六份公开 `.pyi` 存根（`__init__`、`delta`、`parser`、`pydt`、`pddt`、`pldt`，其中 `pldt.pyi` 由 [存根生成器](../tools/generate_pldt_stubs.py) 从 `tools/stubs/` 生成）与纯 Python 内联的 `errors.py` 是公开签名和完整 API 文档的唯一真源；运行期 `.py` 与 Rust 槽仅保留同步的单行摘要。公开返回类型、有效位、时区和错误阶段见[批准契约](decisions/README.md)。修改签名、维护存根和核验安装包按[类型检查指南](type-checking.md)执行。回归用例见[测试目录](../tests/)，正式性能配对见[公开基准](../benchmarks/release/)。
