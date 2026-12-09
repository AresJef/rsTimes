# rsTimes 1.1.1 公开契约 · isocalendar() 的年份使用 Int64

**批准日期**　2026-11-23（上海）　　**适用版本**　待发 1.1.1 起　　**状态**　用户已批准，待新实物实现与验收。

**决定**　`Pddt.isocalendar()`、`Pldt.isocalendar()`、`Series.pldt.isocalendar()` 和 `Expr.pldt.isocalendar()` 的 `year` 一律为有符号 `Int64`。`week` 和 `day` 继续使用 `UInt32`。例如，公历 `0000-01-01` 属于 ISO 年 `-1` 的第 `52` 周、星期六。只要日期和其当地时间可表示，四个入口均须返回这个答案。

本决定是上述四个公开入口的最新依据。它取代 P14.2、PLDT J04 第 1 项及其接口对照表中关于 **ISO 年输出为 UInt32，以及因负年或超过 UInt32 而报错** 的规定，亦更新 PR-040 当时保留的标准 ISO 表年份容量边界。P14.2 对单项查询的规定、A03 的容器分工、J04 的其余字段及当地时间规则、PR-040 的共享日历算法与 Pydt 标量协议继续适用。1.0.0 要求总表第 3 节、1.1.0 正式包和 B04 回执记录各自当时的合同。本项目按 C01、C24、C25 区分批准、实现与实物签收。[Pddt 原决定][p14] · [PLDT 原决定][j04] · [PR-040][pr040] · [1.0.0 要求总表][oldreq] · [核心指令][agents] · [决定索引][index]

## 1. 调用者可以依赖什么

| 调用 | 返回对象 | 字段与缺失 |
| --- | --- | --- |
| `Pddt.isocalendar()` | `pandas.DataFrame`。rsTimes 在 `pandas.DatetimeIndex` 子类上覆写此方法。 | 按 `year, week, day` 排列，使用 pandas 可空扩展类型 `Int64, UInt32, UInt32`。保留原日期索引、索引名与行序。一个 `NaT` 对应三格 `pd.NA`。 |
| `Pldt.isocalendar()` | 原生 `polars.Series`，列名来自输入。 | 元素是 `Struct({year: Int64, week: UInt32, day: UInt32})`，字段按此顺序排列。缺失日期对应整个 Struct 为 null。 |
| `polars.Series.pldt.isocalendar()` | 原生 `polars.Series`，从实际 Series 的 `.pldt` 命名空间调用。 | 与上一行具有相同的名称规则、类型、字段顺序和外层有效位。 |
| `polars.Expr.pldt.isocalendar()` | 原生 `polars.Expr`。 | 输入为支持的日期列时，`collect_schema()` 可以提前得出上述 Struct。`DataFrame.select` 和 `LazyFrame.select(...).collect()` 实际算行，结果与 eager 一致。原列名或显式 `.alias(...)` 适用。 |

- `Pldt(...).pldt.isocalendar()` 也是可用写法。本次在 B04 安装中实查，它取得与原生 Series 相同的 `_SeriesNamespace`，普通日期及 null 的结果与直接调用一致。新包用负年再核一次这条路径，可沿用 Series 的说明和示例。`Pddt(...).pddt` 的命名空间没有此方法，pandas 侧直接写 `dates.isocalendar()`。
- `year` 是这一周所属的 ISO 年。`week` 的取值为 1–53，`day` 是 ISO 星期数，星期一为 1、星期日为 7。带时区的日期按该时区的当地日期取值。已有入口的日期类型、时间单位和时区支持范围继续适用。
- schema 固定。全是普通正年份、零年、负 ISO 年、有缺失、全缺失或有日期 dtype 的空列都采用同一组字段类型。调用无需新增参数。依赖 1.1.0 精确 schema 的消费者须将 **year 一栏** 改为 `Int64`，包括做严格类型比较、显式指定输出表结构或合并新旧数据的代码。
- `Pydt.isocalendar()` 继承标准库 `date.isocalendar`，返回带 `year/week/weekday` 的 `IsoCalendarDate`，三个值均为 Python `int`。原生 `pandas.DatetimeIndex.isocalendar()` 遵循 pandas 的规则。Polars 原生 `.dt`、输入工厂 `fromisocalendar(...)`、单项 `isoyear()/isoweek()/isoweekday()` 及九字段的 `timedf()/utctimedf()` 各自维持原契约。`isoyear()` 适合只取一个年份，读者也可以直接从新表中取 `year`。

