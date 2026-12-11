# Delta 使用说明

`Delta` 保存相对增量和可选的绝对字段。本文件描述 rsTimes 1.0.0 的纳秒值核和接口。支持范围见[发行说明](releases/v1.0.0.md)。[示范说明](../demo/README.md)介绍如何安装对应的包并校验实际运行文件。

```python
from datetime import date, datetime, timedelta
from rstimes import Delta
from rstimes.delta import Delta as SameDelta
assert Delta is SameDelta

assert date(2024, 1, 31) + Delta(months=1) == date(2024, 2, 29)
assert datetime(2024, 1, 31, 12) + Delta(months=1, hour=9) == datetime(2024, 2, 29, 9)
```

## 构造、None与整数

相对参数为years、quarters、months、weeks、days、hours、minutes、seconds、milliseconds、microseconds，以及仅关键字nanoseconds；有符号数表示真实增减量，0表示零增量，不接受None。原19个位置不移动，nanoseconds和绝对nanosecond均只能通过关键字传入。

绝对参数用于设置字段，默认None。省略或None表示未设置，数字代表明确设置；不能再用0或负数表示跳过。

| 绝对字段 | 合法输入 |
|---|---|
| year、month、day | 正整数；高于9999、12、31仍取该上界，应用日期时保留月底处理 |
| weekday | 整数0—6，周一到周日 |
| hour | 整数0—23 |
| minute、second | 整数0—59 |
| millisecond | 整数0—999 |
| microsecond | 整数0—999999 |
| nanosecond | 整数0—999，六位微秒之后的额外尾数；None保留，0明确清零 |

绝对字段接受标准整数协议，包括NumPy整数；float即使为9.0也报TypeError。星期和时钟字段超过范围报ValueError，不再静默截取。极端整数及真实计算溢出报OverflowError。

```python
assert Delta(hour=None).hour is None
assert Delta(hour=0).hour == 0
# Delta(hour=-1)   # ValueError；请改为hour=None
# Delta(hour=9.8)  # TypeError；请传明确的整数
# Delta(hour=25)   # ValueError；小时只能0—23
```

weeks至nanoseconds这八个固定时长单位保留既定真实浮点类型的小数能力，精确合并二进制浮点后，最后一次舍入到纳秒，中点取偶。相对years、quarters、months要求整数协议，拒绝float（含1.0）和布尔；一年半请用months=18。相对增量会进位，绝对字段设置不会把超出范围的时钟变成下一天。应用到datetime／Pydt或返回timedelta时，先保留完整结果，出口才最后一次舍入到微秒；Timestamp／Pddt／Pldt保留真实纳秒。已有列保持unit，精度不够时明确报错，用户主动as_unit。

```python
assert Delta(hours=1.5) == Delta(hours=1, minutes=30)
negative=Delta(microseconds=-1)
assert (negative.days,negative.hours,negative.minutes,negative.seconds,negative.microseconds)==(-1,23,59,59,999999)
assert Delta(nanoseconds=1).nanoseconds == 1
assert Delta(nanoseconds=1).to_timedelta() == timedelta(0)
assert Delta(nanoseconds=500).to_timedelta() == timedelta(0)
assert Delta(nanoseconds=1500).to_timedelta() == timedelta(microseconds=2)
```

同时指定millisecond和microsecond时，毫秒部分由millisecond决定，microsecond只保留末三位。nanosecond表示额外0—999尾数；只设置microsecond会清除来源纳秒尾数，只设置nanosecond则保留来源微秒。month/day调整仍有日历含义；1月31日加一个月再减一个月可能得到1月29日。

## 运算与比较

支持已约定方向上的Delta、timedelta、date/datetime、dateutil.relativedelta及NumPy日期/时长标量运算。返回类型、反向调用和用户子类构造沿各操作规则处理；不能把所有运算都理解成秒数加减。绝对字段按运算的左右优先级保留，因此Delta(hour=9)减去自身仍可包含hour=9。

只有同值域Delta参与值相等比较；跨类型比较返回NotImplemented，由Python决定最终结果。Delta(days=1)不再与timedelta(days=1)或relativedelta(days=1)相等。字段不变，对象哈希稳定，适合作为同类型字典/集合键；不支持排序。

from_relativedelta按来源实际日期含义转换，不机械套直接构造规则：来源year/month/day为0表示未设置，时钟0仍表示设置为0，过大的day保留其月底意义。不能准确表示的字段、非空weekday和非零leapdays明确拒绝，不能悄悄丢掉含义。

