# Parser 与 Configs：已确认的行为修订决定

日期：2026-10-15，Asia/Shanghai。

**状态：以下行为决定已实施并验收，当前本地采用 `0.1.0+parser.4`／rc02。** 本文保留完整批准方向，最终证据与限制见[行为修订验收](Parser行为修订验收.md)。用户后续明确启动了本轮360有效分钟实施；计划见[当前执行方案](../tasks/plan.md)，时间与进度只记[唯一台账](../tasks/todo.md)。

## 1. 目标与参考版本

在 Rust 的 `Configs` 和 `parse()` 中，修正明确的输入误读，建立可预期的严格／非严格字段规则，让配置设置和复制更一致，同时保护现有正常解析、性能、安全和维护成本。

- 官方行为参考：冻结 `cytimes==3.1.0`，不自动升级或修改冻结资料。
- 本次实施起点：已采用 `rstimes==0.1.0+parser.3`／rc03。
- 起点 native SHA-256：`ea7cd32450e02abfc65e025c3a598b65bb0cbd1c0d060fe884539064eed2d5da`。
- 实际环境：`.local/configs-rust-internal-20261015/rc03-final-env`，普通 CPython 3.13.3、macOS arm64。
- 起点产物：`dist/parser-configs-internal-0.1.0+parser.3-rc03/`。
- 起点身份：[rc03-delivery-identity.json](../tasks/evidence/configs-rust-internal-20261015/continuation/rc03-delivery-identity.json)。

旧讨论[原文](Parser与Configs设计问题及改善建议-原文-20261015.md)保留为历史。若与本文不同，以本文和用户后续明确决定为准。特别是任意大小写匹配、未知内容严格拒绝、默认保留时区、独立参考年份参数等旧建议，均不能作为实施授权。

## 2. 公共接口

`Configs` 和 `parse` 仍是公开解析入口，名称不变。新增参数统一拼作 `strict`，**默认 `False`**，不增加 `strick` 别名。

目标签名：

```python
parse(
    dtstr,
    default=None,
    yearfirst=None,
    dayfirst=None,
    ignoretz=True,
    isoformat=True,
    cfg=None,
    dtclass=None,
    *,
    strict=False,
)
```

保留原有位置参数顺序；`strict` 只通过关键字传入。同步更新所有相关 `.pyi` 重载、英文 docstring、使用说明、示例和 demo。

**`strict` 的范围是字段有效性、重复字段冲突、星期一致性和短年份规则。它不要求完整识别全部文本，也不表示只接受 ISO。**

## 3. 修复不带秒的 ISO 时间误读时区

当前继承自原版的错误：

```python
parse("2024-05-07T15:30+08:00", ignoretz=False)
# 15:30:08，没有时区
```

目标：

```python
parse("2024-05-07T15:30+08:00", ignoretz=False)
# datetime(2024, 5, 7, 15, 30, 0, tzinfo=timezone(timedelta(hours=8)))

parse("2024-05-07T15:30+08:00", ignoretz=True)
# datetime(2024, 5, 7, 15, 30, 0)
```

- 小时、分钟、可选秒和时区分别识别，不能把偏移小时当秒。
- 没有秒时采用零秒；正、负偏移遵守相同规则。
- `ignoretz` 只决定是否丢弃偏移，不改变时分秒，不把钟面时间转换成 UTC。
- 完整秒、微秒、UTC、既有 ISO 形式继续保护；两条解析路径对同一支持输入应遵守同一日期含义。
- 此项不受 `strict` 控制。

## 4. 日期与时间字段：严格报错，非严格限制范围

| 情况 | `strict=True` | `strict=False` |
| --- | --- | --- |
| 文本明确写出的非法年月日 | 报错，说明字段 | 限制到合法范围 |
| 文本明确写出的非法时分秒 | 报错，说明字段 | 限制到合法范围 |
| 默认补全日期超过月底 | 截到月底 | 截到月底 |

非严格模式保留已识别的字段，将数值限制到最近合法边界，**不进位，不丢弃字段，不通过改作其他字段掩盖错误**。

| 字段 | 最终合法范围 |
| --- | --- |
| 年 | 1～9999 |
| 月 | 1～12 |
| 日 | 1～最终年月的实际月底 |
| 小时 | 0～23 |
| 分钟、秒 | 0～59 |