## 2. 当前实物与需要动的代码

对照正式 1.1.0（`v1.1.0`，`f356fa83f1afcb1ea518cd4d655b7c3e67f3ce1c`）及 B04 修订后的 1.1.1 本机输入。下文的产品行号对应提交 `b53783524b4dc59321d9dc48c885fc1bf781a59b`，tree `70d95c8caf6d21d08b76f78108949148288c7e55`。Pages 行号对应提交 `4ad7d5e39b99a5533b8be269d9ee6ba381adbeed`，tree `594c360c4a597c5b21bfd958a1bb7d8dd27fe13f`。按符号定位可用于后继检出。[正式版的验收记录][release]

**本次实查。** 从源码外以 `-I -B` 导入 B04 的 CP313，实际 native 为 `9263f9c19ff6588b004f8e539aae35ab2a78a7170792853724b41d7de8bea833`。普通正年在 Pddt 的三列和 Expr 推导的三个字段均为 `UInt32`。对 `0000-01-01`，两个类及原生 Series 的表查询报 `OverflowError`，Expr 的实际 `select` 和 `collect` 均报 `ComputeError`。同一输入的两个类用 `isoyear()` 取得 `-1`。`datetime64[s]` 的 `4294967296-01-04` 在旧 Pddt 表中也报 `OverflowError`。逐个读取 B04 精确版预览的 HTML，四个 `isocalendar` 锚点仍写旧字段类型，三个 Polars `isoyear` 锚点仍写旧表容量。下列新结果属于批准的验收预期。

| 修改点 | 实施要求 | 能发现遗漏的检查 |
| --- | --- | --- |
| Pddt 原生查询。`rust/pddt/queries.rs`，`iso_table` 第 171 行，年份检查在第 222 行。 | 删除 ISO 年限于 `0..=u32::MAX` 的检查及配套旧诊断。沿用现成的三项 `i64` 输出、NaT 掩码、当地日历计算及行位置。 | 负 ISO 年和大于 `u32::MAX` 的年份均按第 6 节给出精确正解。 |
| pandas 封装。`src/rstimes/pddt.py`，`_calendar_query` 的 `code == 201`，第 611–619 行。 | 按列名分别构造 pandas `Int64, UInt32, UInt32`，复用原掩码及 `index=self`。 | 普通日期与空表均逐列比 dtype。混合表检查索引、缺失和值。 |
| Polars 规划。`rust/pldt/queries.rs`，`meta` 第 51 行、`output_field` 第 376 行。 | 查询 201 的三个字段用同一份名称及目标类型定义。schema 从中得到有序的混合字段。 | 不执行数据也能推导类型。再把 schema 与真实 `select`、`collect` 比较。 |
| Polars 求值。同文件 `table` 第 237 行，年份检查在第 281 行，字段组装在第 333–355 行。 | 移除 ISO 年的旧拒绝，保留已有 `Int64` 年份，周和星期输出为 `UInt32`。可让规划和求值共用这三项小定义。保留行错误位置、名称、Struct 外层有效位，以及 202/203 的九字段分支。 | 同一组负年、有值与 null 的输入跑 Pldt、原生 Series、Expr。专门检查 `is_null()` 和抽取 `struct.field("year")` 的 dtype。 |
| 复用边界。`rust/calendar_query.rs` 的 `iso_at/iso_from_start` 向两端提供 `[i64; 3]`。`src/rstimes/pldt.py` 的 `_query_operation` 第 1420 行、原生 `pldt_query/_pldt_query` 负责现有派发。 | 直接复用有符号计算和现有插件。输入单位、时区支持、日期构造、索引、别名、逐行回调及查询缓存各守原职责。公开方法继续无参数。 | 日期跨年、相同当地日、真实时区回调、批次与空列均按原有路径验证。 |

