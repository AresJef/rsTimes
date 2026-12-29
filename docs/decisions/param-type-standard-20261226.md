# 公开参数类型标准（2026-12-26）

## 适用范围与覆盖决定

**Q1　按角色管辖。** 根包、Delta、Parser 与 Configs、Pydt、Pddt 及其命名空间、Pldt 和 Series／Expr 命名空间的自有业务参数，按同一语义准入。构造器、工厂、函数、方法和运算符共用规则。表中类型描述对应分支，具体入口仍决定能否省略、接受缺失、广播或接 Expr。

**Q2　覆盖范围。** 本决定覆盖旧决定中与下列准入、宽度、顺序和存根冲突的部分。迁移时同步调整运行期、存根、文档与旧断言。Q4 覆盖 [Wave A §8](shared-native-wave-a-20261217.md) 的时间戳数值准入，保留其舍入、本地区发现与 E-02。Q5 取代[核心断言](core-assertions.md) C09.4 旧版、Pddt P04.1／P05.2 与 PLDT B02 中允许整值浮点裸刻度的例外。移除裸刻度 `1.0`、任意浮点协议、整数槽接受带索引协议的文本或浮点子类、Pydt 提前限于 32 位等旧行为。Q4 取代 PLDT E02 等秒数入口与固定量之间的浮点准入差异。保留各端单位、精度、舍入、缺失、时区、外部协议和失败原子性。共享原语可单独验证，入口切换、静态声明和回归迁移一起采用或回滚，不留旧行为开关。

## 十类参数与准入规则

| 角色 | 准入与典型入口 |
| --- | --- |
| 1　离散整数（Q3） | 日历字段、步长、计数、精度、微秒和 Unix 毫秒用 `SupportsIndex`。`from_unix_ms` 只扩展到索引协议，拒布尔和浮点。 |
| 2　混合数值（Q4） | 秒、时间戳、Delta 周至纳秒固定量接受整数或封闭浮点，分别用 `_BinaryNumber`、`_FixedAmount` 表达。 |
| 3　裸刻度日期（Q5） | `_DateTickScalar` 的数值分支只收整数，Pddt／Pldt 通用构造按存储单位解释。日期对象和文本走各自分支。 |
| 4　范围端点 | `_RangeEndpoint` 只表示单端点，排除日期缺失值、集合和浮点秒。`date_range` 的 `start`、`end` 保留 `None` 表示省略。 |
| 5　纪元秒日期 | `_EpochDateScalar` 的数字按秒解释，含小数。`parse`、`parse_to_epoch`、`default`、`combine` 的对应对象路径共用数值协议，显式输入单位仍按入口解释。`default` 可为 `None`。 |
| 6　差值目标 | 两端 `diff` 的 `_DiffScalar` 为 `_EpochDateScalar` 或 `_Missing`，支持 `Iterable[_DiffScalar]`，如 `[0.5, None]`。保留原生列与 Expr 的 `_DiffInput` 投影。字段查询 `is_*` 和 `leap_bt_year` 拒 `None`。 |
| 7　一维集合（Q6） | `_DateTickScalar` 与角色 6 共用 `_Missing = None \| _NAType \| _NaTType`。`_DateCollection` 接受 `Iterable[_DateTickScalar]` 或受支持原生列。`Delta.apply_many` 外层拒裸串和二进制缓冲。保留 Pddt 可迭代字典键、集合与 Pldt 拒收它们的差异。 |
| 8　布尔、fold 与掩码 | 开关仅收 `bool`、`np.bool_`，拒整数和一般真值。Pydt 构造与替换的 `fold` 另收索引整数 0 或 1。`ambiguous` 掩码见下。 |
| 9　文本与选项（Q7） | 只读真实 `str` 及子类（含 `np.str_`）的存储文本，不强转。闭集严格匹配大小写与空白，开放语法用 `str`。 |
| 10　时区 | Pldt 与两命名空间的非空目标限可编码的 IANA 字符串、内建 `datetime.timezone` 或精确具名 `ZoneInfo`，拒 `ZoneInfo` 子类和 `ZoneInfo.from_file` 目标，即使同名。`None` 依入口解释，已有带区来源按真实协议读取。Pydt／Pddt 保留一般 `tzinfo`。保留 `local`、`UTC` 和 Configs 词表规则。 |

**Q3–Q5　数值判定顺序。** 数值拒 `bool` 和 `np.bool_`。真实 `int`（含 `IntEnum`）直接取存储值，避免子类覆写和浮点中转。真实 `float` 及子类、`np.float16/32/64` 优先按浮点身份读取，NumPy 使用基类描述符。整数槽拒全部浮点。独立扩展浮点如非别名的 `np.longdouble` 即使有 `__index__` 也拒绝。其余合法索引对象（含 `np.integer`）只调用一次 `__index__`，即使同时有 `__float__`（如 `Both`）。拒绝仅有浮点协议的对象、`Decimal`、`Fraction` 和复数。文本不能借索引协议进入数值槽。

P1、P2、P3 分别是分流、转换、外部回调的前置条件，不构成全局排序。保留各入口首错，例如 `_numeric_eager` 先验单位、策略和名称，再读 `size`、准备时区与掩码，随后分流数据。

