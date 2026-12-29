# 1.2.0 Wave A 跨端共享收口与原生直出决定

**状态**　已自 `1.2.0` 正式生效　**批准日期**　2026-12-17（上海）

> **现行覆盖**　下列九项保留批准时正文。2026-12-26 [参数标准](param-type-standard-20261226.md)覆盖 §8 数值准入，[异常标准](exception-standard-20261226.md)覆盖 §9 编码诊断。§1–7、§8 的舍入与本地时区规则（含 E-02）、§9 的 W-11 继续有效。

**决定**　为消除 `Pydt`、`Pddt`、`Pldt` 在格式化、浮点秒输出、负年补零、精确标准时区亚秒操作、周期边界、空日历工厂、严格 ISO 解析、纪元时间戳工厂与孤立代理字符诊断上的非设计割裂，将共同确定性语义下沉至零宿主开关的共享 Rust 内核（`crates/rstimes-core`），并统一各公开入口契约。以下九项裁决已自 `1.2.0` 落地，保留各容器既有的单位、有效位、回调与失败阶段边界。

## 一、公开契约更新与已批准增强

### 1. 三类 `strftime` 共享架构收口与裸 `%Y`/`%G` 跨平台 4 位补零

- **共享计划与原生流式出口**：`Pydt`、`Pddt`、`Pldt` 统一经共享 `strftime_plan` 解析与渲染。删除 `Plan::system_numeric()` 与 `_pddt_strftime` 的 `1000..10000` 硬编码分叉，统一覆盖 17 个无修饰符标准数字/ISO/时区指令（`%Y/%y/%m/%d/%H/%I/%M/%S/%j/%w/%u/%U/%W/%G/%V/%z/%Z`）、`%%`、`%f`/`%.0f`–`%.9f` 与普通字面量（含非 ASCII 与内嵌 `\0`）。`%z` 原生支持亚秒固定偏移（整分 `±HHMM`、含秒 `±HHMMSS`、含微秒 `±HHMMSS.ffffff`）。
- **裸 `%Y`/`%G` 全平台一致 4 位补零**：无论原生轨还是系统回退轨，裸 `%Y` 与 `%G` 在全平台至少输出 4 位数字（如 `0` → `"0000"`、`1` → `"0001"`、`-1` → `"-0001"`、`10000` → `"10000"`；`0000-01-01` 的 `%G` 为 `"-0001"`）。系统回退轨经 `Plan::system_format` 按同一行的本地日历年与 ISO 年确定性预展开小数节点及裸 `%Y`/`%G`，消除 `Pldt` 内部 `"%Y"` 与 `"%A %Y"` 割裂；带平台修饰符的指令（如 `%-Y`、`%04Y`、`%_Y`、`%EY`、`%OG`、`%%Y`）保持原样交由宿主处理。
- **`Pddt.strftime` 返回 dtype 与孤立代理**：输出 `dtype` 动态跟随宿主当前 `pd.DatetimeIndex([]).strftime("%Y").dtype`（感知运行时 `pd.options.mode.string_storage`：pandas 3.x 默认 `StringDtype(na_value=np.nan)`，pandas 2.x 为 `object`），缺失值为 `np.nan`。仅当实际输出含孤立代理码点（如 `"\ud800"`）时回退 `dtype=object`；孤立代理区名在原生路径经 `render_with_name_points` 直插，不把宽年限制到 `1..=9999`。固定区/无区原生路径走无 GIL 批量 UTF-8 缓冲直出；精确 `ZoneInfo` 沿用 `host_zone::utc_local` 与同秒单槽缓存；自定义 `tzinfo` 与 `ZoneInfo` 子类保留逐行真实回调。
- **`Pydt.strftime` 协议守恒**：仅精确 `Pydt`（且类及实例均未覆写 `timetuple`）搭配无区、标准 `datetime.timezone` 或精确 `ZoneInfo`、且指令全部原生支持（不含孤立代理区名）时进入流式原生快路；精确 `Pydt`（未覆写 `timetuple`）进入系统回退轨时直接调用标准格式化（无需经 tuple 载体）。仅 `Pydt` 子类或覆写 `timetuple` 的路径经 tuple 载体：仅调用一次真实 `timetuple()`，并在存在 `tzinfo` 时通过 `_FormatZone` 代理将懒惰 `utcoffset`/`tzname` 回调路由回原始接收者，保留宿主校验、原异常与存储微秒。