[共享日历][calrs] · [pandas 原生出口][pdrs] · [pandas 封装][pdpy] · [Polars 输出字段与求值][plrs] · [Polars 封装][plpy]

## 3. 随包帮助、IDE 和 API 页逐入口修订

沿用已批准文案标准 A–E。**A** 按读者要做的事选本地短例、同版共享例或一句说明。**B** 用固定输入紧接可见答案。**C** 按实际接收者讲调用、结果与错误阶段。**D** 把安装存根和渲染出的参数、返回、错误栏当作读者正文。**E** 核从 IDE、帮助、指南与发行说明点入的真实版本与目标。实物验收以本项目的真实调用和同版结果为准。[项目内的文案维护说明][style]

下表的英文可直接作首句或正文。先解释读者拿到什么，再在 Returns 对应栏标明精确字段类型、顺序和缺失。推荐的可见例只解答该行的问题。内部验收另外核 dtype 和路径。

| 面向用户的位置 | 所需文案与例子 | 逐项验收 |
| --- | --- | --- |
| `Pddt.isocalendar`。`src/rstimes/pddt.py` 第 3319 行、`pddt.pyi` 第 2208 行 → `api/reference/rstimes/pddt/index.html#rstimes.pddt.Pddt.isocalendar`。 | “Get the ISO week year, week number, and weekday for each date.” Returns 说明 “The table keeps your date index. The year column uses nullable Int64. The week and day columns use nullable UInt32. A missing date leaves all three cells missing.” 将只显示第 53 周的首例换成第 4 节的负年加缺失例。 | A/B/D。两包实际 `inspect.getdoc(Pddt.isocalendar)`、安装存根及渲染 Returns 均能回答“负年能取吗、哪列变了、索引和缺失怎样”。同版网页有 Pddt 自己的例子。 |
| `Pldt.isocalendar`。`src/rstimes/pldt.pyi` 第 2307 行 → `api/reference/rstimes/pldt/index.html#rstimes.pldt.Pldt.isocalendar`。 | “Get the ISO week year, week number, and weekday for each date in this column.” Returns 写明原生 Struct Series、原名及 “The year field uses Int64. The week and day fields use UInt32. A missing date gives a null result.” 本地例用 `Pldt(...).isocalendar()` 展示完整负年记录与 null。 | A/B/C/D。查实际 Pldt 帮助、独立存根块和 API 页。点开 Pldt 指南锚点，看到类方法的真实调用。 |
| `Series.pldt.isocalendar`。`pldt.pyi` 第 6697 行 → `api/polars-series.html#polars.Series.pldt.isocalendar`。 | “Read the ISO week fields from a Polars date Series.” Returns 给同一 Struct、字段类型、名称与 null。用原生 Series 算 `2021-01-01`，显示 `year=2020, week=53, day=5`，让读者看出它与公历年的差别。 | A/B/C/D。示例含注册导入及 `source.pldt.isocalendar()`，源码外复制可执行。拿可运行且输出相同的 `Pldt.isocalendar()` 例子替换时，此接收者检查须失败。 |
| `Expr.pldt.isocalendar`。`pldt.pyi` 第 10675 行 → `api/polars-expressions.html#polars.Expr.pldt.isocalendar`。 | “Build an expression that returns the ISO week fields for each date.” Returns 写明实际计算后得到同一 Struct。举例使用 `pl.col("event").pldt.isocalendar()`。Raises 解释地区日期超出支持范围会在 `select` 或 `collect` 算行时报 `polars.exceptions.ComputeError`。 | B/C/D。检查 Expr 特有的存根和 HTML。点到 Expr 例、实际 `select` 和 lazy `collect`，核名称、低于零的年值与 schema。换成能算出同一结果的 eager 例应精确报到本入口。 |
| 三个 Polars 入口的共享运行帮助。`src/rstimes/pldt.py` 的 `_QueryMethods.isocalendar` 第 2984 行。 | 共用一份说明，保留 “On a Pldt”“On a native Polars Series”“In a Polars query” 等简短标签，分别给真实接收者及同版路线。eager 错误可写 “A date can fit in the column and still be outside the range supported for its named time zone.” Expr 段说明发生在算行阶段。保留实际的无效输入类型说明。 | C/D/E。在两份安装分别通过类、真实 Series 的命名空间、真实 Expr 的命名空间读取运行帮助，允许它们共用同一函数。按标签验证各自路径及对应结果，删除一条应报出该入口。 |
| 相邻的 `isoyear()` 提示。`pldt.py` 第 2409 行，`pldt.pyi` 第 1840、6230、10158 行及对应三张 API 页的 `.isoyear` 锚点。 | 清理将单年查询解释成规避 UInt32 表容量的措辞。用一句 “Get just the ISO week year. It can be negative.” 相应原生 Series/Expr 返回和地区时区限制按该入口的既有帮助保留。Pddt 的 `pddt.py:3008`、`pddt.pyi:1954` 已说明有符号，复核其文字即可。 | A/C/E。一句解释适合此用途，可链接本接收者的同版日历表示例。不要把三字段内容复制到每个单年查询。读者不能得到换成 `isoyear()` 就能绕过地区时区范围的暗示。 |