导入直接读取来源字段，不调用`normalized()`，包括子类自定义实现。支持的小数时长由Rust按与Delta构造相同的规则处理，避免分段舍入或直接截掉小数。真实子类的字段读取和数值转换错误正常传播。补偿年月先完成必要的进退位，再判断是否可表示，例如绝对10000年1月减一个月可以得到9999年12月。

来源子类的数值转换若改变了 weekday／leapdays，完成相关读取后仍会检查这两项；不能借转换回调将不支持的规则悄悄带入 Delta。这项检查不改变 Delta 自身的归一化规则，也不重放数值转换。

转换后得到的是Delta，遵循Delta自身的规则：date不会因为小时增量自动变成datetime，日期运算保留既定fold规则，绝对字段的减法也不承诺与原relativedelta的反向应用完全等价。需要来源完整行为时，直接使用来源对象。

```python
from dateutil.relativedelta import relativedelta
assert Delta.from_relativedelta(relativedelta(hours=1.5)) == Delta(hours=1, minutes=30)
assert Delta.from_relativedelta(relativedelta(year=10000, month=1, months=-1)) == Delta(year=9999, month=12)
start = datetime(2024, 1, 1)
assert start + Delta(hours=1.1, microseconds=-1.5) == datetime(2024, 1, 1, 1, 5, 59, 999998)
```

该例先得到规范的`...999998微秒＋500纳秒`，再投影到datetime；恰好半微秒时取偶数999998。不能把升级前只保存微秒的旧预期当成新纳秒核心的答案。

## 批量应用与固定时长

```python
assert Delta(days=1).apply_many([date(2024,1,1),date(2024,1,2)]) == [date(2024,1,2),date(2024,1,3)]
assert Delta(hours=25).to_timedelta() == timedelta(days=1,hours=1)
assert Delta(months=1).to_timedelta(date(2024,1,31)) == timedelta(days=29)
```

apply_many返回按原顺序排列的list，每项含义与value + delta一致；出错不返回部分结果。to_timedelta无起点时只转换可精确表达的固定时长；含日历年月、星期或绝对字段时需要起点，按(start + delta) - start计算。最终返回标准timedelta；有纳秒时先保留纳秒计算，再最后一次舍入到微秒。

NumPy的datetime64/timedelta64两类NaT均报ValueError。已支持的单位、方向和NumPy标量边界继续按现行契约处理，不扩成任意数组广播。

## 不可变值、复制和保存

字段只读，重复调用__init__不改变既有值。由标准库 `copy.copy` 和 `copy.deepcopy` 分派复制协议。默认复制和 pickle 保留本包值及正常子类字典/可写 slots。真实reducer、getstate/setstate及copyreg注册按实际选择重建，不额外带入未选字段；它们也可返回其它类型或原对象。深复制继续使用同一memo保别名和循环，原异常保持。`__getstate__()` 返回 `("rstimes.delta", 2, tuple_of_17_ints, metadata)`，基础 Delta 的 `metadata` 为 `None`。`__setstate__()` 校验第三项是由 17 个精确 Python 整数组成的元组，第三项为 `bytes(144)` 时抛出 `TypeError`。恢复后按规范字段计算哈希。哈希用固定混合规则处理规范字段，在同一字宽的 Python 版本间确定且不分配 Python 元组。Polars Binary 伴随列和标量 Delta Expr 使用 136 字节的小端记录。pickle 归约的私有重建实参在同一规范记录前加 8 字节标记，共 144 字节，另外传递业务状态。旧 v1 状态和 cyTimes 状态均被拒绝。pickle 仅用于可信数据。

直接数值参数拒绝Python／NumPy布尔。公开None仅表达参数含义；Delta内部仍使用紧凑整数表示，不把Python对象带进普通运算内核。历史PLDT纳秒升级时，CPython3.13／macOS ARM64实测基础对象由冻结起点64字节增至80字节，纳秒及额外字段的存储成本明确保留；不将该单环境观察冒称全部平台大小，整数构造、既有主要运算与相关批量路径仍受逐项5%性能保护。

## NumPy 和状态恢复的本轮修正

NumPy dtype 的倍数会计入日期或时长，例如 `datetime64(1, "10D")` 是纪元后的第10天。原始刻度和纳秒先进入同一内核；返回datetime时仅在最终微秒出口取偶舍入，不提前截尾。两类NaT均报ValueError，ps/fs/as及generic不扩成新支持。