### 2. `toseconds` / `timestamp` 浮点秒单次精确舍入与硬件 `fdiv` 快路统一

- `Pydt.toseconds`、`Pddt.toseconds`/`timestamp` 与 `Pldt.toseconds`/`timestamp` 统一调用共享 `temporal_output::seconds_float`，按精确有理数单次最近偶数舍入到 IEEE-754 `float64`（当分母 $\le 2^{53}$ 且 `|ticks| <= 2^53` 时直接执行等价的硬件 `fdiv`，宽值走精确整数比）。
- 修正 `Pydt.toseconds()` 旧实现 `us * 1e-6` 的 1-ULP 误差（例如 `Pydt(1970, 1, 1, microsecond=5).toseconds()` 现精确等于 `5e-06`，而非 `4.9999999999999996e-06`）。`Pydt.timestamp()` 继续继承 CPython `datetime.timestamp()`。

### 3. 负年份 `isoformat()` / `ctime()` 统一 4 位补零

- `temporal_output` 统一以 `write_signed_year` 输出带符号年份，修正负年仅补零至 3 位的缺陷（如年份 `-1` 由 `"-001"` 修正为 `"-0001"`），与 `strftime("%Y")` 负年口径完全一致；`ctime_text` 复用调用方缓冲，消除逐行堆分配。

### 4. `Pddt` 精确标准 `ZoneInfo` 整秒偏移不变与 `add(0)` 无操作

- 共享内核 `period::Operation` 与 `calendar_query::is_whole_second_invariant` 提供与宿主无关的整秒不变及无操作判定；宿主 `date_input::whole_second_zone` 仅放行无区、整秒固定 `datetime.timezone` 及精确 `zoneinfo.ZoneInfo`（含 `ZoneInfo.from_file`）。
- 精确标准 `ZoneInfo` 下，`Pddt` 的 `millisecond` / `microsecond` / `nanosecond`、`fsp`、整除 1 秒的亚秒 `floor` / `to_start_of` / `to_end_of` / `is_start_of` / `is_end_of` 以及 `add(0)` / `sub(0)`（同区且无 DST 策略）免逐行 Python `fromutc` 回调并可在长列释放 GIL；超过 `9999` 的宽年不再因构造中间 Python `datetime` 报多余 `OverflowError`。
- 严格保留安全边界：非无操作的 `ceil` / `round` / `snap` 保持走地区引擎（防秋令时回拨跨秒跳变）；恒等 `Boundary(Tick)` 在 `query=True` 时仍输出按有效位填充的布尔列；非整秒固定偏移、自定义 `tzinfo` 与 `ZoneInfo` 子类维持原逐行回调与语义。

### 5. `Pydt` 地区周起点/末周边界收口至共享 `period.rs`

- `Pydt` 的周期边界（`to_start_of`/`to_end_of`/`is_start_of`/`is_end_of`/`to_first_of`/`to_last_of`/`is_first_of`/`is_last_of`）与取整（`round`/`ceil`/`floor`/`snap`）统一复用共享 `period::Period::parse`、`period::round_up` 半偶数进位及宽 `i128` 区间算法。
- `first`/`last` 与 `start`/`end` 显式分离：`first`/`last` 谓词只检查纯日历日期、不触发 `utcoffset` 回调；地区 `start`/`end` 仅对**请求的那一侧端点**执行 `1..=9999` 容量校验。由此根治 `Pydt(9999, 12, 27, tzinfo="America/New_York").to_start_of("W")` 与 `.is_start_of("W")` 因计算无关周日 `10000-01-02` 越界而误失败/误假；真正请求越界周末的 `.to_end_of("W")` 仍报 `OverflowError`、`.is_end_of("W")` 为 `False`。