先确定字段角色、完成必要的世纪解释，再校验或限制；先确定最终年月，再处理日。范围规则适用于已有语法中被识别的字段，不为此新增任意日期格式或负数字段语法。真正的受检查整数溢出仍明确报错，不使用整数回绕，也不把无界整数偷偷截到正常值。

```python
# 以下均是新预期。
parse("2024-01-02 12:99", strict=False)     # 2024-01-02 12:59:00
parse("2024-01-02 25:30", strict=False)     # 2024-01-02 23:30:00
parse("2024-01-02 12:30:99", strict=False)  # 2024-01-02 12:30:59
parse("2024-02-30", strict=False)           # 2024-02-29 00:00:00
```

上述输入在严格模式报 `ParserFailedError`。错误应指出字段、输入值和合法范围，不能只给后续缺字段错误。

必须区分显式日和从 `default` 补入的日：

```python
parse("February 2024", default=date(2024, 1, 31), strict=True)
# 2024-02-29 00:00:00；输入没有明确写错日期
```

## 5. 重复字段和冲突

| 情况 | `strict=True` | `strict=False` |
| --- | --- | --- |
| 同一字段重复，最终值相同 | 接受 | 接受 |
| 同一字段重复，最终值不同 | 报错 | 按文本顺序由后值覆盖 |

```python
parse("2024-01-02 1h 1h", strict=True)   # 小时1，接受
parse("2024-01-02 1h 2h", strict=True)   # 小时冲突，报错
parse("2024-01-02 1h 2h", strict=False)  # 小时2
```

- 比较完成 AM/PM 等合理换算后的字段值，不能只比较原始数字。
- 区分文本重复赋值、默认补全、解析器内部计算，避免把一次字段的内部换算误判为重复输入。
- 非严格模式的后值也执行范围限制。
- 日期、时钟等不同入口采用同一赋值规则；星期和时区的重复规则按其实际字段含义检查，不以无关内部操作制造冲突。
- 严格冲突错误说明具体字段和冲突值。

## 6. 星期与明确日期

```python
parse("Mon 2024-01-02", strict=True)
# 报错：2024-01-02不是星期一

parse("Mon 2024-01-02", strict=False)
# 2024-01-01，保留原版按文本星期调整的行为
```

- 文本已确定具体日期时，严格模式校验星期；相符接受，冲突报错，不改写日期。
- ISO 周日期、年内日期等已确定的日期也适用。
- 缺少具体日期、需要星期配合 `default` 补全时，保留原有星期辅助能力。
- 不能把“默认值凑出的完整日期”一律当成“文本明确写出的完整日期”。

## 7. 未识别文字、未知时区：保留现状

用户已明确不采用“必须完整读懂全部输入”的旧建议。

- 未识别普通文字继续按当前方式处理，不因 `strict=True` 自动拒绝。
- 未识别时区名称继续按当前方式处理，包括 `ignoretz=False` 时没有已识别偏移而返回无时区结果的既有行为。
- 例如 `"2024-01-02 banana"`、`"2024-01-02 12:00:00 LCL"` 不因本轮新增严格模式而新增错误。
- 这不等于接受非法数字偏移：已识别字段的既有安全检查和配置时区范围校验继续执行。

用户文档必须准确说明上述范围，不能把 `strict=True` 宣传成未知内容检测或严格 ISO 模式。

## 8. 默认词表：只修已确认错误

将土耳其语六月 `haziran` 从5改为6；同步修正 `haziran`、`HAZIRAN`、`Haziran`。

```python
parse("14 haziran 2024")  # 2024-06-14
```

