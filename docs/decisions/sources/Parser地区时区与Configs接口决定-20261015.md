# Parser 地区时区与 Configs 接口：完整决定

日期：2026-10-15，Asia/Shanghai。状态：**方向已确认，仅规划，尚未实施**。

实施、预算与验收见[唯一计划](../tasks/plan.md)，状态只记[唯一台账](../tasks/todo.md)。当前实际采用版仍为 `0.1.0+parser.4 / rc02`。以下接口示例是拟实现能力。

## 1. 目标和实现原则

让 parse 识别提前注册的完整地区时区名，在最后使用标准库 ZoneInfo 生成结果；统一 Configs 编辑接口。可提前完成的检查放在配置阶段，让重复解析更快。

- 扫描、字段识别与日历计算使用 Rust 数据。Python 对象只出现在参数、配置编辑和最后构造结果的边界。
- Configs 不支持继承，查询方法只供 Rust 内部使用；未来 Rust Pydt 直接读取默认规则。
- 不修改 Delta 算法，不增加另一套时区库、别名体系、全地区扫描或通用缓存框架。
- 保护 README、已有修改、冻结参考、旧环境/产物和失败记录；不自动提交、推送或发布。

## 2. 统一接口命名

| 原接口 | 新接口 | 含义 |
| --- | --- | --- |
| add_* | add_* | 添加一个词条，已有词条更新规则不变 |
| remove_* | del_* | 删除一个词条，删除范围/返回值不变 |
| replace_* | set_* | 整体替换这一组规则，不是局部合并 |
| tz / add_tz / remove_tz / replace_tz | tzoffset / add_tzoffset / del_tzoffset / set_tzoffset | 固定时差；属性与set数值仍以秒计 |

适用组：jump、pertain、utc、tzoffset、month、weekday、hms、ampm，以及新增 tzone。旧方法名和 tz 属性直接移除，不保留转发别名。

- copy/pickle、from_parserinfo、clear_settings、reset_settings 等非词表编辑接口保留名称。
- 既有八组保持 lower/upper/title，不新增任意混合大小写识别。
- `set_*(None)` 恢复该组默认规则，空集合/字典清空该组；tzone 默认为空。
- clear_settings 清空九组；reset_settings 恢复既有默认词表并清空 tzone；日期排序标志保留。
- from_parserinfo 的固定偏移写入 tzoffset，不从缩写推断地区。
- 同步签名、错误提示、.pyi、英文 docstring、当前说明、demo、测试及现用工具；不修改冻结源码、历史报告或旧包。

```python
cfg = Configs()
cfg.add_month("harvest", 10)
cfg.del_month("harvest")
cfg.set_month({"harvest": 10})  # Replace the entire month table.
cfg.add_tzoffset("CST", hours=8)
cfg.set_tzoffset({"CST": 28800})
cfg.del_tzoffset("CST")
```

## 3. tzone：完整名称、提前加载

```python
cfg.add_tzone("Asia/Shanghai")
cfg.set_tzone({"Asia/Shanghai", "America/New_York"})
cfg.del_tzone("America/New_York")
```

- cfg.tzone 返回独立名称集合，修改返回集合不修改配置。
- 不增加 CN→Asia/Shanghai 映射。名称是否有效由 ZoneInfo 判断，完整 key 精确匹配，不转换大小写。
- add/set 时调用 ZoneInfo(key)，检查并保留对象。失败不提交部分配置。
- parse 复用对象，不再次构造 ZoneInfo、不调用 available_timezones、不扫描文件、不复制完整配置。
- Rust 内核只使用地区标识/索引，最后构造结果时取用已有 ZoneInfo。不能把地区提前简化成固定偏移。
- 默认 tzone 为空；无地区名的普通解析不因新增功能加载 ZoneInfo。

## 4. 输入、优先级和忽略规则

覆盖日期/日期时间之后的完整地区后缀，以及方括号后缀：

```python
parse("2024-01-02 12:30 Asia/Shanghai", cfg=cfg, ignoretz=False)
parse("2024-01-02T12:30[Asia/Shanghai]", cfg=cfg, ignoretz=False)
```

方括号是本包接受的形式，不宣称标准库 fromisoformat 也支持。名称不能被斜杠拆成日期；不扩展为任意位置的自然语言地区推断。