### 6. `Pldt` 日历工厂 `size=0` 对极宽年份统一不求序日

- `Pldt.fromdayofyear`、`Pldt.fromisocalendar` 等日历工厂与 `Pddt` 对齐：先完整校验实参类型、形状、低值（如 `day < 1`）与 DST 策略长度；当显式 `size=0` 时直接返回空列，不对标量极宽年份（如 `10**12`、`2**63 - 1`）提前求序日，不再虚报 `data[0]` 溢出。

### 7. `Pydt.fromisoformat` 收口至共享原生 `iso_factory`

- 三类共用 `rstimes-core/src/parser/iso_factory`（`Pydt` 以 `wide_year=false` 保持 `1..=9999` 四位年与微秒截断容量，读取 `PyString` 底层存储并支持 `\0` / 孤立代理单字符分隔符）。
- 统一接受标准 ISO 序数日（`YYYY-DDD` / `YYYYDDD`）、混合基本/扩展周格式（如 `"2024W01-1"`）与跨 CPython 3.13–3.15 一致的本地日末 `24[:00[:00[.0+]]]`。仅写小时的 `"2024-02-29T24"`、`"20240229T24Z"`、`"2024-02-29T24+05:00"` 均进位至次日本地零点。进位前后年份均须在 `1..9999`，拒绝 `"0000-12-31T24:00"`、`"9999-12-31T24"`、`24.0`、`24:01` 与 `±24:00` 偏移。列端 `Pddt.fromisoformat` / `Pldt.fromisoformat` 继续拒绝所有日末标记。
- `Pydt` 子类继续通过 `cls.fromdatetime(carrier)` 构造，不丢失子类钩子。

### 8. `Pydt.fromtimestamp` / `Pydt.utcfromtimestamp` 脱离 OS CRT 与本地区 UTC 兜底（含 `E-02`）

> **准入已覆盖**　时间戳依[参数标准 Q2–Q5](param-type-standard-20261226.md)先按真实类型分流。兼有两种协议时，`float` 及其子类仍读原生浮点值，只有分流后走索引协议的对象才调用一次 `__index__`。拒 `Decimal`、`Fraction` 和仅实现 `__float__` 的对象。E-02 不变。

- 脱离操作系统 C 运行库 `localtime`/`gmtime`，统一走共享 `precision::float_seconds_rounded_us`（按 IEEE-754 真实有理数单次半偶数舍入至微秒）、`numeric_epoch::read_scalar_seconds` 与 `localization::local_timezone()`，消除 Windows MSVC 负时间戳 `OSError` 与三类 `tz=None` 本地区识别割裂。
- 数值协议对齐：拒绝 `bool`/`np.bool_`/`None`/`str`/`bytes`/`bytearray`/`memoryview`（报 `TypeError`）；兼具 `__index__` 与 `__float__` 的对象仅调用一次 `__index__`；接受 `Decimal`、`Fraction`、`np.float32` 及自定义 `__float__` 对象；`NaN` 报 `ValueError`，`±Inf` 或 UTC/转换后超出 `1..=9999` 年份统一报 `OverflowError`。
- 延迟本地时区解析：`tz=None` 时先完成数值协议与 UTC 范围校验，仅在输入合法后才解析进程本地时区；自定义 `tzinfo`、`ZoneInfo` 子类与 `Pydt` 子类 `cls.fromdatetime` 钩子全部保留。
- **已批准增强 `E-02`**：在无系统 `tzdata` 的环境中，若 `local_timezone()` 识别到的地区名为 `"UTC"` 或 `"Etc/UTC"` 且 `ZoneInfo(name)` 抛出 `ZoneInfoNotFoundError`，自动兜底返回 `datetime.timezone.utc`；其它无效或缺库地区名继续按 C18.2 报 `ValueError`。