[两种 Pddt 文案来源][pdpy] · [Pddt 存根][pdstub] · [共享 Polars 帮助][plpy] · [三个独立的 Polars 存根块][plstub]

## 4. Pages、仓内指南与发行文案逐页落点

**Pddt 的短例**可同时用于安装帮助与同版指南。以下输出是新契约的验收答案。

```python
from rstimes import Pddt

dates = Pddt(["0000-01-01", None], unit="us", name="event")
print(dates.isocalendar()["year"].tolist())
```

```text
[-1, <NA>]
```

**Pldt 的短例**用同样的日期展示完整记录。读者可以直接看到星期六为 6、缺失行整体为 null。

```python
from rstimes import Pldt

dates = Pldt(["0000-01-01", None], unit="us", name="event")
print(dates.isocalendar().to_list())
```

```text
[{'year': -1, 'week': 52, 'day': 6}, None]
```

**原生 Series 的短例**回答“为什么 1 月 1 日会读到去年的年份”。这里保留 `source.pldt`，方便从已有 Polars 列开始的读者直接使用。

```python
import polars as pl
import rstimes.pldt

source = pl.Series("event", ["2021-01-01", None]).str.to_datetime(time_unit="us")
print(source.pldt.isocalendar().to_list())
```

```text
[{'year': 2020, 'week': 53, 'day': 5}, None]
```

**Expr 的短例**回答“在查询里怎样算出来”。读者能看到哪一行创建表达式、哪一行取回计算结果。

```python
import polars as pl
import rstimes.pldt

source = pl.Series("event", ["2021-01-01", None]).str.to_datetime(time_unit="us")
frame = source.to_frame()
expr = pl.col("event").pldt.isocalendar()
print(frame.lazy().select(expr).collect()["event"].to_list())
```

```text
[{'year': 2020, 'week': 53, 'day': 5}, None]
```

