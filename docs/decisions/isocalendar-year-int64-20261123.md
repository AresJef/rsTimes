# isocalendar() 的年份使用 Int64

**状态**　已生效（自 1.1.1 起）　**批准日期**　2026-11-23（上海）

**决定**　`Pddt.isocalendar()`、`Pldt.isocalendar()`、`Series.pldt.isocalendar()` 和 `Expr.pldt.isocalendar()` 的 `year` 一律为有符号 `Int64`。`week` 和 `day` 继续使用 `UInt32`。例如，公历 `0000-01-01` 属于 ISO 年 `-1` 的第 `52` 周、星期六。只要日期和其当地时间可表示，四个入口均须返回这个答案。

## 公开结果

| 调用 | 返回对象 | 字段与缺失 |
| --- | --- | --- |
| `Pddt.isocalendar()` | `pandas.DataFrame`。rsTimes 在 `pandas.DatetimeIndex` 子类上覆写此方法。 | 按 `year, week, day` 排列，使用 pandas 可空扩展类型 `Int64, UInt32, UInt32`。保留原日期索引、索引名与行序。一个 `NaT` 对应三格 `pd.NA`。 |
| `Pldt.isocalendar()` | 原生 `polars.Series`，列名来自输入。 | 元素是 `Struct({year: Int64, week: UInt32, day: UInt32})`，字段按此顺序排列。缺失日期对应整个 Struct 为 null。 |
| `polars.Series.pldt.isocalendar()` | 原生 `polars.Series`，从实际 Series 的 `.pldt` 命名空间调用。 | 与上一行具有相同的名称规则、类型、字段顺序和外层有效位。 |
| `polars.Expr.pldt.isocalendar()` | 原生 `polars.Expr`。 | 输入为支持的日期列时，`collect_schema()` 可以提前得出上述 Struct。`DataFrame.select` 和 `LazyFrame.select(...).collect()` 实际算行，结果与 eager 一致。原列名或显式 `.alias(...)` 适用。 |

- Pldt 也可经 `.pldt.isocalendar()` 调用。Pddt 直接调用，`.pddt` 没有此方法。
- `year` 是这一周所属的 ISO 年。`week` 的取值为 1–53，`day` 是 ISO 星期数，星期一为 1、星期日为 7。带时区的日期按该时区的当地日期取值。已有入口的日期类型、时间单位和时区支持范围继续适用。
- schema 固定。全是普通正年份、零年、负 ISO 年、有缺失、全缺失或有日期 dtype 的空列都采用同一组字段类型。调用无需新增参数。依赖 1.1.0 精确 schema 的消费者须将 **year 一栏** 改为 `Int64`，包括做严格类型比较、显式指定输出表结构或合并新旧数据的代码。
- `Pydt.isocalendar()` 继承标准库 `date.isocalendar`，返回带 `year/week/weekday` 的 `IsoCalendarDate`，三个值均为 Python `int`。原生 `pandas.DatetimeIndex.isocalendar()` 遵循 pandas 的规则。Polars 原生 `.dt`、输入工厂 `fromisocalendar(...)`、单项 `isoyear()/isoweek()/isoweekday()` 及九字段的 `timedf()/utctimedf()` 各自维持原契约。`isoyear()` 适合只取一个年份，读者也可以直接从新表中取 `year`。

## 覆盖范围

本决定是上述四个公开入口的最新依据。它取代 P14.2、PLDT J04 第 1 项及其接口对照表中关于 **ISO 年输出为 UInt32，以及因负年或超过 UInt32 而报错** 的规定，亦更新 PR-040 当时保留的标准 ISO 表年份容量边界。P14.2 对单项查询的规定、A03 的容器分工、J04 的其余字段及当地时间规则、PR-040 的共享日历算法与 Pydt 标量协议继续适用。

[Pddt 原决定](../Pddt重写最终讨论决定-20261026.md) · [PLDT 原决定](../PLDT与Delta纳秒升级最终讨论决定-20261030.md) · [核心断言](core-assertions.md)

## 独立验收

以下前五项的预期由公历 400 年周期与 Python 标准库的 ISO 周规则独立核算。对超出 `datetime.date` 年份范围的输入，将年份平移到 `2000 + year % 400`，求 ISO 年、周、星期，再将 ISO 年平移回原周期。这样可检出多条入口共用同一错误内核的情形。

| 输入和路线 | 独立预期或必须保留的区别 |
| --- | --- |
| 无区 `0000-01-01` 与缺失。四个入口。 | 有效行 `(-1, 52, 6)`。Pddt 缺失行三格 `pd.NA`，两条 eager Polars 和 Expr 的缺失行均为外层 null。 |
| 无区 `0000-01-04` 及 `2021-01-01`。 | 分别为 `(0, 1, 2)`、`(2020, 53, 5)`。正年也须验 `year` 的真实 dtype。 |
| Pddt 从 `np.array(["4294967296-01-04"], dtype="datetime64[s]")` 构造。 | 精确得到 `(4294967296, 1, 3)`。沿用 Pddt 的秒单位能力，Polars 的毫秒／微秒／纳秒列只在自身可表示范围内取样。 |
| Polars 毫秒列 `[253416686400000, None]`，分别给 UTC 和 `America/New_York`。 | UTC 有值行 `(10000, 24, 4)`。纽约同一时刻触发真实地区时区范围错误，Pldt／Series 为 `OverflowError`，Expr 可创建与推 schema，在实际 `select` 和 `collect` 中得到 `ComputeError`。单行坏批可核位置 0，其他分批按实际批内位置核。 |
| 区内的纽约当地日期 `9999-06-15`。 | 有效结果 `(9999, 24, 2)`。日期按当地日历解释。已在 UTC/纽约跨当地日的既有用例另保留，防止改取 UTC 日。 |
| 一个有日期 dtype 的空列、一列全缺失、带名多行、切片或多个 chunk、原生 `Date` 与 `Datetime`。 | 对各自支持的容器保 dtype 与字段次序、行数、名称、索引或外层 null。Expr 比较 `collect_schema()`、`select`、lazy `collect` 和别名；抽取 `year`、`week`、`day` 各自核 dtype。独立对照 `isoyear()`、`Pydt.isocalendar()` 和普通 `DatetimeIndex.isocalendar()`。 |

静态类型只验证外层对象。用实际结果核对各字段 dtype、缺失位置和错误阶段。
历史实物见 [1.1.1 发行记录](../releases/1.1.1/records/README.md)。
