# 公开异常标准（2026-12-26）

本决定统一根包、Delta、Parser／Configs、Pydt、Pddt、Pldt 和各命名空间的自有失败。先分清自有校验、外部回调与完整委托，再按原因和阶段选异常。准入规则见[参数类型标准](param-type-standard-20261226.md)。

## 分类与传播

**Q1　类树。** 优先使用 Python 内置异常。仅在 `rstimes.errors` 导出 `RstimesError(Exception)`、`ParseError(RstimesError, ValueError)`、`ConfigError(RstimesError, ValueError)` 和 `DependencyWarning(UserWarning)`。`ParseError` 和 `ConfigError` 仍可由 `except ValueError` 捕获。

**Q2　同因同类。** 下表与 BC-01 至 BC-06 覆盖旧决定中冲突的自有异常与阶段，按新分类迁移精确断言，在目标版本发行说明中列明变更。保持首错顺序、失败原子性与协议协商，禁止吞错、修改源或交付部分结果。

| 条款 | 异常 | 适用条件 |
| --- | --- | --- |
| Q3 | `ParseError` | 合法规则下日期时间文本无法解释。包括自由解析、格式不匹配、字段非法、尾串、某年没有第 53 周、ISO 语法错误、未知或不可用的 `%Z`、解析命中不可用注册时区及文本非法 UTC 偏移。 |
| Q3 | `ValueError` | 格式串或选项、单位、频率本身非法。[纯数字解析](../NumericParsing.md)的 `parse_to_integer`、`parse_to_float` 文本失败沿原约定。 |
| Q3／Q5 | `OverflowError` | 数字、刻度或缓冲容量不足，算术、移动、舍入、解析或导出超目标范围。实际分配失败直返 `MemoryError`。直接按组件构造或替换的非法日历值仍用 `ValueError`。 |
| Q4 | `TypeError` | 实参类型不符、数值槽混布尔、非法关键字名、naive 与 aware 混做二元算术或有序比较。Pydt 的 `fold` 保留布尔兼容，混区 `==`／`!=` 仍为 False／True。 |
| Q4 | `ValueError` | 日期入口未知时区、DST 或时区前置状态不符、源时区不支持。 |
| Q4 | `ConfigError` | Configs 的词表、映射、时区键或编辑规则非法，含 `add_tzone` 未知时区。 |
| Q5 | `TypeError` 或 `ValueError` | 字符串编码、NumPy 单位及恢复状态按 D1、BC-04、BC-05 区分类型与取值。 |
| Q6 | `ImportError` | 当前操作所需可选依赖顶层缺包。嵌套缺包与真实加载失败保留原异常。 |
| Q6 | `RuntimeError` | 面向用户的情形限 `Pldt.__array__(copy=False)` 无法免复制、Configs 无 GIL 并发编辑冲突、准备时 `LC_TIME` 并发变化、`pldt` 命名空间占用。其他用途限内部不变量防守。 |

**Q6　归属与上下文。** 自有异常在创建点以私有标识确权，不按异常类型猜来源，只在失败冷路补实际公开入口、参数、阶段、可靠位置或范围及有界预览。禁止调用用户展示方法、整串复制大输入或输出整列。翻译底层宿主失败用 `from e`。完整宿主委托不包装。真实回调保原对象、`args`、原因链和用户注释，每次传播至多附一条安全注释。按 `_critical` 直通所有不属 `Exception` 的信号（含退出、中断和异步取消）、`MemoryError` 与 `concurrent.futures.CancelledError` 及其子类，不做说明。真实二次失败不得吞掉。

- 字符串预览只看原始输入绝对位置的前 96 个码点，跳过空白或截出后缀不重置窗口。地区键须完整落窗才可显示（`region_visible = key_end <= 96`）。`_preview` 转义后连同长度提示最多显示 120 个字符。
- 仅对外部属性读取或回调抛出的异常调用 `_external_error`，清除重抛的旧自有标记，自有校验留在外面。延迟读取元数据，`_as_unit` 先验单位与舍入选项，来源类型非精确 Pldt 时再读 dtype。状态路径按需以基类取值器 `_series_flags`、`_series_name` 读排序与改名所需信息。

**Q7　Polars 分阶段诊断。** 创建时按 Python 规则，以 `Expr.pldt.<m>` 为入口。规划与执行的自有失败统一经 SDK 输出 `polars.exceptions.ComputeError`，执行线程只处理 Rust 字段与原生缓冲，禁止重新接入 Python。