| 页面或资料 | 写给读者的具体调整 | 阅读与实跑标准 |
| --- | --- | --- |
| Pages `documentation/guides/pddt-boundaries.md`。 | 在月查询旁加一段“Read the year a week belongs to”，用上面的 Pddt 例并解释 `<NA>`。登记一个新的同版可见锚点，建议 `pddt-iso-week-year`。当前 pandas 的 `pddt-calendar-query-forms` 是后台核对。 | A/B/E。由 Pddt API 的示例链接直接抵达该段，用户能复制并看到 `[-1, <NA>]`。后台短例的存在不能代替这条读者路线。 |
| Pages `documentation/guides/pldt-queries.md` 第 26–48 行，保留 `pldt-extract-iso-week-struct`。 | 使用上面的 Pldt 例。紧接输出写清年份可为负、三个字段的类型和 `day` 的含义。保留一句独立的地区时区超界说明。 | A/B/C。此页回答“为什么 0000 年第一天会得到 −1”，读者在同一屏看见日期、结果及一句解释。 |
| Pages `documentation/guides/pldt-output.md` 第 121 行起，保留 `pldt-series-isocalendar`。 | 用原生 `Series.pldt` 和现有 `2021-01-01`。输出后写 “January 1, 2021 falls in the last ISO week of 2020.” 接一句混合字段类型。 | B/C。用真实原生 Series 和此锚点验收，保留可复制的注册导入。输出不会单独证明字段类型，后台要读实际 dtype。 |
| Pages `documentation/guides/expressions-queries.md` 第 56–79 行，保留 `expr-iso-field-structure`。 | 将例中的裸微秒大整数换成可读日期，例如用 `pl.Series("event", ["2021-01-01", None]).str.to_datetime(time_unit="us")` 建列。可见例展示 `pl.col("event").pldt.isocalendar()` 的实际查询结果，保留 `struct.field("week")` 的取用提示。写清具名时区出错阶段。 | A/B/C。普通输入得到 `[{'year': 2020, 'week': 53, 'day': 5}, None]`。验证器另跑负年、`collect_schema`、`select` 和 `collect`。登记了哪种执行方式就要有哪种实跑回执。 |
| 两份仓内使用说明。产品 `docs/Pddt与parse_epoch使用说明.md` 第 166 行、`docs/Pldt使用说明.md` 第 357–360 行。 | 中文指南可直接写“`year` 表示这一周属于哪一年，也可以为负数。例如，`2021-01-01` 属于 2020 年第 53 周。年份列用可空 `Int64`，周数和星期数用可空 `UInt32`。” 英文 Pldt 指南采用第 3 节的字段与 null 说明，并链接同版 Pldt 例。 | B/E。保留正文原语言、宿主差异、已有相邻查询说明。两份指南都应能回答 `0000-01-01` 的结果。 |
| Pages `documentation/compatibility/migration.md` 的 1.1.1 升级段，以及产品的 `docs/releases/v1.1.1.md`。 | 当前版本项增加 “In the pandas table and Polars struct returned by `isocalendar()`, the year now uses Int64 and can be negative. If you declare the result schema yourself, change year to Int64. Week and day still use UInt32.” 网页上按字段名标记 `year/week/day`，链接同版用法。 | A/E。供严格类型比对的用户从升级页或 GitHub Release 即可调整，原升级命令照原验收。已发布版本的历史页保留原规则。 |
| 包描述与其他入口。`pyproject.toml` 的短描述、`README.md`（也是 PyPI 长描述）、包元数据、`demo/pddt.py` 第 87 行、`demo/pydt.py` 第 208 行。 | 已核短描述、README 无 ISO 年类型承诺。现有 demo 分别显示 Pddt 表及 Pydt 的标量结果。复跑相关行。若待发生成文案中另有“全部 UInt32”或负年报错，按所属接收者修正。 | E。GitHub / PyPI 的通用介绍无须加入一段 dtype 说明。查看新 wheel METADATA、同版仓内链接、实际 Release 正文和 Pages 展示，按正式发行节点分别记录。 |

[Pages 的 Pddt 指南][pddtguide] · [Pldt 查询指南][plguide] · [Series 指南][serguide] · [Expr 指南][exprguide] · [升级页][migration] · [两份仓内说明中的 pandas 指南][pdrepo] · [Polars 指南][plrepo] · [1.1.1 发行说明来源][notes]