### 9. 孤立代理字符错误契约（`W-10`/`E-01`）与 `Pydt.utcnow()` 原生时钟直出

> **诊断已覆盖**　以下 W-10、E-01 按[异常标准 D1](exception-standard-20261226.md)区分实际编码、合法分隔符、关键字、解析与配置。W-11 不变。

- **孤立代理诊断统一（`W-10` + `E-01`）**：月份/星期选择器（`is_month`/`is_weekday`/`to_year`/`to_weekday` 等，含 `Pldt` 序列与 NumPy `U` 数组）以及周期/Snap 单位入口（`to_start_of`..`is_last_of`、`snap` 与 `round`/`ceil`/`floor` 的 `freq`）遇到孤立代理码点时，抛出带入口名、参数标签与适用位置索引的普通 `ValueError`。普通 `str` 与 NumPy `U` 数组元素使用有界转义预览（如 `\ud800`）。`Pldt` 的 `freq` 若为 `str` 子类（如 `Hostile(str)`），仅预览安全类型名（如 `freq=<Hostile>`）。两种预览均不调用用户 `__repr__`。
- **精确 `Pydt.utcnow()` 原生时钟直出（`W-11`）**：精确 `Pydt.utcnow()` 直接调用共享 `clock::system_nanos`（欧氏向下取微秒）并单次分配带 `timezone.utc` 的 `Pydt`；`Pydt` 子类仍走 `cls.fromdatetime(datetime.now(timezone.utc))`。

## 二、覆盖范围

`1.2.0` 按下表覆盖既有条款的对应部分。