- 规划检查及独立插件解码经 `plan_error`／`plan_ensure!` 输出 `Expr.pldt.<m>: <detail>`，不用括号，不编造行号。
- 执行只报可靠批内位置，如 `Expr.pldt.parse: batch item 0 (input "bad"): ...`。禁止重复 `row 0`、冒充源文件行或硬拼 `OverflowError:`。立即执行可报全列位置，如 `Pldt.parse(): data[0]="bad": ...`。

**Q8　公开文档。** 主动抛错的公开入口在 `.pyi` 精确写明 `Raises`，含可失败属性 `Pddt.date`。只读且不抛错的属性可免。Pddt 手工维护，Polars 用声明和接收者模板生成，不按关键词或返回类型猜错误。`errors.py` 保持内联。按[类型检查](../type-checking.md)与[测试规范](../testing.md)核合法异常名、废弃口径和缺项，不设文件白名单。

[公开文档检查](../../tools/check_public_docs.py)默认分别发现源码和安装包顶层公开模块，核集合、实现与存根配对及根导出和懒加载目标，拒未支持载体。`errors.py` 禁配存根。[破坏样例](../../tests/guards/test_typing_and_docs_tooling.py)覆盖空节、重复标题或异常名、未知命名空间、Pddt 的 `date`／`datetime` 漏报溢出、Delta 的 `__neg__`／`__abs__` 漏声明。对 `Expr.pldt.is_year` 逐一移除创建期 `TypeError`、`ValueError`、`OverflowError` 与规划或执行期 `polars.exceptions.ComputeError`，确认均能检出。跨端同因、入口、参数、预览、归属和并发仍须实跑。

## 架构裁决与六项修正

纯 Rust 核保留 `CoreError` 与领域枚举，Polars 保留列核 `Kind`。两者禁止 unsafe 与 PyO3。宿主 PyO3 在冷路穷尽映射，`Overflow`／`Capacity` 归溢出，`Memory` 直返内存错误。Python 负责归属和注释。参数拒绝经 `from_param_reject`／`_param_error` 汇入，不把异常文案放进成功路径。

- **D1　编码边界。** 覆盖 [Wave A §9](shared-native-wave-a-20261217.md) 的编码诊断，保留 W-11。确需 UTF-8 编码时才由 `argument_text` 等将字符串值的 `UnicodeEncodeError` 转 `ValueError` 并保留 `__cause__`。非法关键字名（含 Delta）用 `TypeError`。`parse_str("\ud800")` 归 `ParseError`，`Configs.add_tzone("\ud800")` 归 `ConfigError` 并保留编码原因。合法 ISO 单字符代理分隔符和格式代理字面量继续成功。
- **D2　格式与 ISO。** 纯格式冲突在完整展开后检查。`iso_factory` 先查日期、时钟、偏移的完整合法性，再按目标判断窄年容量，分开 `Invalid` 与 `Overflow`。
- **D3　目标与入口。** `Pydt`、内置 `datetime` 或 `date` 加 Delta 按最终年份判断溢出。Expr 规划与执行统一用 Q7 的无括号前缀。
- **H1　缺包。** 在 `_own_error` 严重异常短路后，仅为自有 ImportError 通过 `_IMPORT_MSG = ImportError.__dict__["msg"]` 的描述符清空 `msg`。覆盖顶层懒加载、Pldt 可选 pandas、互操作与配置入口，Rust 不重复设置。仅顶层缺包用 `from None`，核 `msg is None` 和 `__suppress_context__`。
- **H2　并发重抛。** 线程局部令牌区分单次传播，再跨回调时封存旧令牌。只按当前令牌和对象身份更新本次 `_EntryNote`，禁止依赖 `notes[-1]`。在常规 GIL 和 3.14t／3.15t 交错重抛同一对象，两条位置各保留一次。
- **H3　C 槽。** 先绑定、只提取一次。仅已知 cast 类型不匹配用 `expected_type`。一般 `PyResult` 在持有实参处用 `error_context::argument`，保留溢出与索引回调身份，外层只补入口，不依赖 PyO3 私有提取助手。
- **H4　子类。** Pldt 直接构造、输入工厂、时区结果和 `Series.pldt.parse` 四处按真实 MRO 判构造器，调用一次。只把真实覆写抛错标为外部，继承的校验保留公开入口。Pydt 构造仅包实际回调。`Pydt.__replace__` 只取一次 `self.replace`，失败时仅当前实例绑定默认实现才沿用自有归属，查找失败或覆写重抛按外部处理。`Pddt.is_local` 区分本地时区准备和外部属性读取。
- **H5　格式。** `FormatError` 分 `Format(String)`、`Parse(String)`、`Overflow(String)`、`Runtime(String)`。顶层 `Format::compile` 在 `!plan.locale` 完整展开后与独立 R13 的 `Format::validate` 共用真实步骤校验。检查 `%G`、`%V`、`%j` 和星期组合，递归片段与未展开 Composite 不提前拒绝。保留 RSTF v1 和 C locale 下 `%G %V %c` 展开出的星期。某年实际无第 53 周仍为读行错误。
- **H6　自由解析。** 在确定真实目标后、构造前，对默认或精确 `datetime` 与精确 Pydt 统一查 `1..9999`。自定义 `dtclass` 接收原年份，宽年列和 `parse_to_epoch` 按自身容量处理。