`apply_many(values)` 的每项结果与普通 `value + delta` 保持一致，包括返回类型与错误。datetime64的Y/M/W/D单位在普通左侧`value +/- delta`及批量中返回date；h/m/s/ms/us/ns返回datetime。`delta + value`及显式反向方法保留各自datetime合同。timedelta64的W/D/h/m/s/ms/us/ns普通标量正反方向均返回Delta并保留真实纳秒；Y/M仅保留Delta在左的既定支持，普通NumPy左方向及对应批量仍报错。不扩成任意ndarray广播或显式np.add/np.subtract的通用ufunc承诺。

带槽位的子类恢复属性时，按恢复开始时的条目处理。用户 setter 后来改动输入字典，不会使正在执行的恢复崩溃，也不会改变 Delta 的不可变字段和哈希。实际采用范围与验收记录见[项目采用记录](../AGENTS.md)。


## Pandas values and subclass operations

With pandas installed, Delta uses the actual Timestamp date and Timedelta duration. Calendar arithmetic keeps a representable Timestamp result, including years beyond the standard datetime range. A duration does not become zero merely because it exceeds the standard timedelta range. A requested output that cannot hold the result raises an overflow or range error.

A nonzero nanosecond in an ordinary Timestamp result is encoded in actual ns
storage: its displayed fraction, `value`, `asm8` and native comparisons agree.
This includes pandas2 coarse inputs. Only a proven inherited native replacement
uses the necessary compatibility carrier; custom replacement returns and errors
remain authoritative. Coarse wide dates with no nanosecond tail keep their unit.
A final nonzero tail must fit Timestamp's actual ns capacity; capacity is checked
after calendar changes, so a wide source can still be moved into a valid year.

```python
import pandas as pd
from rstimes import Delta

coarse = pd.Timestamp("1970-01-01").as_unit("us")
fine = coarse + Delta(nanoseconds=1)
assert fine.value == 1 and fine.unit == "ns"
assert fine == pd.Timestamp(1, unit="ns")
```

```python
import numpy as np
import pandas as pd
from rstimes import Delta

start = pd.Timestamp(np.datetime64("10000-01-02", "s"))
result = Delta(days=1) + start
assert (result.year, result.month, result.day) == (10000, 1, 3)

span = pd.Timedelta(np.timedelta64(1_000_000_000 * 86400, "s"))
assert (Delta() + span).days == 1_000_000_000
```

`to_timedelta(start)` always returns a standard `datetime.timedelta`. A pandas nanosecond remainder is kept until the final rounding to microseconds; exact half-microseconds round to even. The first call and later calls follow the same rule. Results outside the standard timedelta range raise `OverflowError`.

If a Delta subclass defines `__eq__` and inherits `__ne__`, inequality follows the opposite of that equality result. An explicit subclass `__ne__` remains authoritative. Direct calls preserve `NotImplemented`, and user comparison exceptions propagate. Copies preserve instance attributes, slots and reference cycles. Exceptions raised by your copy hooks or setters are propagated.


For supported interpreters, platforms, and upgrade instructions, see [the release notes](releases/v1.0.0.md).


## Current reconstruction rules

The [current adoption record](../AGENTS.md) identifies the installed implementation and its evidence. Standard pandas Timestamp anchors in `to_timedelta(start)` use elapsed instants and retain nanoseconds until one final nearest-microsecond rounding (ties to even); ordinary datetime anchors retain Python wall-clock subtraction for the same timezone object. Long spans may exceed pandas Timedelta storage if standard timedelta can hold them. Custom arithmetic remains in control.

NumPy may convert a scalar before a reflected expression dispatches. Consequently, `value + delta` can pass a different Python type from `delta.__radd__(value)`; direct method probes and expression results should not be confused.

`apply_many` keeps the item already taken before any preparation callback. Subsequent items follow the live input iterator positions. Default dictionary/slot saving remains supported; subclass state and whole-reduce hooks are respected without allowing extra state to overwrite the immutable Delta fields.


## Errors

See [Handling errors](错误处理使用说明.md) for the three domain error classes, standard Python exceptions, callback propagation, and batch positions.

## Optional dateutil integration

Install `rsTimes[dateutil]` to import or operate on actual relativedelta values.
`Delta.from_relativedelta()` reports `ImportError` with an installation hint when
python-dateutil is absent. Ordinary Delta, timedelta and date arithmetic do not
require it. Source fields, subclasses, callbacks and original exceptions retain
their established rules; `normalized()` is not called. Restart Python after
installing an integration into a running environment.