## 5. 替换旧验收规则，重新生成对应页面和登记

| 现有位置 | 在后继工作目录中应做的事 | 必须报红的反例 |
| --- | --- | --- |
| 产品正式测试 `tests/pddt/test_rewrite_queries.py` 第 88 行起、`tests/pldt/test_calendar_queries.py` 第 120 行起。 | 将旧测试名称、三栏全 UInt32、负 ISO 年／超 u32 一律拒绝等断言，改为第 1、6 节的 dtype、确切值和有效位。保留 `tests/pldt/test_table_day_cache.py` 的当地日期与分块，`tests/pddt/test_query_kernel_optimization.py` 的真实时区回调次数，以及既有工厂和单项查询测试。 | 原 B04 实物跑新断言应失败。把 `week` 或 `day` 错改 `Int64`、对正数返回旧类型、负数回绕、把外层 null 变成三项皆 null 的有效 Struct，分别能被查出。 |
| Pages 后台逐例验证 `documentation/_checks/guides/pddt-boundaries.txt`（第 88–102 行）、`pldt-queries.txt`（第 45–60 行）、`expressions-queries.txt`（第 28、45–51 行）。 | 以固定的独立答案验证负年成功和混合 schema。原有等长参数错误、行序、真正的地区时区拒绝仍有自己的输入和断言。对已登记的 streaming 方式保留实跑。 | 只更新显示文案、只改 eager、只改 schema 或只改 worker，至少一条真实执行路径会失败。 |
| Pages `documentation/_data/examples.json`、`reader-targets.json` 与 `coverage.json` 的生成源。 | 按例 ID 修正四条老预期和场景标签，分别为 `pddt-calendar-query-forms`、`pldt-iso-struct-query`、`expr-calendar-integer-and-boolean-queries`、`expr-query-row-arguments-and-errors`。前者的 `UInt32-error` 当前散布在 **19 个 Pddt 入口**，包括 `is_month`。只给实际调用的入口记证。另将第 4 节的三个既有可见例及新增 Pddt 例登记到正确的 API，Pldt 指向自己的锚点。 | 重算改前改后的逐入口差异。任一无关查询再得“负 ISO 年容量错误”，或 Series 与 Expr 的可运行例子互换，均须指出具体入口。具名时区超界可另标给实际见证它的案例。 |
| Pages `documentation/_tools/check_reader_copy.py`。`READER_GUIDES` 第 39 行，原 ISO 检查第 180–187 行。 | 针对四个 API 条目按字段、接收者及 Raises 验收。纳入此次新增 Pddt 指南段及迁移段的定向检查。现有检测把 `UInt32` 和 `isoyear()` 同时出现当作成功，应能识别真实字段归属和过期错误原因。九字段 `timedf` 仍按原条件核。 | 在任一安装存根或对应渲染 API 恢复“year 用 UInt32”“负 ISO 年会报错”，或仅将 `year` 和 `week` 的 dtype 对调，应报出该接收者和实际载体。在迁移页介绍旧版本允许提及其旧类型。 |
| Pages `documentation/_tools/check_regional_raises.py`，第 72–98 行及安装／HTML 检查入口。 | 改写 `isocalendar` 专用的“负年导致 UInt32 超界、改取 isoyear”规则。保住 40 个方法各自真实的地区时区异常。逐一读取 Pldt／Series／Expr 的 Returns、Raises 与共享运行帮助。Pddt 的 pandas 规则独立核。 | 删除真实地区时区原因，或把 Expr 算行的错误写成创建时抛出 `OverflowError`，均要报红。只在 Notes 塞入几个关键词不能掩盖错误的 Raises。 |
| 原 B04 与上一轮文案验收脚本。B04 `checks/regional-pairs.py`、`regional-controls.py`、`freeze-sources.py`、`verify-delivery.py`，以及上轮 `checks/check-surfaces.py`、`page-controls.py` 的承接路径。 | 原脚本、旧回执、旧报告保持历史身份。后继验收替换旧 Struct 常量、负年错误反控、`iso_boundaries` 新旧全等的判定和“只改文案、AST 必须全等”的旧范围。其余具名时区和非 ISO 对照继续逐项比较。新表、报告和重放入口引用新包与新站。 | 回放旧包能复现旧拒绝，新包必须通过新合同。只换 HTML、只换帮助，或引用旧 wheel 的回执去签新 schema 都应失败。 |
| 站点生成与可见页面。`documentation/_tools/{extract_stubs,render_namespaces,link_examples,inventory,sync_coverage,export_evidence,prepare_pages}.py`。 | 复用生成链，从同版已安装 wheel 提取存根，用登记例建立深链，重生受影响的 API、网页搜索、公开 CSV/JSON、验收清单与指纹。`_data/public-api.json`、`coverage.json`、版本绑定等按实际差异更新。浏览器实际点开第 3 节四条深链、三个相邻 Polars `isoyear` 和第 4 节的例子。 | 源文件写对但网页仍显示旧答案、链接到错误接收者、预览输入混用旧 wheel，分别应失败。旧精确版网页及历史回执单列。 |