依据：Unicode CLDR 公历土耳其语数据中 `<month type="6">Haziran</month>`，见[官方数据](https://github.com/unicode-org/cldr/blob/main/common/main/tr.xml)。

此项独立预期为六月，不再以原版五月结果为正确答案。不扩大语言支持范围，不全面替换词表，不引入运行时 CLDR 依赖。

## 9. 大小写机制完整保留

全部八个 `add_*`：`jump`、`pertain`、`utc`、`tz`、`month`、`weekday`、`hms`、`ampm`，保持以下规则：

1. 词条先转小写，作为基本词条。
2. 设置阶段预先生成 `lower()`、`upper()`、`title()` 对应识别形式；形式相同不会成为多个不同基本词条。
3. 查询直接查预先保存的形式，不增加未命中后 casefold 或任意大小写转换。
4. 不额外添加 `capitalize()` 形式；`title()` 与 `capitalize()` 不完全相同。
5. 同一词表、同一小写基本词条再次添加，更新其值及对应识别形式。
6. 按现有小写基本词条规则检查跨词表冲突；`jump` 可与其他词表重叠。
7. 删除时统一找到小写基本词条，并删除其生成形式。
8. `cfg.month` 等属性展示基本词条的独立容器，不需要把三种形式都展示出来。
9. 添加成功返回 `True`，包括更新已有词，不承诺一定增加词条数量。

```python
cfg.add_month("oCt", 10)
# 识别 oct、OCT、Oct；不额外保存oCt。
```

用户可以添加新的词语别名，但现有接口不能用来保留任意混合大小写原文。这是明确选择，不再作为待修缺口。添加词条不等于新增任意整句解析模板。

## 10. Configs 数值和范围统一

- 月份、星期、HMS、AM/PM 等离散值要求整数，不能静默截断 `1.9` 或 `1.0` 等 float。
- 时区 hours、minutes、seconds 三个分量要求整数；需要半小时应写 `hours=5, minutes=30`。
- `add_*`、`replace_*`、恢复状态使用一致的类型、值域和词条冲突规则。
- 时区最终偏移满足 **`-86400 < seconds < 86400`**；正负24小时在配置阶段拒绝。
- 无法放入所支持整数范围的值仍抛明确溢出错误；可计算但时区总值越界用配置值错误。
- 失败不得部分改变原配置；保持当前设置的错误类别体系，不新增复杂异常层。
- 原有整数输入／整数子类支持按现有明确合同保留，不顺便增加字符串数值、任意 `__int__` 转换或浮点偏移扩展。
- Configs 校验不受 `parse(strict=False)` 放宽。

| 调用 | 新预期 |
| --- | --- |
| `add_month("alias", 1.9)` | 拒绝 |
| `replace_month({"alias": 1.9})` | 同样拒绝 |
| `add_tz("MYTZ", hours=5.5)` | 拒绝，指导使用整数分量 |
| `add_tz("MYTZ", hours=5, minutes=30)` | 接受，19800秒 |
| `add_tz("MYTZ", hours=24)` | 配置阶段拒绝 |
| `replace_tz({"MYTZ": 86400})` | 配置阶段拒绝 |

## 11. 两位年份：严格拒绝，非严格以 default.year 为参考

| 输入 | `strict=True` | `strict=False` |
| --- | --- | --- |
| 明确包含两位年份 | 报错，即使提供default | 有default则使用其year；没有则报错 |
| 明确包含完整年份 | 使用输入年份 | 使用输入年份 |
| 没有年份 | 可以从default补全 | 可以从default补全 |

两位年份沿用原来100年窗口的计算方式，参考改为 `default.year`：

```text
default.year - 50 ～ default.year + 49
```

```python
parse("01/01/70", strict=False, default=date(2000, 1, 1))  # 1970-01-01
parse("01/01/70", strict=False, default=date(2026, 1, 1))  # 2070-01-01
parse("01/01/75", strict=False, default=date(2026, 1, 1))  # 2075-01-01
parse("01/01/76", strict=False, default=date(2026, 1, 1))  # 1976-01-01
parse("01/01/70", strict=False)                          # 报错
parse("01/01/70", strict=True, default=date(2000, 1, 1))   # 报错
```

- `default` 可以是date、datetime及现有支持的日期子类；不新增其他对象的属性猜测。
- `yearfirst`、`dayfirst` 继续决定字段角色；`default.year` 只提供世纪解释参考，不能覆盖明确完整年份。
- 不再回退到当前系统年份，不把创建Configs时的年份偷偷缓存成参考。
- 不新增 `year_reference` 或独立世纪窗口参数；不要求用户同时配置两套参考。
- 输入需要补世纪的来源标记必须保留，不能仅以最终数值小于100判断；明确世纪与缺失年份补全不能混淆。

### 错误必须告诉用户怎么使用

使用 `ParserFailedError`，消息包含输入中的短年份、失败条件和解决方式。native英文示例：

```text
Two-digit year '70' is not allowed when strict=True. Use a four-digit year. To interpret a two-digit year, set strict=False and provide a date or datetime as default.
```

```text
Two-digit year '70' requires default when strict=False. Pass a date or datetime whose year defines the reference window, or use a four-digit year.
```

严格模式下只说“提供default”不能解决问题，非严格模式下只说“设置strict=False”也不能解决缺少default的问题。文档示例包含 `from datetime import date` 和完整调用；不要求错误字符串逐字符相同，但必要原因与指导必须齐全。

## 12. default 的原有用途与新用途

原有补全规则保留：

- 支持date、datetime及现有支持的日期子类，只补缺失年月日。
- 不继承default的时、分、秒、微秒、时区和fold；输入没有时钟字段时用零。
- 缺失日期补入后超过月底，可在两种strict模式下合理截取。

新增用途仅为：非严格模式遇到两位年份时，使用default.year解释世纪。

```python
fallback = datetime(2024, 1, 31, 18, 45, 59, 123456, tzinfo=timezone.utc)
parse("February 2024", default=fallback, strict=True)
# datetime(2024, 2, 29, 0, 0)，不继承时间或时区
```

## 13. 浅复制改为修改独立

```python
a = Configs()
b = copy.copy(a)
b.add_month("harvest", 10)
# b认识harvest；a不变。
```

- 添加、删除、替换、清空、重置对副本的修改都不影响原配置，反向也一样。
- 排序标志同样独立。
- 可共享只读Rust词表，首次修改时分离；不要求复制时立刻深拷贝全部词表。
- `deepcopy` 和新格式pickle往返继续独立，不增加新的公开复制函数。
- 这是主动修改原版浅复制共享行为，不能在报告中继续写“保留原浅复制共享”。

## 14. 继续保护的接口和安全边界

- `ignoretz=True` 继续默认；不因为strict改变默认时区策略。
- `isoformat=True` 仍表示优先ISO并可回退，不增加只允许ISO模式。
- `Configs` 继续不可继承，13项识别查询继续只供Rust内部使用；不恢复Python查询或旁路。
- 用户设置和显示边界可使用Python对象；普通解析内核、字段与查词使用Rust数据，最后构造Python结果。
- `dtclass`、datetime子类、既有自定义构造返回和错误传播按未批准改变的合同保护。
- `from_parserinfo()` 继续迁移词表和顺序标志，不承诺迁移子类全部解析逻辑。
- 当前独立版本快照、恢复重建Rust词表、完整校验后统一替换已实现，继续保护，不重复建设。
- 旧parser.2及更早Configs状态继续明确拒绝，不增加自动迁移器。
- 旧状态中新的无效配置不得绕过新校验；是否需要状态版本变化由实际格式变化决定，不无故改格式。
- 小数秒继续使用当前微秒规则，不增加纳秒解析体系。
- 不新增公开冻结配置类、全局解析结果缓存、并发框架或语言自动推断。
- 不修改Cython项目、冻结官方参考或Delta算法；Delta仍需作为整包保护检查。
- 不支持的平台不冒称已验收；本轮仅macOS arm64／普通CPython3.13。

## 15. 文档、实施与检索约定

- 面向调用者的docstring、错误和API示例使用清晰native英文，类似pandas的说明方式，说明参数、结果、边界和改法，不讲内部结构或引用内部源码。
- 内部注释按Rust skill说明必要原因、安全条件和生命周期，不重写无关已有注释。
- 开发原则：严格预算、快速开发、快速迭代；每个新增测试和额外步骤必须对应本文件中的实际要求和停止条件。
- 性能方案另见当前计划。本文确认行为，不把未实测收益写成验收通过。
- 查询“Parser官方行为修改”“strict规则”“两位年份/default规则”或“Configs修改决定”时，应首先读取本文；旧原文只作为历史背景。
- 本文后续修改须保留决定来源；用户新决定优先，不恢复已经否决或搁置的旧建议。