| 被覆盖条款 | 原条款规定 | 本决定覆盖后口径 |
| --- | --- | --- |
| [K03.1 第 4、7 条](../PLDT与Delta纳秒升级最终讨论决定-20261030.md#pldt-k03) | 保留 `Pydt`/`Pddt` 旧年份填充平台差异，不自动改写非小数年份行为 | 三类 `strftime` 裸 `%Y`/`%G` 在原生轨与系统回退轨统一全平台 ≥4 位补零（含负年 `"-0001"`） |
| [ICR-002](requirements.md) | `Pddt.strftime` 修改路径返回 `dtype=object`，未修改路径委托 `pd.DatetimeIndex.strftime` | `Pddt.strftime` 统一走共享原生/回退计划，返回 `dtype` 动态跟随宿主 `pd.DatetimeIndex([]).strftime("%Y").dtype`，仅输出含孤立代理时回退 `object` |
| [E05](../PLDT与Delta纳秒升级最终讨论决定-20261030.md#pldt-e05) | `Pydt.fromisoformat` 委托 CPython `datetime.fromisoformat`，仅列端扩展序数日 | `Pydt.fromisoformat` 收口至共享 `iso_factory`（`wide_year=false`），接受序数日、混合周格式与跨 3.13–3.15 本地日末 `24[:00[:00[.0+]]]`（含短式 `T24`）；列端严拒所有日末标记 |
| [C18.2](core-assertions.md) | `local` 缺数据时一律不回退 UTC | 仅在 `E-02` 场景（本地名明确为 `"UTC"`/`"Etc/UTC"` 且因缺 `tzdata` 触发 `ZoneInfoNotFoundError`）兜底 `timezone.utc`；其余地区名缺库或无效继续报 `ValueError` |

未被上表点名的既有条款继续适用，包括：K03.1 的 `%f`/`%.0f`–`%.9f` 精度与 `Expr` 拒绝系统 locale、E05 的列端严拒 `24:00` 与 `date_range` 边界、C18.1 的 `ZoneInfo` 子类与 `from_file` 目标限制，以及 C02/C07/C10/C21/C22 的容器、协议与状态边界。

## 三、独立验收

以下代表性输入以公历规则、有理数精确值（`fractions.Fraction`）、Python 标准库协议及隔离环境实跑独立核对，不依赖两段共享代码相互印证：

| 覆盖项 | 固定输入与路径 | 独立预期 |
| --- | --- | --- |
| `strftime` 4 位补零、负年与 dtype | `year ∈ {-10000, -1, 0, 1, 9999, 10000}` 的 `Pddt`/`Pldt`；`Pydt(1, 1, 1, tzinfo=Spy())`；`Pddt.strftime("%Z")` 含 `"\ud800"` | `strftime("%Y")`、`isoformat()`、`ctime()` 负年均为 `"-0001"`；`0000-01-01` `%G == "-0001"`；`Pddt` UTF-8 输出跟随实时 `pd.DatetimeIndex([]).strftime("%Y").dtype`，含代理回退 `object`；`Spy.dst()` 在 `%Y-%m-%d` 下仍被调用，覆写 `timetuple` 仅调用一次 |
| `toseconds` 单次精确舍入 | `ticks ∈ {±5, ±(2^53-1), ±2^53, ±(2^53+1)}` 覆盖 `s/ms/us/ns` | `float(v).hex() == float(Fraction(tick, denominator)).hex()`；`|us| <= 2^33 * 1_000_000` 内 `Pydt.toseconds(utc=True)` 与 `utcfromtimestamp` 无损往返 |
| 整秒不变与回拨保护 | `Asia/Shanghai` 年份 `12000` 的 `Pddt`（含 `ZoneInfo.from_file`）与 `America/New_York` `2024-11-03 05:59:59.6Z` | 宽年 `floor("ms")`/`fsp(3)`/`millisecond`/`add(0)` 成功且长列释 GIL；回拨 `.ceil("s")`/`.round("s")` 得 `07:00 UTC`，`.snap("s")` 得 `06:00 UTC (fold=1)`；`ZoneInfo` 子类与非整秒固定偏移仍走回调/原偏移 |
| 地区周边界与 `size=0` | `Pydt(9999, 12, 27, tzinfo="America/New_York")`；`Pldt.fromdayofyear(2**63-1, 1, size=0)` | `to_start_of("W") == self`、`is_start_of("W") is True`、`is_end_of("W") is False`、`to_end_of("W")` 报 `OverflowError`；`size=0` 返回空列且 `day=0` / `ambiguous=[True]` 仍先报错 |
| `fromisoformat` / `fromtimestamp` / `E-02` | `Pydt.fromisoformat("2024-002")`、`"2024-02-29T24"`、`"20240229T24Z"`、`"2024-02-29T24+05:00"`；`Pydt.fromtimestamp(Decimal("1.25"), timezone.utc)`、`memoryview(b"123.5")`、`253402300800`；`TZ=UTC` 缺 `tzdata` | 标量接受序数日与跨 3.13–3.15 本地日末 `24[:00[:00[.0+]]]`（列端拒绝所有日末标记）；**[参数标准 Q4](param-type-standard-20261226.md) 已覆盖**，`fromtimestamp` 对表中 `Decimal` 报 `TypeError`、拒 `memoryview`、越界报 `OverflowError`、非法输入不触发本地时区发现；`TZ=UTC` 缺库返回 `timezone.utc`，无效名仍报 `ValueError` |
| 孤立代理与 `utcnow` | 含 `"\ud800"` 的 `month`/`weekday`/`unit`/`freq`（含 `Hostile(str)` 与 NumPy `U`）；`Pydt.utcnow()` 与子类 `Child.utcnow()` | **[异常标准 D1](exception-standard-20261226.md) 已覆盖**，确需编码的值失败保留 `__cause__` 并抛普通 `ValueError`（`not isinstance(err, UnicodeEncodeError)`），带入口、参数名、适用位置；普通 `str` 与 NumPy `U` 元素显示有界 `\ud800` 转义预览，`Pldt` 的 `freq` 字符串子类仅显示安全类型名（`freq=<Hostile>`），均不调 `__repr__`；精确 `Pydt.utcnow()` 返回 UTC `Pydt`，子类经 `cls.fromdatetime` |