[两份产品测试中的 pandas 用例][pdtest] · [Polars 用例][pltest] · [Pages 实例登记][cases] · [Pages 文案检查][readercheck] · [地区错误检查][zonecheck]

历史反控重放旧版本拒绝负 ISO 年的行为。现行验收要求无区负 ISO 年成功，具名地区时区超出宿主可表示范围时仍按实际接收者和执行阶段报错。

## 6. 新实物的验收与接回发行条件

以下前五项的预期由公历 400 年周期与 Python 标准库的 ISO 周规则独立核算。对超出 `datetime.date` 年份范围的输入，将年份平移到 `2000 + year % 400`，求 ISO 年、周、星期，再将 ISO 年平移回原周期。这样可检出多条入口共用同一错误内核的情形。

| 输入和路线 | 独立预期或必须保留的区别 |
| --- | --- |
| 无区 `0000-01-01` 与缺失。四个入口。 | 有效行 `(-1, 52, 6)`。Pddt 缺失行三格 `pd.NA`，两条 eager Polars 和 Expr 的缺失行均为外层 null。 |
| 无区 `0000-01-04` 及 `2021-01-01`。 | 分别为 `(0, 1, 2)`、`(2020, 53, 5)`。正年也须验 `year` 的真实 dtype。 |
| Pddt 从 `np.array(["4294967296-01-04"], dtype="datetime64[s]")` 构造。 | 精确得到 `(4294967296, 1, 3)`。沿用 Pddt 的秒单位能力，Polars 的毫秒／微秒／纳秒列只在自身可表示范围内取样。 |
| Polars 毫秒列 `[253416686400000, None]`，分别给 UTC 和 `America/New_York`。 | UTC 有值行 `(10000, 24, 4)`。纽约同一时刻触发真实地区时区范围错误，Pldt／Series 为 `OverflowError`，Expr 可创建与推 schema，在实际 `select` 和 `collect` 中得到 `ComputeError`。单行坏批可核位置 0，其他分批按实际批内位置核。 |
| 区内的纽约当地日期 `9999-06-15`。 | 有效结果 `(9999, 24, 2)`。日期按当地日历解释。已在 UTC/纽约跨当地日的既有用例另保留，防止改取 UTC 日。 |
| 一个有日期 dtype 的空列、一列全缺失、带名多行、切片或多个 chunk、原生 `Date` 与 `Datetime`。 | 对各自支持的容器保 dtype 与字段次序、行数、名称、索引或外层 null。Expr 比较 `collect_schema()`、`select`、lazy `collect` 和别名；抽取 `year`、`week`、`day` 各自核 dtype。独立对照 `isoyear()`、`Pydt.isocalendar()` 和普通 `DatetimeIndex.isocalendar()`。 |