**P1　先判缓冲身份。** 自有数值、日期、组合、差值目标（含 Expr 字面量）在选择标量、广播、迭代前拒 `memoryview`、`bytes`、`bytearray` 及子类。空输入、带 `size` 与集合元素同样检查，外层缓冲不读首项。不可泛拒所有导出缓冲的对象，保留原生数组与合法文本。

**P2　先查物理类型。** 从 ndarray 基视图、pandas Series／Index 的源数组或直接 ExtensionArray 读取原始物理 dtype（含 `SparseArray` 的稀疏元素类型和异字节序浮点），在 `isna`、`fill_null`、`to_numpy`、`astype` 前检查，即使全缺失也不降精度。读取外部元数据的异常原样传播，自有类型错在该边界外构造。Polars 数值只认整数和 Float16／32／64，拒 Decimal。裸刻度按入口保留 `None`、NaT、`pd.NA`、NaN 缺失。支持的浮点列可通过 schema，全 null／NaN 返回缺失，执行遇 `1.0`、`1.5`、正负无穷等任一非 NaN 浮点即为类型错。

**Q6　掩码。** NumPy 基视图须一维且 `dtype.kind == "b"`，Polars Series 须 Boolean，pandas Series、Index 和 ExtensionArray 须一维物理布尔（含 BooleanDtype）。拒 object、整数、二进制、二维与表，Pldt 另拒 Mapping、set、frozenset。Python 序列单遍逐项验真布尔，含 `pd.NA` 的可空布尔列在缺失项失败。Expr 掩码在规划时核 Boolean。

## 闭集与校验顺序

**Q7　闭集。** `rstimes-core` 保存规范拼写，七组十个 `_native` 元组的跨语言配对统一见[架构](../architecture.md)。`Literal` 逐槽绑定。多语言月名／星期名的 `to_first_of`、`to_start_of`、`snap` 及列舍入的开放正频率保留文本分支。

[类型守卫](../../tools/check_typing.py)动态收集安装态 `_native` 全部非双下划线全大写元组，和存根声明、分类键取并集核三方一致，拒空、混型、重复与零绑定。另以只读 AST 核七文件十处运行期词表的唯一位置、内容及顺序，排除开放频率快路子集 `_ROUNDING_STEPS`。

**Q8／P3　先静态后回调。** 绑定后先验 `cfg` 为 Configs 或 None、静态单位、闭集和真布尔，再走快路或首次可能执行外部代码的操作。包括时区解析、掩码元数据与迭代、`periods`／`size` 索引、频率与端点解析、`diff` 目标展开。`parse_to_epoch(0, cfg=object())` 也须拒绝。以无效选项配一次性掩码和带计数索引对象，拒绝时掩码仍在首项、计数为零。`default`、`base_tz` 按需解析，索引对象不能假设无回调，不跨回调借用配置。Expr 建图校验并冻结，布尔参数归一为 Python `bool` 后传入插件，不增加同阶段 FFI 往返。

**P4　双向反查。** 按所属类、方法族、参数和立即执行／Expr 投影从公开槽反查角色，递归展开别名与联合，再与原生词表双向比较。拒未绑定槽、`SupportsFloat`、过宽时区和混用 `_DateInput`。以 `input_unit` 回宽为 `str`、两套差值单位互换、端点退回集合验证门禁，`input_unit="minute"` 为负例。可选 pandas 类型留在 `TYPE_CHECKING` 下。按[类型检查](../type-checking.md)定位就地负例，跨端实测静态类型无法排除的布尔、裸串、NaN 和文件源时区等情形。

## 实现与交付边界

- 两个纯 Rust crate 保持零 PyO3 和禁止 unsafe。宿主共享 `scalar_int_i64`、`scalar_int_i128`、`scalar_number`、`fixed_number`、`is_binary_buffer`、`scalar_bool`、`fold_value`。保留精确类型快路，NumPy 浮点基类缓存锁外准备，自由线程持强引用。零分配只指精确标量快路与 `ParamReject` 枚举本身。
- 三端至少接收 64 位整数。Pydt 的 `replace`／`__replace__` 七字段共用整数判定，分配前先查 i64 日历值域，禁止 `2**32 + 2024` 截成 2024。提取、先扩至 i128 再检查乘加和最终范围检查必须同批交付与回滚。`is_year(2**31)` 返回 False，`years=2**62` 不得回绕，验证 `2**40` 抵消和 `-(1<<63)` 微秒。Delta 固定量累加前检查转换。外部 `dateutil.relativedelta` 用独立适配保留其布尔含义，不给公开提取器加开关。
- 宿主用 `ParamReject` 区分布尔、浮点、文本或缓冲、其他类型、溢出、闭集错误与 `Callback(PyErr)`。已证整数的 C 转换溢出才归自有溢出，当场取走错误指示器。回调经 `external`／`fetch` 保留身份，失败冷路由 `from_param_reject` 或 Python `_param_error` 接入[异常标准](exception-standard-20261226.md)，不重复包装。

## 非目标

1. 不改完全继承或委托的宿主参数，如 `take`、`repeat`、`to_numpy` 的复制选项。
2. 不改 Python 标准协议槽、不可变对象重调初始化及外部 relativedelta 字段语义。
3. 不另定异常类树、上下文字段和预览格式。
4. 不要求用户指南逐项枚举 NumPy 类型，保留概念类型写法。
5. 不合并 Expr 建图、规划、执行阶段，执行线程不接触 Python。