| 条件 | 结果 |
| --- | --- |
| ignoretz=True，仍为默认值 | 忽略地区和偏移，保留钟表时间，不检查地区可用性或夏令时 |
| ignoretz=False，地区已注册且可用 | 文本是该地区当地时间，结果使用 ZoneInfo |
| tzoffset/数值偏移和tzone都识别成功 | 直接采用tzone，不比较偏移、不用固定时差推断fold |
| 明确地区后缀未注册，需要保留时区 | 报错，提示先用 Configs.add_tzone(key)，不临时加载 |
| 地区已注册但恢复环境不可用，需要保留时区 | 报错，不退回固定偏移或无时区 |
| 普通未知文字/既有未知时区缩写 | 保持原宽松行为；strict也不要求全文识别 |

`2024-01-02 12:30 +09:00 Asia/Shanghai` 采用上海当地12:30、+08:00，不检查两者冲突。固定偏移自身的重复规则保留；多个地区同值接受，严格冲突报错，宽松后值覆盖。

## 5. default.fold 和夏令时

不增加独立 fold 参数。date default 仍补年月日；datetime及其子类 default 在地区时间需要选择/调整时还提供 fold，不继承时分秒、微秒和时区。datetime没有显式填写fold时，其0也算提供的选择。

无地区名的既有调用保持当前fold行为。唯一时间无需在两个时刻中选择，继续普通构造；缺失时间调整成唯一时间后fold为0。不要求所有地区解析都传datetime default。

| 当地时间 | strict=True | strict=False |
| --- | --- | --- |
| 正常唯一 | 正常返回 | 正常返回 |
| 出现两次 | 用datetime default.fold；没有则报错并提示两种传法 | 用datetime default.fold；没有则1 |
| 不存在 | 总是报错，提供fold也不放行 | 用datetime default.fold；没有则1，按官方Pydt方向调整 |

重复时间的错误必须解释 `default=datetime(..., fold=0)` 选择第一次，fold=1选择第二次。不存在时间的错误要说明当地钟表跳过该时间，不能误导成补fold即可通过严格模式。

已在冻结cytimes3.1.0的Pydt构造和tz_localize核实：

| 输入 | fold=0 | fold=1；Pydt默认1 |
| --- | --- | --- |
| New York，2024-03-10 02:30 | 01:30 −05:00 | 03:30 −04:00 |
| Lord Howe，2024-10-06 02:15 | 01:45 +10:30 | 02:45 +11:00 |

按真实时差跳变量平移，不固定一小时，不夹成跳变边界。New York重复时间2024-11-03 01:30，fold0为−04:00，fold1为−05:00。参考冻结utils.pxd的dt_normalize_tz及pydt.py的_new；只参考结果，不约束Rust实现流程。

## 6. 保存、复制和恢复warning

- 保存独立基本规则和地区名快照，不保存内部缓存引用、某天偏移或整份数据库。
- 新格式明确版本；当前parser.4已支持的合法状态仍可读，视为tzone为空。此前拒绝的legacy状态继续拒绝，不增加通用迁移器或旧API。
- 正常恢复重建Rust词表，按名称重新取得ZoneInfo。copy/deepcopy编辑独立，可共享不可变ZoneInfo对象，不重复加载。
- 因缺模块或缺地区数据，恢复可以成功，但发一次汇总RuntimeWarning，列出不可用地区和补齐环境后重新恢复的方式。
- 不可用名称保留在cfg.tzone及再保存状态中。普通解析正常；匹配该地区且ignoretz=False时报错，True时忽略。
- 坏格式、非法key、损坏数据或其他错误不改成warning。失败恢复不部分修改对象；warning被调用方升级为异常时同样如此。
- 只使用ZoneInfo，不自动安装或引入替代。系统数据库或已有tzdata能被ZoneInfo使用均属可用。
- 按名称恢复不冻结数据库版本，跨环境的地区规则可能不同。

## 7. 说明和既有能力保护

对外docstring用自然英文，面向调用者说明用途、参数、返回、错误和短例子，.pyi与实际一致；不引用内部源码解释API。内部Rust注释保留必要理由/安全说明，不无关重写。

dtclass调用顺序和异常保持，最终只调用一次用户构造函数；时区判断所需内置日期临时对象仅在最终构造阶段使用。strict默认False、短年份、星期、字段限制、配置整数/范围、未知词及独立复制，除本文批准部分外保持现状。

标准库依据：[ZoneInfo](https://docs.python.org/3.13/library/zoneinfo.html)、[fold](https://peps.python.org/pep-0495/)。本文件不是实施或验收证据。