**交付次序。** 执行者先以冻结旧实物跑新断言并记录原因，再用改后的产品源码构建 CP313、CP315t 两份新 wheel。由源码目录外读取实际安装、native、RECORD、存根和帮助，分别跑上述数据例及改到的随包示例。CP315t 按项目口径记录实际导入前、导入后、完成查询后的 GIL。Pyright 1.1.414 按项目 `tools/check_typing.py --full` 验 3.12、3.14、3.15 三套视图。静态检查证明外层类型，字段 dtype 以真实结果验收。

Pages 用同一产品绑定的输入重新生成。每改完一页就运行该页的例子，最后再按既有整站流程复跑。报告列出四个 API 锚点、读者看到的英文与输出、七个既有相关案例及新增例的去向、覆盖表受影响行和真实浏览器路线。写作反例与功能反例分别报到位置。同版 API、指南、随包帮助、存根和发行说明对同一个问题须给出一致答案。

核对预览的 `1.1.1/verification/coverage.csv`、`coverage.json`、`receivers.json` 及根 `_meta/build.json`、`_meta/files.json`。精确版 `1.1.1/` 显示新契约。归档的 `1.0.0/` 和 `1.1.0/` 仍介绍各自实物。本次读取的 B04 预览中，root 和 latest 指向 1.1.0，正式默认入口按原发行步骤切换。

**发行状态。** 本文件登记公开合同与实施范围。B04 的地区时区结论可按原实物引用。新的混合 schema、安装帮助和预览须有各自的新实物证据。R10 的恢复、48 个 wheel 加 1 个 sdist、143 项发行性能比较及 Pages 公网切换，由原 1.1.1 发行流程验收。对调用者可见的开销是物化的年份数据每个元素从 4 字节变为 8 字节；整表实际内存和运行速度以实物测量为准。[正式发行记录][release]

[index]: README.md
[agents]: ../../AGENTS.md
[p14]: ../Pddt重写最终讨论决定-20261026.md
[j04]: ../PLDT与Delta纳秒升级最终讨论决定-20261030.md
[pr040]: sources/rsTimes-ProductReady最终讨论决定-20261113.md#pr-040
[oldreq]: requirements.md
[style]: ../development.md#用户文案与示例
[release]: ../releases/1.1.1/records/README.md
[calrs]: ../../rust/calendar_query.rs
[pdrs]: ../../rust/pddt/queries.rs
[pdpy]: ../../src/rstimes/pddt.py
[pdstub]: ../../src/rstimes/pddt.pyi
[plrs]: ../../rust/pldt/queries.rs
[plpy]: ../../src/rstimes/pldt.py
[plstub]: ../../src/rstimes/pldt.pyi
[pdrepo]: ../../docs/Pddt与parse_epoch使用说明.md
[plrepo]: ../../docs/Pldt使用说明.md
[notes]: ../../docs/releases/v1.1.1.md
[pdtest]: ../../tests/pddt/test_rewrite_queries.py
[pltest]: ../../tests/pldt/test_calendar_queries.py
[pddtguide]: ../../.local/worktrees/pages/documentation/guides/pddt-boundaries.md
[plguide]: ../../.local/worktrees/pages/documentation/guides/pldt-queries.md
[serguide]: ../../.local/worktrees/pages/documentation/guides/pldt-output.md
[exprguide]: ../../.local/worktrees/pages/documentation/guides/expressions-queries.md
[migration]: ../../.local/worktrees/pages/documentation/compatibility/migration.md
[cases]: ../../.local/worktrees/pages/documentation/_data/examples.json
[readercheck]: ../../.local/worktrees/pages/documentation/_tools/check_reader_copy.py
[zonecheck]: ../../.local/worktrees/pages/documentation/_tools/check_regional_raises.py