## 十一条实施护栏

1. 枚举变更同步宿主、列核穷尽匹配和旧断言。
2. Pydt 宽提取、先扩宽再乘加、终值检查同批交付与回滚，避免 `years=2**62` 回绕为零。
3. 保留紧凑 ISO 消歧。`0000-02-30` 是解析错，`0000-01-01`、`10000-01-01` 和 `9999-12-31T24:00` 进位在窄年目标上溢出。
4. 日历移动完成后才查年份，允许中间年 0 或 10000 被后续天数抵消。真实子类和 Timestamp 分流。
5. Pldt 输入、文本、ISO 的 `name` 在实际编码点提取，直接 rename 同样保因，不提前执行延后改名。
6. 创建迭代器失败无行号，`next` 失败标 `reading data[i]` 等实际组名。用 `_is_indexed_slot` 与 `position` 识别索引，配置来源错误不二次封存。
7. 各恢复协议独立验结构，保留 Delta v2 四元组、Configs v2 六元组和合法空状态，不套用 Pydt 长度。
8. 构造 `Failure` 时初始化 `preview: Option<String>`。位置与预览分传，立即执行使用预制文本，`sdk_error` 统一转义 NUL。
9. 延迟分配错误文本。列核 `parse_error` 仅在 crate 内共享给 combine／diff，保留行号归属、溢出到 Capacity 和断言到 Runtime 的映射。
10. 参数名按公开签名用 `year`、`quarter`、`day`、`offset`、`dtstr`。舍入用 `freq`，`to_first_of`／`snap` 用 `unit`。多参数无法归一时用 `arguments`。根包属性和覆写 `to_numpy` 的返回 dtype 也须安全预览。
11. 有创建期错误的 Expr 投影须同时保留创建错误与 `ComputeError`。显示入口用 `Series.pldt`／`Expr.pldt`，保留 pickle 可达路径，禁止误写 `Pldt.pldt.*`。

## 破坏性变更

| 编号 | 迁移后的判定 |
| --- | --- |
| BC-01 | 三容器 `strptime`、`fromisoformat` 文本失败、不可用注册时区及 Polars Series 非法文本偏移归 `ParseError`。 |
| BC-02 | Pldt.combine／diff 文本溢出，窄年目标 ISO、格式及自由解析（`parse_str`、`parse` 默认或精确 datetime、`Pydt.parse`）合法超年，D3 最终超年，`Pddt.datetime()`／`Pddt.date` 导出超年及 `parse_to_epoch` 坐标超限归 `OverflowError`。保留 H6 的目标差异。 |
| BC-03 | Pddt／Pldt 对 aware 做本地化、对 naive 做时区转换及 Pldt 不支持源时区归 `ValueError`。 |
| BC-04 | D1 的选项或值编码失败、不支持的 NumPy 单位（ps、fs、as、generic）归 `ValueError`。保留合法 generic NaT 元数据。 |
| BC-05 | `Pydt.__setstate__` 外壳非 dict／tuple 或字段类型不符（如 `([], None)`、`(None, {1: "x"})`）为 `TypeError`。元组长度非 2、非法版本号或字段值为 `ValueError`。 |
| BC-06 | 已展开格式中 `%G` 缺 `%V` 或 `%G` 与 `%j` 冲突等在编译时拒绝，空列与 Expr 创建同样检查。独立插件规划失败经 Q7 输出。迁移命名空间前缀、重复行号和硬拼类名。 |

## 非目标

1. 不新增领域异常子类或根包重导出。
2. 不增公开 `.code` 或结构化字段。
3. 不要求规划和执行抛 Python 领域类，不放宽执行线程隔离。
4. 不重写宿主完整委托、原生索引切片和真实回调异常。
5. 不另定参数准入规则。
