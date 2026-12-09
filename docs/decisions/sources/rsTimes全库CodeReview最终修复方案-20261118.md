# rsTimes 全库 Code Review 最终修复方案

2026-11-18，上海。以本机采用的 `ProductReady-ICR/final01`（目录 `candidate01`）为基线。根与冻结源码各 137 个生产输入匹配，CP313 native 为 `0898e59dacb413c0cc3bc5a7be51cc5fb833ea475b8f8cd00d194afe8b4e75c5`。本稿是二审回审后的实施依据。43 个原发现和 2 个开发附项全部保留。**36 项有明确修法**，其中 30 项沿已一致边界、6 项按二审收敛后的修法。**7 项只保留候选资格，2 项维持现行行为**。每项的采用以未来实际验收为准。

[二审回审答复与证据](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md) · [二审意见](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审意见-20261118.md) · [原审查](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md) · [现行产品要求](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes现行产品要求与验收标准-20261118.md) · [项目断言与例外](/Users/jef/ResilioSync/code/rsTimes/AGENTS.md:228)

## 归并与实施顺序

共用实现和验证的条目放在同一板块，同一改动只做一次。每个编号仍有独立验收和结论，独立修复可以单独通过或回退。

| 板块 | 有明确修法 | 候选条件 | 维持现状 |
|---|---|---|---|
| [A 复制与恢复](#repair-a) | FR-001、FR-003、FR-004、FR-005、FR-014 | FR-016 | |
| [B 日期文本与周历](#repair-b) | FR-008、FR-009、FR-011、FR-012、FR-032 | FR-015 | |
| [C Configs 快照与测试](#repair-c) | FR-T01 | FR-010 | |
| [D 范围生成与 NumPy 日期](#repair-d) | FR-007、FR-018、FR-019、FR-020、FR-027、FR-T02 | | |
| [E Pldt 列准备](#repair-e) | FR-023、FR-025 | FR-024 | |
| [F 时区与时间输出](#repair-f) | FR-002、FR-026 | FR-021、FR-022、FR-029 | FR-017、FR-034 |
| [G 数值及日历运算](#repair-g) | FR-006、FR-013、FR-028、FR-030、FR-033 | | |
| [H 选择器和关键字错误](#repair-h) | FR-031、DR-001 | | |
| [I 公开类型和说明](#repair-i) | FR-035、FR-036、FR-037、FR-D02、FR-T04 | | |
| [J 示范和发布证据](#repair-j) | FR-D01、FR-T03、DR-002 | | |

1. **首批核心 FR-001、FR-008、FR-020。** 分别纠正复制、通用日期识别和范围单位。FR-003、FR-T01 可独立交付。FR-011、FR-027 可按本稿修订后的完整合同加入首批，分别保宽年／容量与 NumPy 首错／载体边界。推进一个小片无需等待其它小片。先使各自独立预期在原包能报红、在修复产物上通过，配同类正常对照。
2. **第二批和邻接整理。** FR-023／035／T02／DR-001 按本稿修法从诊断、声明、测试资格分别推进。FR-023 先于试验 FR-024，FR-T01 先于试验 FR-010。FR-031 与 DR-001 共验词条与长值。FR-T04 与 FR-035／036／037 共用安装包静态视图。FR-007 跟 FR-020 的范围回归，FR-019 跟 FR-027 的零行回归。FR-018 与 FR-T02 共用 NumPy 读值案例，分别验证历法计算与布局。FR-004／005、FR-014、FR-012 及 G 组按各自边界单独验，避免把可撤的精简和必要修错绑定。J 组单独按实际归档、选择器和真实发布检查验证。
3. **条件候选。** FR-010／015／016 以确有净简化且必要保护通过为采用前提。FR-021／022／024／029 分别证明同结果完整调用收益。可独立探索和停止，原正确性修复各有交付结论。FR-017／034 按现行边界验证。
4. **采用和公开资格。** 后续先定实施范围和产物资格，再按当前规则冻结有关测量。当前 76 项是既有同产物本机证据，公开 b3 的 94 项、两个历史 48 位置及其旧例外各有对象。公开发行用届时新版本的同源分发、安装、矩阵和性能合同证据。预算、授权及发布职责分别确认。 [C25.2](/Users/jef/ResilioSync/code/rsTimes/AGENTS.md:427) · [历史归属对照](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes独立CodeReview开发方复核-20261118.md:173)

<a id="repair-a"></a>

## A．复制与恢复

以 C13、C22 和 PLDT L01／L02 约束数据、标志、缓冲与业务状态。复制路径能复用同一稳定值，独立反序列化输入仍承担自己的验证。

### FR-001　Pldt 浅复制的日期与排序标志同源

**同意，P1 行为修复。** 实际 `[1,2,0]` 却标升序，极值错成 1／0 毫秒。深复制与 pickle 在所测交错中未出现错误极值，pickle 丢失原可保的标志。建议一起统一源读取，影响等级仍按各入口实测。

- **实施**　在 `_pldt_state.py::copy_value` 的 `NATIVE_COPY` 分支，先取得一个 `core = plain_series(value)`，后从 `core` 调 `_sorted`。把这对值一起交给既有 `_restore_copy`。`recipe` 也先绑定同一私有 core，再传给 `_pldt_core(core, _sorted(core))`。在读取真实 `__getstate__` 前固定具体日期核心，现有 reducer、回调与名字处理留在各自位置。升／降标志来自持有数据的实际壳，Rust 深复制与独立恢复继续执行已有的有效位及排序核验。浅复制保原缓冲共享与独立外壳，避免增加全调用锁、扫列或强制深复制。
- **验收**　普通 GIL 与 3.14t／3.15t 用真实 `append` 安排在读取前、取得 core 后和取标志前，追踪新方案实际读取点。分别运行 `copy.copy`、`__copy__`、`.copy()`、具名浅复制、深复制、pickle。由副本物理列表中过滤 null 的 Python 整数给出 min/max，实际日期列先聚合再投影，避免 Python 年域受 valid MIN 干扰。合法新或旧快照都应数据、极值与应保 flags 一致。用静止升／降序和边缘 null 反证“一律清标志”。保名字、真实子类 state 回调、深复制 memo 和各自 owner。保护普通公开浅复制。外部可写缓冲遵守 B05，自然调度频率未定。

[原审查 FR-001](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:58) · [开发实跑](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes独立CodeReview开发方复核-20261118.md:105) · [复制代码](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_pldt_state.py:129)

### FR-004　仅去掉内部重复的 name 判断

**同意，P3 结构简化。** 两个列类的四个调用点均已判断该次局部 `name is not None`。真实回调能修改来源名，却不能重绑这个局部参数。

- **实施**　在 `_pddt_state.py`、`_pldt_state.py` 各自的 `_named_result` 拆掉内层 `name is not None`，保持外层判断和业务结果自返检查。继续在回调后读取来源的真实名称，并沿各宿主原有 setter／原生 Series 改名。沿用两类不同的名字准入与外部返回类型，避免顺手共用一套公开名称规则。
- **验收**　显式 None、普通名字与空字符串，同名自返可用、异名自返拒绝、来源名在真实回调中变更、外部 name setter 抛原异常。复用 FR-001 的浅／深、memo、同类外壳检查；本条独立断言调用只发生一次。

[原审查 FR-004](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:82) · [Pddt 出口](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_pddt_state.py:116) · [Pldt 出口](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_pldt_state.py:167)

### FR-003　默认业务状态的槽名使用真实类型准入

**同意，P3 行为修复。** 伪装 `__class__` 的非 str 键能通过前置检查，字典部分先被改写，随后 `setattr` 才拒绝。

- **实施**　Pddt、Pldt 的默认 `apply` 在已经取得的私有 slots 快照上改用真实类型继承检查 `issubclass(type(key), str)`。先完成既有容器、内部字段和全部槽名验证，再更新业务 dict 和调用真实 setter。合法 str 子类照原方式交给 setter。自定义 `__setstate__` 继续走真实协议，业务 setter 抛错前已有的合法副作用沿现行合同保留。
- **验收**　真正字符串及其合法子类、整数键、伪装类型键、末尾才遇坏键、空 slots、dict 与 slots 同源、setter 自身抛错。非法槽键的反例必须证明业务 dict 未写，原接收者的日期与 owner 不变。与 FR-014 共用输入，但分别检查“先拒绝”和“只用同一批快照”。

[原审查 FR-003](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:73) · [Pddt 验证](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_pddt_state.py:57) · [Pldt 验证](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_pldt_state.py:60)

### FR-014　默认状态直接消费已私有化的槽位

**同意，P3 结构简化。** Pddt 已由 `_state_storage.snapshot` 产生稳定普通 dict，从同一份 slots 再构造列表没有独立职责。原审查另指出 Delta Rust 侧的同类现象，两个语言边界分开实施和验证。

- **实施**　Python 侧在已经验证并复制的 slots 上使用私有 `dict.items` 或空元组，先扫键、后保持原迭代序调用 setter。保输入端真实 dict 子类的内建存储快照。Pldt 已直接消费私有 items。Delta Rust 侧两份独立私有字典先核全部键，先发布业务字典，再消费未发布 slots。当前锁定 PyO3 0.29.3 的 `iter().next()` 在单次临界区取拥有引用，返回后进入 setter。以显式循环少一次 Vec，保真实回调前短临界区。依赖升级时重新核实该前提，避免把 setter 放进整段临界区的 fold／for_each。
- **验收**　真实 setter 改输入源映射、改已经发布的业务 dict、保共享可变引用及 memo、空槽、后槽键非法、外部异常传播。两种 t 验证没有借用或锁跨业务回调。FR-003 的全槽预检必须依旧早于首次写入。收益主张限于消除临时条目容器，正式采纳保护完整状态操作。

[原审查 FR-014](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:100) · [Python 快照](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_state_storage.py:12) · [Delta 私有 dict 恢复](/Users/jef/ResilioSync/code/rsTimes/rust/state.rs:331)

### FR-005　Pldt 核心状态的长度和小端读取

**同意，P3 结构简化。** 空载荷的预期掩码长度为零，有非空掩码时长度不等已经拒绝。

- **实施**　在 `_pldt_restore_core` 仅移除掩码检查中的 `count == 0` 重复项。用 `i64::from_le_bytes(*raw)` 读取已有 `&[u8; 8]`，保持 bytes 借用、行索引和位图优先级。保原 bytes 整除检查、精确掩码长度、未用位、排序、unit 和 zone 的验证。空掩码仍表示全有效。
- **验收**　空 bytes 加非空掩码仍失败，空／单行／多块、非法长度、多余位和标签组合报原首错；有效 i64 MIN 与 null 区分，负向小端数、排序提示校验及真实访问一致。作为 restore 的独立输入验证，与 FR-001 的浅复制保护共用控制。

[原审查 FR-005](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:90) · [恢复函数](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/state.rs:130)

### FR-016　Delta 固定 17 字段的规范性校验

**部分同意，P3 条件精简。** 同意 tuple／bytes 的同一组已解码字段在重建前后重复查范围，且范围文字有两个来源。保留 `__setstate__` 对现有值不可变的比较，也保留 Polars 算术接收独立 wire 时的完整检查。只为复用而增加一次值往返、`trusted` 标志或强制分配，会抵消本项价值。

- **实施范围**　把外层 marker、版本、长度、exact int／i64 解析与规范字段检查分开。候选先尝试由 Delta 值核的一次规范字段处理同时提供首个非法字段及范围信息，Python 状态出口映射成现有错误，重建直接使用已准备完整的 native 值。`__setstate__` 使用同源范围验证后直接比较已解码字段与当前 snapshot，随后才写业务 metadata。插件 wire 继续调用会检查自身新输入的入口。只有可做到在重建中少一次检查、且只校验的入口无额外构造或序列化时才合入；否则保留现实现及逐项注释。
- **验收**　bytes/tuple 均保持标记、版本、17 字段、绝对未设哨兵及合法零、错类型／整数溢出先于字段范围、双坏字段、禁止替换核心、两宿主真实算术入口及原错误。核一次规范检查实际发生，原 ICR 采用的 Delta copyreg、结果 setter、业务 getter、memo 和外部结果保持。
- **采用与停止**　只有新建值复用同一批已经完成规范校验的字段、类型／i64 首错及不可变核心／独立 wire 保持、必要保护通过才采用。只校验入口须构造 Delta、再 snapshot 或回转数组、字段错误顺序变化时停止。

[原审查 FR-016](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:111) · [当前状态解码](/Users/jef/ResilioSync/code/rsTimes/rust/state.rs:158) · [值核](/Users/jef/ResilioSync/code/rsTimes/rust/delta/value.rs:487) · [独立 wire](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/arithmetic.rs:27)

<a id="repair-b"></a>

## B．日期文本与周历

先保持 C12、C14、C15 的解析语义，按 P07.7／E05 修专用 ISO。通用 parser、专用严格 ISO、便利日历工厂共用低层日历计算，各自做已约定的字段校验。更新通用 `iso_time` 的返回值注释时，按实际续读位置说明，可独立于任何候选。

### FR-008　通用语法识别出的紧凑第 00 周

**同意，P2 行为修复。** `"2024, W001"` 配默认 1999-05-07 静默生成 2024-05-07。周角色已被认出，`00` 是非法周号。

- **实施**　只在 `rust/parser/scan.rs::iso_week` 已匹配周角色与词法长度的位置，使用已有原生数字判断，拒绝两位 `00` 或三位纯数字首两位为 `00` 的 token，沿用既有周号 Value 错误。检查放在“未知周数并消耗 token”分支之前。保 ISO 优先路、普通未知词、合法高值规则及默认补齐的原职责。
- **验收**　两个 strict、两个 isoformat、有与无可用 default。`"2024, W001"`、`"2024, W00-1"`、`"2024W001"`、零星期拒绝；合法 `W091` 按独立日历为 2024-02-26。验 parse_str、parse、parse_to_epoch、Pydt/Pddt/Pldt parse、真实 select／collect；Polars 保其自己的错误包装。保护普通文本和 ISO 快路成本。

[原审查 FR-008](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:203) · [本轮 8 出口真实结果](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-developer-20261118/week_zero-313.json) · [源入口](/Users/jef/ResilioSync/code/rsTimes/rust/parser/scan.rs:1208)

### FR-011　专用 ISO 按完整合法解释分流

**修订后定案，P2 行为修复。** 已证的缺口包括紧凑日期在第八码点后用 `-`，以及使用数字分隔、在钟表后出现负偏移。P07.7／E05／PR-013 支持单码点分隔，保已有紧凑日历、周历、年内日、零年和宽年份。有效宽年优先，无效宽年语法或字段不盖过另一合法解。

- **实施**　局部整理 `iso_factory::read_native` 的“选年份宽度”和“消费该宽度下完整日期、钟表及偏移”两个职责。普通输入保一条路。仅在起首数字后的负号与已支持的紧凑日期及时间切分竞争时，先验现有宽年解释的完整语法和字段。如得到内部 `Invalid` 且另一解释完整合法，即取后者。内层 `Overflow`、真实业务异常及已选解释的目标时区／unit／最终容量分别向外传递。不调另一公开工厂，不引入通用 Parser 回退或全输入双扫。
- **确认结果**　`20000229-11:05` 为 951822300000 ms；`20000229-13-00` 为 951829200000 ms；数字分隔 `20000229011-02:30` 为 951831000000 ms，正偏移对照 `20000229011+02:30` 为 951813000000 ms。 `20000229-01-02` 双解保宽年，Pddt s 为 631084099449600，Pldt ms 为 631084099449600000，显式 ns 溢出。 `20000229011-01-02` 保宽年 631146204721987200 s，显式 ms 溢出。 `20000230-01-02` 只有宽年合法。 `20000229-25-00` 两解非法。
- **年内日**　`2000060-13:00` 与现有 `2000060T13:00`、`2000-060-13:00` 是已确认列端扩展的同义写法，得到 2000 年第 60 日 13:00，即 951829200000 ms。 `2000060-01-02` 仍取当前合法宽年 63053630323200 s。平年 `2001366-13:00` 拒绝。保项目年内日日期形状和原分隔规则，Pydt 成熟同名入口及通用 Parser 不需要新语法。反转合法双解优先级是另一个产品决定。
- **验收**　宽年用延伸公历算独立物理值，标准年用独立整数时钟和偏移。验上面各例，另验无尾/有 Z、紧凑时钟、ns、非法字段和垃圾尾、零／宽年及容量不重试。两类列的标量、集合、Series、真实 select／collect 分别验刻度、dtype、name、null 和原错误包装。Python 码点分隔与 Polars UTF-8 域分开，普通日期和已有宽年热路做必要保护。

[原审查 FR-011](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:237) · [修订依据](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md) · [P07.7](/Users/jef/ResilioSync/code/rsTimes/docs/Pddt重写最终讨论决定-20261026.md:430) · [E05](/Users/jef/ResilioSync/code/rsTimes/docs/PLDT与Delta纳秒升级最终讨论决定-20261030.md:1975) · [PR-013](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes-ProductReady最终讨论决定-20261113.md:220) · [共享读取器](/Users/jef/ResilioSync/code/rsTimes/rust/parser/iso_factory.rs:98)

### FR-015　严格周历复用已计算的年界

**同意，P3 精简候选。** 两个严格解析入口计算 Jan 1 和合法周数，再进共享 `iso_ordinal` 重算。三种便利工厂的高位夹取仍有独立意义。等 FR-008／011 的行为稳定后，在相同日期回归上单独验证本项。

- **实施**　复用 `calendar.rs` 的公历读法，提取一次得到年初位置和当年 52／53 周的纯整数步骤。严格 ISO 与格式化读取维持先拒不合法周／星期及原错误，再消费已准备年初位置计算周一与 ordinal；便利入口自己决定夹高位。选直接组合现有函数的最小写法，重要处用 checked 运算；避免引入新的公开枚举、给不同入口加模式参数或将可能的容量错误提前到原字段首错前。若实际实现只多一层转发，则保留现有实现。
- **验收**　2020-W53-7 跨到 2021 年，52 周年错误的第 53 周、0 值、高位和星期越界，`strptime` 缺配套 weekday 的首错，宽年容量、便利工厂夹取，并用独立公历验两个严格入口。性能只作为改法的保护，源码看似更短不能证明提速。
- **采用与停止**　只在严格日期入口消除一次年界计算且不增加调度概念时采用。保便利夹取及字段先于后续容量故障。若只能加转发／模式参数、改变缺 weekday 等首错或保护未过，则停止。与 FR-008／011 共用日期验收，独立判定。

[原审查 FR-015](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:247) · [共享周历](/Users/jef/ResilioSync/code/rsTimes/rust/calendar.rs:146) · [格式化读取](/Users/jef/ResilioSync/code/rsTimes/rust/parser/formatted.rs:567)

### FR-012　Pddt 便利日历工厂保整列预检

**同意，P3 结构简化。** 上游已用同一不可变 `PyRef<Integers>` 检查实有的第二、第三参数低位。

- **实施**　在 `_pddt_calendar` 保长度、单位、整列低位检查次序。逐行以已有 `Option` 跳过缺失首分量，将“缺少参数”继续取默认 1，将“列中的 null”继续输出缺失，去掉低位条件和已被前面的 continue 排除的首分量缺失错误。继续由最后变换检查高位夹取和真实输出容量。
- **验收**　`Pddt.fromisocalendar([],0,1)` 报错、全缺失年份配非法周、不同参数同时非法按旧首错、缺省与 null 的实际结果、标量／列广播、保量化输出与负序数。

[原审查 FR-012](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:329) · [同一参数上的预检与循环](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/dates.rs:230)

### FR-032　Parser 的 default 只走一次特殊年份分派

**同意，P3 结构简化。** 普通日期已直接返回，进入冷路的原生 date 已知是要核查实际年份的对象。另有同值 PyFloat 检查重复。

- **实施**　保 `prepare_default` 的快速真实日期判断及当前冷路签名边界，删除 `prepare_other_default` 中已证为真的特殊年份分流。冷路仍拒真实 pandas NaT，保宽 Timestamp 真实取值和最终 i32 界。前面的实际浮点路径返回后，从后续 str／int 分支移除已排除的 PyFloat 条件。保 BOOL 拒绝、实际用到 default 的时点以及文本/数值各自转换，避免新增一次 Python 取属性。
- **验收**　用 1970、1972、1、普通年份真实日期和合法子类、带宽年的 Timestamp、NaT、整数/浮点/文本默认、严格与非严格。未用到 default 的原生输入仍保持旧路径。可与 FR-008 共用不给／给 default 的对照，分别断言默认日期字段与错误周号。

[原审查 FR-032](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:255) · [准备调用](/Users/jef/ResilioSync/code/rsTimes/rust/parser.rs:803)

### FR-009　真实 str 文本视图的返回类型

**同意，P3 结构简化。** 已取得实际 `Bound<PyString>` 后，构造器只借 CPython 存储并返回 Ok。

- **实施**　令私有 `TextView::new` 返回 Self，逐一调整现有 13 个调用点，只去掉这次构造的 `?`。保持真实字符串 cast、视图 owner 生命周期、读取范围与所有真正可失败的字符转换。保 Python 码点和 Polars UTF-8 的独立入口，避免新增未经检查的访问。
- **验收**　完整编译受影响 calls，按原语义复跑解析、数字文本、词表、专用 ISO、格式两类视图。验宽字符、真实字符串子类存储及非法入口。无候选速度结论。

[原审查 FR-009](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:213) · [私有构造](/Users/jef/ResilioSync/code/rsTimes/rust/parser/text.rs:143)

<a id="repair-c"></a>

## C．Configs 快照与测试

先改观察值，成功编辑正控可发现任何误删。Configs 的词表、显示缓存和 Expr 均以 C15 与实际 Arc 所有权为准。

### FR-T01　回归断言观察真正的 Configs 状态

**同意，P2 测试修正。** 三处使用默认 `object.__getstate__`，合法修改月份表前后都是 None。当前三个失败负控实际保留了词表，问题在验收方式。

- **实施**　将 `tests/parser/test_product_ready_configs.py` 三处前后观察改成现有 `cfg.__reduce__()[2]` 的完整状态，优先复用邻近测试已有的提取方式。保版本、旗标、八张词表和地区集合，保实测首错及真实外部迭代异常的对象身份和次数。无需增加产品状态方法。
- **验收**　一个合法月份替换应实际改变观察值。三种已知失败前后状态相等，首个无效词表优先、错误对象身份和迭代次数正确；在适用普通及 t 环境用真实 Configs 运行。这是 FR-010 的观察前置。

[原审查 FR-T01](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:454) · [测试位置](/Users/jef/ResilioSync/code/rsTimes/tests/parser/test_product_ready_configs.py:21) · [实跑对照](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-developer-20261118/config_state_oracle-313.stdout)

### FR-010　显示与序列化借保存下来的词表

**部分同意，P3 精简候选。** 同意冷显示和序列化复制所有词条再生成 Python 容器存在结构重复。写入重建需保自己的条目所有权，借用旧 Arc 更久也可能改变写时复制成本。只比较候选实际涉及的调用，保留显示缓存与 Expr 快照各自的有效性。

- **实施范围**　将 `Owner::base_entries` 的只读消费改为按 `base_order` 访问借来的条目。`display` 冷路持已捕获的 owner 构造独立 Python 输出，缓存命中与 owner 身份证据保持。`snapshot_state` 在同一短借用取得八个 owner、旗标和地区，解除借用后构造 Python 容器。修改命名空间的路径确需独立条目时只在该内部路径收集。保词长索引、顺序、旧 Expr 和编辑后活对象的区分，保释放锁后析构及回调后的独立复核。
- **验收**　FR-T01 的敏感性、所有词表读回、冷热 cache 两次输出可独立编辑、跨线程合法编辑的 owner 持有、状态恢复／pickle、早已构造的 Expr 仍用旧词表。测完整冷显示、热显示、reduce 和相关编辑。候选只在确减物化、必要保护通过且复杂度下降时采用。
- **采用与停止**　冷显示和 reduce 可分别采用。用 FR-T01 的敏感性先证同批快照，确实减少 Token／条目物化且必要冷热、写入、旧 Expr、pickle 和 t 保护达标。只移动复制、暴露可写别名或因延长 Arc 持有导致编辑保护失败，则停止相应出口。

[原审查 FR-010](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:224) · [显示](/Users/jef/ResilioSync/code/rsTimes/rust/parser/config.rs:1037) · [序列化快照](/Users/jef/ResilioSync/code/rsTimes/rust/parser/config.rs:1167)


<a id="repair-d"></a>

## D．范围生成与 NumPy 日期

范围单位在需要它的第一处确定，实际输出仍做无损和容量检查。NumPy 侧的共同验证区分日期与时长、真实 dtype 与缺失哨兵、普通与自由线程 ABI。

### FR-020　工作日频率的隐式输出单位

**同意，P2 行为修复。** 纯 date 或 NumPy s 端点遇到带 `+1µs` 的 BusinessDay 时，应从频率推得 us。2024-01-01 起两期的物理微秒为 1704067200000000、1704153600000001。当前隐式使用 s，随后被末端无损检查拒绝。

- **实施**　让 Pddt 的私有 `prepare_endpoints` 接受本次频率要求的最小 `Unit`。原生路线在进入端点准备前用既有 `Plan::required_unit()`，成熟外部路线无原生计划时保持 Second 下限。`requested.unwrap_or(reader.unit.max(频率下限))` 在使用 `selected_unit` 解释端点前完成，随后去掉 `max(plan.precision)` 补算。显式 unit 继续优先。文本和裸数字 Reader 的输入刻度保持原规则，隐式选出的单位只是输出下限。保原生与成熟日历分流，以及生成器的最终无损检验。
- **验收**　纯 date 和 NumPy s，BusinessDay 微秒、CustomBusinessDay 毫秒，零／正／负偏移、假日、start 与 end、periods 0／1／2、normalize、端点 DST、显式 s 拒绝、显式 us／ns 保标签。用公历与整数刻度验 dtype、点数、name 和合法 freq，对原生与成熟代表调用分别保护。

[原审查 FR-020](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:307) · [端点阶段](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/range.rs:332) · [频率规则](/Users/jef/ResilioSync/code/rsTimes/rust/range_calendar.rs:359) · [实跑反例](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-developer-20261118/range_unit-313.json)

### FR-007　范围的参数个数由两个入口检查

**同意，P3 结构简化。** 仅在生成器的实际生产调用者已经验证 arity 时，删重复的检查。宜在 FR-020 的私有端点调整通过后实施。

- **实施**　保 Pddt 与 Pldt 的首次 `arity` 时点和原 Option presence，删 `range_generate::generate` 对同一组布尔的再数，说明私有前提。`usize→i64` 成功后直接减 1，最低 −1，容量错误留在转换。端点、频率、容量、有效位、DST 保各自已定验证。实施前再次确认生成器的全部实际调用者及独立测试。
- **验收**　两个宿主的合法组合、频率省略、缺端点、全传、叠加其它错误的原首错、periods 0／1 与过大值。复用 FR-020 的刻度和类型回归，另验成熟委托与原生路径的实参拒绝规则。

[原审查 FR-007](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:143) · [生成器](/Users/jef/ResilioSync/code/rsTimes/rust/range_generate.rs:32) · [Pddt](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/range.rs:516) · [Pldt](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/range.rs:349)

### FR-027　按载体保 NumPy 日期的来源单位与首错

**修订后定案，P2 行为修复。** 仅修 Pddt 命名 `fromdatetime64` 对象和标量链。严格区分已有 dtype 的缺失、generic 对象 NaT 与原生 generic ndarray。P05.1 与 P07.4 约束来源单位、倍率及输出保真。

- **实施**　公开 `_unit`、提供的 `_size` 是否有效、策略和时区仍在现有时点。进入真实 NumPy 标量分流时，仅一次取 source 原始 `ticks/code/multiplier`，沿原分类点验来源元数据及 `scalar_unit(code)`，之后判是否缺 size，最后解释 NaT 或解码有效值。提前读取 native 字段和最后换算分开。保原角色及非 NumPy 的缺失/标量识别时点。合法 size=0 仍验证标量。把已验证的来源单位合入 Rows，真实 MIN 走 NumPy 缺失，有效值继续复用 checked `native_datetime_ticks`。集合逐项准备一次，失败保 `dt64[i]` 或真实读取异常。显式结果 unit、Pddt s 默认、Pldt ms 下限、两生态有效位分别保持。
- **首错验收**　ps-NaT 无 size 或 size=0 先报来源单位。ns-NaT 无 size 报缺 size。传坏公开 unit 或 size=-1／True 的现有公开校验先执行。列表中的 ps-NaT 报实际 `dt64[0]`，不先拿后项或重走迭代器。通过了前置条件才读取有效时间含义，保持真实溢出与原来的打包边界。
- **值和 dtype 验收**　`[np.datetime64("NaT")]` 仍为 s＋NaT；原生 generic ndarray 空／全 NaT 仍拒绝。一切合法 typed 空 ns 或全缺失 `3ns` 保 ns。 `np.datetime64(2,"3ns")` 在标量、对象与原生 typed 路线保 6 ns。 `[datetime64(2,"s"),datetime64("NaT","3ns")]` 及换序的隐式输出为 ns，保 2000000000 和 NaT，不乘哨兵。覆盖 size 0／1／多行、对象 ndarray、单遍迭代器、时区、名称、无 dtype 缺失。带细 dtype 的 NaT 可以显式输出 s；6ns 有效值显式输出 us 仍因精度不足拒绝。普通构造／parse 及 Pldt 已正确的控制继续通过。保护有效标量和原生数组完整调用。

[原审查 FR-027](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:319) · [修订依据](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md) · [P05.1](/Users/jef/ResilioSync/code/rsTimes/docs/Pddt重写最终讨论决定-20261026.md:211) · [P07.4](/Users/jef/ResilioSync/code/rsTimes/docs/Pddt重写最终讨论决定-20261026.md:377) · [准备与 buffer 准入](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/dates.rs:41) · [标量映射](/Users/jef/ResilioSync/code/rsTimes/rust/date_input.rs:214)

### FR-019　标量生成零行后省去重复清空

**同意，P3 结构简化。** 两处 `resize(0, ...)` 已经得到零行。与 FR-027 在 `dates.rs` 共用标量回归。

- **实施**　删 `rust/pddt/dates.rs`、`formatted.rs` 中两次 resize 后的零长 clear 块。保一次真实解析、提取 `empty_zone` 与精度元数据再 resize。决定是否 push 的其它数值工厂条件和掩码校验继续各自执行。
- **验收**　合法、非法、带区、有来源 ns、全缺失的 size 0／1／3，空输出保元数据，非法标量在 size=0 仍报原首错。原生缓冲和迭代路径结果一致。

[原审查 FR-019](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:338) · [日期工厂](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/dates.rs:82) · [格式工厂](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/formatted.rs:65)

### FR-018　NumPy Y/M 的窄微秒投影复用公历日序

**同意，P3 结构简化。** `datetime64[Y/M]` 的窄投影维护了第二套公历公式。`np.datetime64(-1,"M")` 应为 1969 年 12 月月初。

- **实施**　`convert_narrow` 的日期 Y／M 分支保 Euclidean 年月分解与 checked 年份偏移，使用 `checked_ordinal(year, month, 1)`；错误映射回原容量出口。减纪元再 checked 转为微秒。输入月已证 1–12，日恒为 1。保宽 i128 出口与 datetime64 的 NaT。相同单位的 timedelta64 继续使用其既定平均时长。
- **验收**　负月、闰年、倍率、NaT、目标微秒极限附近的月初及 Pydt 最终年份限制。保 parse 的合法宽输出及首错。用同 ABI 的 NumPy 环境验证 FR-T02 与本项，保护完整公开普通月／年标量调用。

[原审查 FR-018](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:163) · [窄路径](/Users/jef/ResilioSync/code/rsTimes/rust/numpy_scalar.rs:676) · [公历计算](/Users/jef/ResilioSync/code/rsTimes/rust/calendar.rs:83)

### FR-T02　从真实生产结构核对各 ABI 内外字段布局

**修订后定案，P2 测试与安全说明。** 原单测的绝对常量只匹配普通头。合法的 t 运行读取有独立正控。真正能防内层互换的验收要读取 `Metadata.unit` 和 `Metadata.multiplier` 的**实际命名字段偏移**。

- **实施**　从适配目标 PyO3 头得到外部预期。Rust 测试使用实际生产 `Scalar`／`Metadata`，报告总大小、对齐、外层字段偏移、tick 宽度，以及两命名字段的相对位置、宽度及对齐。对照同 ABI、架构和 NumPy 的独立 C 公共头。日期／时长各查 `obval`／`obmeta`，按 `unit ↔ base`、`multiplier ↔ num` 对应，不用复制的 Rust 结构替代。留实际头路径、解释器、目标 cfg 与 basicsize 回执。更新 ABI 适用域和两种读取的附着／引用／不可变存储说明。保真实类型门禁及生产布局。
- **验收**　本机四普通及二 t 逐 ABI 实取两侧值。当前六 ABI 的 C base@0、num@4、宽 4，普通 obval/obmeta 为 16/24，t 为 32/40。交换一份**布局测试记录**的 named unit 与 multiplier 偏移，总大小和外层仍一致，内层比较须明确拒绝两项。真实日期 raw 2×3ms 为 6ms，真实时长 −2×3ms 为 −6000µs 日期偏移，正负／NaT 各有控制。数值正控和布局证据分开验。全量 Rust 远端范围按实际实施授权。

[原审查 FR-T02](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:464) · [修订依据](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md) · [真实结构](/Users/jef/ResilioSync/code/rsTimes/rust/numpy_scalar.rs:123) · [当前单测](/Users/jef/ResilioSync/code/rsTimes/rust/numpy_scalar.rs:820) · [六套独立 C 头](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/repair-plan-independent-review-20261118/headers.json)

<a id="repair-e"></a>

## E．Pldt 列准备

FR-023、FR-024 同走 eager 分量准备。先保正确的错误角色和旧验证时点，再尝试用同一份已准备列减少物化。Expr worker 继续验证收到的独立输入。

### FR-023　使用 eager、schema 与 worker 各自掌握的参数和位置

**修订后定案，P2 诊断修复。** 原生 Float／String 的坏值有已知索引，角色却可能丢失。宽整数超界缺索引，已有低位扫描也丢了能可靠取得的位置。保持 eager 类别和 Polars 执行边界包装。

- **实施**　eager `_integer_operand` 将已有 entry／parameter 传给私有 `_pldt_integer_column`，同步 native .pyi；Expr 的非 Expr literal 使用同样的准备。schema 由 operation／分量序号得到真正角色，Boolean 等不支持 dtype 只给名称，mask 独立提示 ambiguous。实际 `calculate` 消费插件输入时，沿原 `values` 检查给已知项补同一角色。对确属宽整型数值超界，优先在已有出值循环做 checked 转换当场定位；只有能证明同一稳定值且明确失败原因才用失败后定位。其它 cast、schema 或整体形状未知哪个元素失败时无需索引。
- **保首错**　在现有 `length` 后的低位预检完成定位。对列在滤掉 null **之前**用 `position` 或 enumerate 取首个 `Some(v<1)` 的原索引。对无来源行的逻辑标量只给参数名。即使 size=0 或其他分量缺失也验低位。先按既有分量顺序，再在单个分量内取首坏项。外部迭代器的推进次数／首错、实际异常身份和历史 notes 保留。可信的 worker 索引是该批位置。
- **验收**　Boolean `weekday` 在真实 `collect_schema` 拒绝且无伪造行号。 `[null,1.5]` 的 eager TypeError 与 worker 错误定位 weekday 的 1。 `UInt64([null,2**63,2**63+1])` 定位首个超界 1，eager 保 OverflowError。 `[1,0,-1]` 及 `[null,0,-1]` 均得 weekday[1]／batch item 1。叠加形状错、多个角色错、广播标量在空输出时坏、同名列、前参失败不读后参、真实 select／collect 及相邻正常。定位由现成检查取得，成功路径避免为错误多扫一次。FR-024 后置。

[原审查 FR-023](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:368) · [修订依据](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md) · [角色接线](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:910) · [schema 和实际检查](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/calendar.rs:61) · [原低位扫描](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/calendar.rs:167) · [E19](/Users/jef/ResilioSync/code/rsTimes/docs/全库错误处理重构讨论决定-20261022.md:157) · [PLDT N03.3](/Users/jef/ResilioSync/code/rsTimes/docs/PLDT与Delta纳秒升级最终讨论决定-20261030.md:3955)

### FR-024　已验证的 Int64 列只准备一次

**部分同意，P2 性能候选。** 同意 eager 原生列出现 Series→Vec→Series→Vec。后一个真实 iterator 可修改原年份列，早期验证和取得稳定值仍有职责。独立插件也须验证新的输入。

- **实施范围**　FR-023 之后优先让 eager 的最终消费者直接用本调用已经取得的独立整数值，减少后续 Vec→Series→Vec 中转。先选局部入口，例如单分量 eager，核在取值与消费之间的回调及别名。宽整数／其它 dtype 的早期验证、快照和首错保持。exact Int64、单块、`plain_series`、外部只读视图只能说明表面形状，不证明其它别名不可写。无隔离证明的 eager 来源继续走现有准备。Expr 非 Expr literal 在创建时保有原值快照，真实 worker 验独立输入。
- **验收**　FR-023 的错误角色与首错不变。真实后续迭代把源年份从 2020/2021 改到 2030/2030，输出仍为 2020-02-29／2021-03-01；创建 Expr 时用 2020／2021 与 literal [60,61]，建好后有序改为 [1,1]，collect 仍为 2020-02-29／2021-03-02。测多块、null、空、广播、名称、子类及可写别名。收益按 class／Series 的整个原生工厂调用确认，并保护短列、错误边界与实际 collect。
- **采用与停止**　在 FR-023 之后，以两处有序改源反例通过、同一 owner/值所有权已证明、无新增多列扫描、完整调用有可靠净收益为采用条件。精确 dtype 或私有壳无隔离证明、早期错误被延后、literal 或独立 worker 合同退化、相同结果收益未证，停止。

[原审查 FR-024](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:420) · [当前准备](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:877) · [真实后续改源证据](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-developer-20261118/column-controls-313.stdout)

### FR-025　pandas 日期数组沿已准备列名直接输出

**同意，P3 结构简化。** 这里已经准备 `selected_name`、创建具名真实 carrier，native 日期路径沿用它。

- **实施**　只去 pandas DatetimeArray 分支末尾再次 `_name` 和 `rename`。先确认该处实际调用的所有 `_pldt_native` 日期子分支确实使用同一 carrier name。保真实读取时点、显式空名、合法 str 子类存储。其它 Arrow、独立 NumPy、业务结果和 FR-004 的回调后改名保持各自处理。
- **验收**　来源名、None、空串、新名、真实名称子类，带区、无区、显式 UTC 目标、空／有值、合法日期单位和缺失。用各适用 pandas 版本证明只准备一次且输出正确。必要性能保护合格时可持平采用。

[原审查 FR-025](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:430) · [pandas 构造支路](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:225)


<a id="repair-f"></a>

## F．时区与时间输出

来源解释、目标资格、DST 推断与格式输出各保真实职责。标准固定时区、业务时区和原生地区规则分开验证。FR-026／029 共用输出场景，性能结果按各项单独判断。

### FR-002　真实 str 子类失败保留库错误归属

**同意，P3 诊断修复。** 同一个非法地区名，普通 str 进入库错误 args，真实子类被误标为外部异常。

- **实施**　在 `resolve_timezone` 的真实 str 子类分支继续经 `named_timezone` 从基类存储读取，只删此次额外的 `_external_error` 标记。保现有 exact str 和合法 ZoneInfo 快路。真实外部 tzinfo／成熟第三方方法仍保原异常关系。
- **验收**　相同非法与合法名在已复验的五个入口，覆盖普通 str、被动或展示覆盖的真实子类与 `np.str_`。核真实参数、原 cause、库错误归属及未执行展示 hook。另核实际外部时区回调的异常身份、既有 notes 和副作用。

[原审查 FR-002](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:267) · [时区解析](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_localization.py:68)

### FR-017　多层时区子类重新绑定原描述符

**部分同意，P3 支持域待定。** 确认保守拒绝。现行合同明确直接被动命名子类可用、真实不可编码目标拒绝，对中间类覆写后又绑定回标准描述符尚无明确承诺。若干时刻的 offset 恰好相同也无法证明规则等价。本轮方案维持现状。Pldt 原生目标继续拒绝 from_file、真实有效业务覆写及该类多层重绑，直接被动命名与普通 named/no_cache 照旧。真实 aware 来源解释和 Pddt 合法时区行为各守原协议。

- **可选方案**　若批准接受此类型，在时区可靠命名资格中为每个相关方法按实际 MRO 取首个有效定义，要求解析到标准描述符，同时核实例遮蔽、真实 named 来源及已有回调准入。`from_file`、仍有有效覆写和不能可靠编码的对象继续拒绝。只修改命名时区边界，复制等用途的共享祖先检查按自身合同。
- **验收**　现阶段用恢复描述符拒绝、直接被动子类成功和真实业务覆写拒绝保护当前边界。若未来扩大，成对测重新绑定、仍有活覆写、`__getattribute__`、实例遮蔽、file／named、空／非空及真实原异常，覆盖两个 t。

[原审查 FR-017](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:277) · [批准 PR-027](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes-ProductReady最终讨论决定-20261113.md:368) · [资格代码](/Users/jef/ResilioSync/code/rsTimes/rust/host_zone.rs:177)

### FR-021　Pddt 多标准固定偏移的重复匹配

**部分同意，P2 性能候选。** 多个合法固定偏移的列确实反复扫描已有身份与等价组。影响取决于来源多样性。当前证据不足以把所有 aware 对象合并或建立通用缓存。

- **实施范围**　先试普通构造的局部写入路径，仅当目标明确、当前行已解出真实绝对时刻且来源确为内置标准固定偏移时，复用已准备刻度、unit 和 `instant`，省略输出不会消费的来源等价分组。检查实际 `finalize` 下游对该行时区索引的消费者，保目标、有效位和策略参数长度。无目标的冲突与首次代表对象、等偏移不同名、已知源缺失、真正业务时区、需要本地化或保钟表的工厂仍按原规则。若这条改法要求跨层模式、多处额外分类或常见路径增长，保留当前实现。
- **验收**　同一批 UTC 时刻分别只有一种、两种、许多种精确偏移，显式目标得到同刻度。保无目标混区、同 offset 合并、混合 naive/aware、named／file、真实外部回调、null、精度和首错。端到端比较多偏移同输入同结果，逐项保护常用单区／两区及短列；消费条件或可靠收益未过则不合入。
- **采用与停止**　只有普通构造的显式目标及标准固定源已经提供真实 instant，且生命周期、真实回调和下游对时区代表的职责都相同，才做同等公开 1／2／多源候选比较。仍需来源代表、产生新的同步或广泛模式成本、短列保护不过或多偏移无可靠净收益，停止。

[原审查 FR-021](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:346) · [入组](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/common.rs:96) · [输出消费者](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/common.rs:264) · [复核控制](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-developer-20261118/column-controls-313.stdout)

### FR-022　无待本地化行时省 DST 推断缓冲

**部分同意，降 P3 条件优化。** 全缺失或 aware＋null 会误触发整列 pending 分配，当前结果正确。原有 raise／infer 的耗时差属于不同策略观测，仅用于定位候选工作量。重做整个推断流程超出该成本所在层。

- **实施范围**　在 `Rows::finish` 的既有 `needs_infer` 判定中同时查看每个位置是否有实际值，再按原来源和目标资格判断。没有待本地化的地区行时保持空 pending。优先保现有行循环与 policy，若已有等价惰性准备可直接用，择最小写法。保真实重复时刻的原位置和区段、mask 长度验证、空输出、原生 Null 快路。
- **验收**　aware＋null、typed 全缺失、原生 Null、固定 target、真正双 fold、缺失断开重复区段、空但 mask 无效。用同一 infer 完整调用测候选对旧版，保护普通 raise、有歧义的 infer 及短列。可靠净收益后采用。
- **采用与停止**　仅在没有待本地化的有效值时省分配，保真实 infer 的 null 断段、完整索引、两次 fold、空 mask 和 raise 路线。需用同一 infer 调用看到净收益。仅不同策略的倍率、破坏位置或保护不过，停止。

[原审查 FR-022](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:408) · [预分配](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/finish.rs:289)

### FR-026　Pddt 格式后备复用小数需求

**同意，P3 结构简化。** 不变的格式计划在多行成熟后备中反复查 `has_fraction()`。

- **实施**　在 `_pddt_strftime` 第一次进入实际后备时取得调用局部布尔，后续后备行复用，或直接消费已存在的同等准备结果。纯原生和空路径避免额外准备。每行实际 Timestamp、真实 microsecond、物理纳秒尾数、外部 strftime 和字符串所有权依旧按原路径。
- **验收**　无小数、含小数、`%%f`、系统语言、业务区、纽约区、纯原生／混合后备、极宽年份、空输入及既定 Unicode。核每行小数及 null。保护短列与多行后备的完整调用，保本来需要按输出行完成的格式渲染。

[原审查 FR-026](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:358) · [成熟后备](/Users/jef/ResilioSync/code/rsTimes/rust/strftime_output.rs:210)

### FR-029　Pldt 同一行的墙钟与偏移复用查询

**部分同意，降 P3 条件优化。** 同意 ISO 和同时含墙钟与 `%z` 的格式化上有同一 Zone/instant 的重复查询。其余只需墙钟、只要偏移、固定 UTC、真正 Python tz 和 `%Z` 缩写各有职责。现阶段只有成本来源和正确值控制。

- **实施范围**　在既有 `Zone::wall` 的 checked 加法上提供调用内可同时使用的 offset 与 wall。让原生 ISO 和确实要两者的格式化复用同一次查询，其余保持原直接出口。保时区运算错误类别、无值行、纳秒与输出独立字符串。`%Z` 继续读取真实简称。
- **验收**　纽约回拨两瞬间、负 ns、负及非整小时偏移、固定与 naive，带／不带 `%z` 与 `%Z`、真实 collect，按锁定区规则和整数尾数给答案。独立比较完整 ISO 和格式候选，保护小列、固定区、单信息和其它出口。候选收益待测。
- **采用与停止**　ISO 与实际双信息格式化分别采用。需在各自同一 instant 省一次偏移查询，有完整输出确证收益，保 %Z、负 ns 和只需一种信息的路线。多查 offset、缩写或 DST 行为变化、无可靠收益时保原路。一出口的收益独立于另一出口。

[原审查 FR-029](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:440) · [墙钟 checked 计算](/Users/jef/ResilioSync/code/rsTimes/rust/temporal_zone.rs:249) · [ISO 出口](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/output.rs:250) · [格式出口](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/format.rs:66)

### FR-034　Pydt 浮点秒数的末位规则

**部分同意，P3 精度规则待定。** −60µs 的标量位差成立，Pddt/Pldt 有较明确的整数比舍入依据。标量原合同说明坐标与单位，逐位承诺仍需确定。按现行 Pydt 算法保当地／UTC 坐标与秒含义。−60µs 的差异是一 ULP。未来变更逐位舍入须另有产品决定，P15.2 和 K01 的列出口规则照旧。

- **可选方案**　若批准最近一次舍入，将现有 `epoch_microseconds` 整数与分母 1,000,000 交给共享 `seconds_float`，只改投影。真实 UTC／当地坐标、offset 和外部错误继续保持。覆盖整个标量域时，先把超过 2^53 的微秒转 f64 再做除法仍可能有两次舍入。
- **验收**　若保留现规，检查文档准确描述对应坐标和浮点许诺。若批准调整，用 `float(Fraction(us,1_000_000))` 验实际位结果，包括正负、临界年、零、有无 utc 与真实外部时区。保护普通标量公开调用的时间及异常语义。

[原审查 FR-034](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:287) · [当前标量](/Users/jef/ResilioSync/code/rsTimes/rust/pydt.rs:2019) · [共享整数比](/Users/jef/ResilioSync/code/rsTimes/rust/temporal_output.rs:4)

<a id="repair-g"></a>

## G．数值及日历运算

每个改动只改已证明重复的数值或分流。共有的 C07、C09、C17 回归保护实际运算槽口、错误次序和最终容量，各个小片可独立采用。

### FR-006　日历差值在已证明的源日序上直接加纪元常量

**同意，P3 结构简化。** 源 i64 刻度预先除以至少 86400，加 719163 始终可表示。目标侧和终值是不同边界。

- **实施**　`CalendarIndex::source` 保 `div_euclid` 和原坐标，删仅用于该次加法的 checked 报错。短注释限于实际 source 单位与上界。保宽目标、最终绝对值和 inclusive 算术、i64 窄化、原生有效 MIN 与 pandas NaT 的差异。
- **验收**　Pddt/Pldt 正负最边缘源刻度、负天、Y/Q/M、缺失和独立宽目标；最终超表示范围仍按原公开号报错。

[原审查 FR-006](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:133) · [源和目标角色](/Users/jef/ResilioSync/code/rsTimes/rust/boundary_count.rs:148)

### FR-013　Delta 固定时长减法的方向

**同意，P3 结构简化。** 加法已返回，后半段 `subtract` 恒真。

- **实施**　只在后半段按现有 reverse 选择左右项，时钟直接相减，整数天用 `checked_sub` 代替方向与先取负。保反向月数符号、原绝对字段、跨天进借位和最终容量，在真实来源宽度上验两种写法的等价。
- **验收**　左右 timedelta／NumPy 各方向，一天减 1µs、跨零、进借位、合并相消、反向月及输出溢出。源码净简化，编译器是否已折叠原式由实际保护测量确认。

[原审查 FR-013](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:152) · [值核](/Users/jef/ResilioSync/code/rsTimes/rust/delta/value.rs:346)

### FR-028　支持的真实浮点一次资格选择、一次读取

**同意，P3 结构简化。** 部分消费浮点的调用会先用 `supported_float` 扫同一类型表，再由 `float_value` 扫一次选择描述符。

- **实施**　在 `numeric.rs` 复用现有 PyFloat 读取和三种已准备的 NumPy 基类描述符，给实际要读值的调用提供可选已读浮点。优先在报告点名的 date_input、固定 Delta 分量、temporal_target、numeric_epoch 中替换成同一次值读取。只探测形状或必须先判其它角色的地方保谓词。保每个调用之前的 bool 检查、真实类型与合法 index 优先级、缺失及容量判断、回调原异常。避免给禁止浮点的 Delta 字段扩大范围。
- **验收**　Python float、真 NumPy float16／32／64、显示覆盖不改存储、合法 NaN、无效 bool/index/扩展浮点、Delta 固定量与整数热路。按各例原公开输出和异常对照，保护常见正常调用，确保形状探测没有额外读值。

[原审查 FR-028](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:173) · [同一类型表](/Users/jef/ResilioSync/code/rsTimes/rust/numeric.rs:95)

### FR-030　Delta 批处理复用已保留首项的 native 资格

**同意，P3 结构简化。** 首项已有强引用，预分配前再次判同一类型组。

- **实施**　在 `bulk.rs` 的 exact Delta 与非空 exact list 分支复用已算 native 结果作容量决策。保空列表、tuple、外部首项的原策略。继续逐项读活列表长度和实际值，在返回前按当前语义处理已发布前缀；抽取之后的对象持有和真实反射运算保持。
- **验收**　空／一项／长批，各类标准首项、外部首项、真实 iterator、回调 resize 或修改旧前缀、原首错。覆盖普通及 t，保护常见短批。不因首项决定后续所有元素类型。

[原审查 FR-030](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:183) · [类型和容量选择](/Users/jef/ResilioSync/code/rsTimes/rust/bulk.rs:581)

### FR-033　日期子类分支省去不可达的时钟 kwargs

**同意，P3 结构简化。** 唯一真实 date 路径给 `construct_subclass::<false>` 的 datetime 为 None。

- **实施**　只删除 non-vector 日期出口的不可达时间参数组装，保本来的 year/month/day 构造、已有原异常出口和 datetime vector 的真实时钟、tzinfo 与 fold。若要减少签名参数，限于能证明各实例化调用者的私有边界。
- **验收**　真实 date/datetime 自定义构造记录参数，跨月、fold、标准对象、无变化返回原值，以及构造抛出的原异常。用测试验证业务回调仍只发生原次数。

[原审查 FR-033](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:193) · [日期调用](/Users/jef/ResilioSync/code/rsTimes/rust/interop.rs:1107) · [候选删除位置](/Users/jef/ResilioSync/code/rsTimes/rust/interop.rs:1173)


<a id="repair-h"></a>

## H．选择器和关键字错误

按 C23 和 E18／E20 只调整已知的库生成错误。共用有界、真实文本的规则。FR-031 缩短一次过长的预览，DR-001 去除同一输入的第二次预览，两个现象分别验收。

### FR-031　限制原生列错误和 Delta 关键词的单次预览

**同意，P2 诊断修复。** 223 字符的无效名被完整写进 Pldt 和 Delta 的库生成异常。

- **实施**　在 `rust/pldt/operations.rs` 及 Delta `prepare.rs` 的已确认关键词分派，将错误中的整串插值换成有界展示。已有 Python 错误出口可复用现有预览。纯 Rust worker 保无需附着 Python，只在错误冷路对已读取文本取有界 Unicode 前缀、转义、预留省略与原码点长度的空间，整次预览最多 120 个显示字符。可用现有小核或一条由这两类错误共用的私有 Rust 帮助函数。保真实非 UTF-8 入口的既有规则，不用预览参与词表匹配和纳秒计算。
- **验收**　普通关键词 120 左右及 223 字符、控制字符、多字节、短／长、有引号，多条无效名首错，正常名称正确。查 Pldt/Series/Expr 的 month、weekday 和期界，以及 Delta 单项、多项、通用 kwargs 的真实出口。限制每个库生成的预览，保真实外部异常对象、内容、notes 和位置。

[原审查 FR-031](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:378) · [Pldt 名称](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/operations.rs:47) · [Delta 关键词](/Users/jef/ResilioSync/code/rsTimes/rust/delta/prepare.rs:492) · [E18](/Users/jef/ResilioSync/code/rsTimes/docs/全库错误处理重构讨论决定-20261022.md:151)

### DR-001　同一名称的实际存储值只预览一次

**修订后定案，P3 诊断修复。** 普通 str 的查询及 Pddt 移动可见两份，真实子类内层才有原名，Pydt `to_year` 对普通和子类也都仅由内层提供原值。按真实值持有确定职责，保字段、原异常与行。

- **实施**　`lookup_selector` 只在真实名称查找 miss 时，从已经读取的真实存储做唯一有界预览，普通 str 和真实子类共用。在 Pydt 的查询和移动原生消费处先附 `month/weekday` 的位置，外层仅补公开入口。在 Pddt 分量的已知 lookup miss 冷路，标量只附角色；列用已有真实 index 附 `month[i]`／`weekday[i]`，沿 `item` 的无 value 路径或等价现有位置出口。列要在已知行的层级定位置，避免先附无索引的 month 挡掉真实行。使用既有错误对象。全局预览和其它失败走原职责，尤其是读取迭代器、真实 index、字符转码、offset 首错及既有 notes。无事后删文本、无额外展示或绕过子类真实协议。
- **验收**　Pydt/Pddt 两查询与 `to_year`、星期移动，短／223 码点／转义对照，普通、被动与禁止展示的真实 str 子类。用标记验每条仅有一份真实值，可靠字段、行号、原长度仍在，展示 hook 为零。 `Pddt.is_month(["jan", bad])` 和 `to_year(0, ["jan", bad])` 在索引 1 定位；真实 iterator 再取位置 1 抛 `LookupError` 时保同一个对象、args、原 note 并补一次真实读取位置。与 FR-031 共用长度样例，分别断言单份上限与重复次数。

[开发复核 DR-001](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes独立CodeReview开发方复核-20261118.md:193) · [修订依据](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md) · [原字面值查找](/Users/jef/ResilioSync/code/rsTimes/rust/pydt.rs:2027) · [逐项定位点](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/arguments.rs:224) · [现有错误包装](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/errors.py:177) · [E18/E20](/Users/jef/ResilioSync/code/rsTimes/docs/全库错误处理重构讨论决定-20261022.md:151)

<a id="repair-i"></a>

## I．公开类型和说明

在一个实际安装包上同时对齐 runtime、stub、帮助、可运行例子和 Pyright。这里的默认改法聚焦声明与说明。运行时规则按各项已经确认的合同保留。

### FR-035　Series 和 Expr 的取整声明覆盖真实固定频率

**修订后定案，P2 类型和说明。** 取整接受合格字符串、正 `timedelta`（含真实 pandas Timedelta）及七个精确 pandas 标准类。 `Day` 在 pandas 3 运行时可以用且不属于 Tick。 `Tick()` 和业务 `Second` 子类遭拒。固定 Pyright 的 Tick 对照却能静态接受 Day，按实测分开说明。

- **实施**　用同一个私有频率别名给两个 namespace 的六个签名标注 `str | datetime.timedelta | Nano | Micro | Milli | Second | Minute | Hour | Day`，同步 .py/.pyi 与英文帮助。复用现有延迟注解、仅类型检查引用和已有可选 pandas；若需解析运行注解，从已加载可选模块取类型，无 pandas 时用基础的字符串／timedelta。说明 exact 类、正步长和最终单位容量由运行时门禁保证，删日期取整帮助内误带的特殊范围／成熟委托规则。保真正 pandas Timedelta 的 ns 通道，名义联合不能精确排除所有子类。
- **安装包 Pyright 验收**　三种方法在 Series／Expr 接受字符串、timedelta、真实 pandas Timedelta、Day 与其它六种标准 offset。MonthEnd、int、np.timedelta64 为静态负控。实际安装 stub 归属、运行签名与说明对齐。可与 FR-T04 共用配置，每项仍独立判定。不扩大 Polars 动态 namespace 的静态支持范围。
- **运行验收**　裸 Tick、业务 Second 子类、非固定日历项和零／负步长沿原 ValueError，int／np.timedelta64 沿原 TypeError。 `[5,7,null]` ns 配 3ns，floor／ceil／round 分别 `[3,6,null]`／`[6,9,null]`／`[6,6,null]`，另用 2ns 验偶数中点。保精度、容量、dtype、名称、null；实际 select／collect。
- **无 pandas 验收**　缺 pandas 的真实 Polars-only 安装工作前后均未加载 pandas。timedelta 3µs 对同 ns 列的 floor／round 为 `[0,0,null]`，ceil 为 `[3000,3000,null]`，普通字符串 3ns 仍如上。运行全部三种方法及实际 select／collect，保持原可选依赖和产品取值域。

[原审查 FR-035](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:388) · [修订依据](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md) · [精确类表](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_range.py:41) · [取整调用](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:1303) · [原生固定步长](/Users/jef/ResilioSync/code/rsTimes/rust/range_calendar.rs:339) · [Pyright 原诊断](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/repair-plan-independent-review-20261118/typing.json)

### FR-036　直接数组协议的 copy 声明遵循宿主

**部分同意，P3 声明修复。** 同意声明与实际直接调用不一致。原 NumPy 和 Polars 协议对直接与外部规范化有明确区别，当前直接 `Pldt.__array__` 与原生 Series 均拒绝 `np.bool_`，`np.array` 能先转换。不同意仅凭现有较宽声明扩大直接运行时支持域。

- **实施范围**　按 RV02，Pldt 直接 `__array__` 的实现注解、stub、docstring 及相关指南对齐 `bool | None`，说明三个选择。维持其它自有开关的 `_Boolean` 支持以及实际 exporter、dtype 和 C13 所有权逻辑。若产品想扩大直接 copy 规则，可另确认后只在这个适配入口调整，当前方案以成熟宿主为准。
- **验收**　True 隔离、False 在被迫复制时失败、None 沿成熟出口、整数与直接 NumPy bool 的既有拒绝。另验真正的 `np.array` 已规范化值、业务 exporter 的绑定与原异常、dtype 转换损失、有效 MIN／NaT，及所声明类型能通过安装包静态检查。

[原审查 FR-036](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:398) · [RV02 出口合同](/Users/jef/ResilioSync/code/rsTimes/docs/RV01-RV02修复与验收-20261104.md:39) · [直接实现](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:5944)

### FR-037　Pydt 归约声明允许真实 protocol 关键字

**同意，P3 声明修复。** 实际 `x.__reduce_ex__(protocol=4)` 与位置调用都有效。stub 里的斜线拒绝前者。

- **实施**　只从 Pydt 相应声明移除位置限制，保持真实签名、原 reducer 和 pickle 返回。查帮助与相关方法说明，保持其它宿主的实际绑定。
- **验收**　安装后的 Pyright 接受两种调用。真实运行配方相同，实际 pickle 往返、缺省或多余参数原错和 A 组外部协议对照通过。

[原审查 FR-037](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:121) · [实现](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pydt.py:3419) · [stub](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pydt.pyi:2723)

### FR-D02　Pydt 的 is_long_year 说明采用历法所属年份

**同意，P3 文档修复。** `Pydt(2021,1,1).is_long_year()` 应为 False，取 2021 当地公历年是否含 53 个 ISO 周。该日期属于 2020 ISO 年，说明易让用户选错定义。

- **实施**　同步 Pydt runtime 和 stub 里的英文描述与跨年例，说明看当地公历年。Pddt 现有清楚文字保留。Pldt 对应拼写或空格有误的文字可就地纠正。三宿主运算值不变。
- **验收**　2021-01-01 False、2020 年的日期 True，实际帮助与安装包例子一致。必要时加带时区跨年及真实 Expr 的既有业务对照。

[原审查 FR-D02](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:297) · [Pydt 说明](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pydt.py:1434)

### FR-T04　去掉 Pyright 配置中未识别的项

**同意，P3 工具修正。** 固定 Pyright 未识别 `autoSearchPaths`，原包路径证据仍然对应实际安装。

- **实施**　在现有 `tools/check_typing.py` 的安装包检查模板删除无效键，保显式目标解释器与安装目录指纹。若复核发现确有源码与安装包的路径混入，用已支持配置和对照验证实际解析路径。
- **验收**　固定版本三语言视图里无该警告，FR-035／036／037 相关正负 fixture 的实际 path 和诊断符合方案，真实工具失败继续传播。比较前后基础设置的实际诊断与包根，而非仅观察退出码。

[原审查 FR-T04](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:485) · [配置生成](/Users/jef/ResilioSync/code/rsTimes/tools/check_typing.py:113) · [实跑对照](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-developer-20261118/typing-new.json)

<a id="repair-j"></a>

## J．示范和发布证据

仓库运行说明、安装包归档、发布本身与既有测量各自核实。这里的方案可在授权之后实施和离线验证。实际推送、远端 CI、发行和采用仍由相应项目范围决定。

### FR-D01　示范说明与源包边界

**同意，P2 交付修复。** 运行时选择的是 candidate01，`demo/README.md` 的“本机当前”却指向 final04。sdist 含这份说明且缺它列出的四个脚本和选择器，main 的 path ignore 又把它当包外文档。

- **实施**　建议将示范 README 定为仓库 checkout 的说明。删活动区域写死的历史路径和成绩，直接引用 `demo/runtime.json` 与当前采用报告，历史留原报告。Maturin 分发规则精准排除 `demo/README.md`，保根 README、许可证和必要源。实际包证明排除后，`ci.yml` 仍可只对包外示范说明忽略。若项目另选随包交付，则须同时有有效链接/脚本、清单和相称 main 触发。当前方案选前者，避免扩大支持面。
- **验收**　下一实际 sdist 逐成员查说明被排除、必要输入齐全、根 README 元数据一致，代表独立重建安装成功。四示范在根及另一 cwd 以真实主／对照环境运行，验 native 与版本。离线核仅该示范文档和根 README 变化时本地发布触发条件分别正确。以该轮授权决定是否实际跑远端矩阵。

[原审查 FR-D01](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:495) · [旧活动说明](/Users/jef/ResilioSync/code/rsTimes/demo/README.md:3) · [打包配置](/Users/jef/ResilioSync/code/rsTimes/pyproject.toml:43) · [现有来源读回](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-developer-20261118/provenance.json)

### FR-T03　离线测试命中发布工作流实际比较

**同意，P3 工具测试修正。** 当前实际工作流和测试副本比对逻辑相同，测试无法发现工作流今后的单边变化。

- **实施**　让现有发布测试将真实工作流中的“已有 PyPI 文件”校验 Python 段作为测试输入，优先复用审查已验证的提取方式或项目现有流程读取工具。为此使用固定本地 manifest 与离线 PyPI fixture，模拟正常返回、404 和其它错误，实际比较仍执行原代码。确保变更或挪走该段会明示测试失败。已有测试副本的帮助函数确认无其它调用时可移除。实际验证、最小权限及 OIDC 职责继续保持；额外 checkout 与通用发行框架没有必要。
- **验收**　合格同值、应补传的合法子集、404、错误散列、陌生文件和其它 HTTP 失败。用离线控制改变其中一个实际比较条件时测试能发现。保下载 artifact 的 SHA 检查先执行、Sig/receipt/同发布源具体规则。仅覆盖本地真实校验，发行验证按实际授权。

[原审查 FR-T03](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库独立CodeReview-20261118.md:477) · [真正的比较](/Users/jef/ResilioSync/code/rsTimes/.github/workflows/publish.yml:108) · [仅测试的副本](/Users/jef/ResilioSync/code/rsTimes/tools/release_candidate.py:128) · [已核离线控制](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/full-library-review-20261118/release-controls.json)

### DR-002　历史 ICR 差分产物名称勘误

**开发方附项，P3 证据归属。** 旧计划 §6 的 256 项与 14 项例外属于 `ProductReady/costfinal02`。被误写成 `review-triage/final04`，后者实际是 340 项和 15 项例外。当前 final01 的正式核验仍正确对应 costfinal02。

- **实施**　保留历史计划和原始样本，在后续活动导航或采用说明中引用本勘误和正确清单。冻结的 76 项原始状态、旧两包及各自例外原归属不变。交付描述以实际 native、wheel、ABI 和测量协议指向对象。
- **验收**　逐一确认三方对象、比较次数、批准来源及指纹。任何新的发布复核均单独绑定其实际产物，不能由旧批准推导本包结果。此附项只涉及证据与说明。

[开发复核 DR-002](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes独立CodeReview开发方复核-20261118.md:199) · [历史原文](/Users/jef/ResilioSync/code/rsTimes/tasks/ProductReady审计残余修复与验收执行计划-20261115.md:195) · [costfinal02 原批准](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/product-ready-fix-72h-20261114/P11/approved-performance-adoption.json)

## 共同验收与后续授权

- **每项有独立正确预期。** 用旧产物行为和正常控制固定原错，新的真实产物核实际结果。Expr 的 schema、select、collect 分开验证。日期或时长列检查物理整数与独立缺失标志，再看 unit/tz/name。实际出错和成功控制都保留，源码推断与已实跑结果分别标注。并发涉及普通和两个 t 的实际工作、同源数据、回调时点及 GIL 状态。其余 ABI、可选依赖视图与正式分发按触点和实施授权确认。
- **功能数据与性能数据各自有效。** 已返回错结果的调用用来证明修复，时间对比只选同结果、同入口、同工作量。行为修正与已证明的净精简在必要保护合格时可持平采用。七个候选逐项用上述采用／停止条件；四个提速候选各自需要可靠净收益。按实际受影响的短调用、常见列、元数据和真实协议冻结保护场景，样本、门槛、复测规则和目标在比较前定。严格 PASS／FAIL／INC 和产物采用分开。 [C04、C25](/Users/jef/ResilioSync/code/rsTimes/AGENTS.md:424)
- **归档与发布。** 当前 76 项全部严格 PASS，历史条件绑定原 native、wheel、对照、ABI 与方案。公开 b3 的 94 项及其同源 48 位置归该次发行，costfinal02 的 48 位置及 256 项又是其独立记录。未来本机和发行资格按新的实际源、wheel／sdist、安装回执及批准范围核，不将旧 raw 或判断迁移。将 FR-D01 的有效说明／源包和 FR-T03 的发布脚本测试各自验收。
- **只需另作产品决定的边界。** 若要反转 FR-011 真双解的合法宽年优先、扩 FR-017 的重绑时区类支持、或承诺 FR-034 Pydt 逐位最近舍入，按回审答复中的区分反例明确批准。FR-036 扩大直接 `np.bool_` 准入也是独立选择。当前实施按既定行为继续。候选构建、产品修改、采用和发布另按后续授权。 [回审与剩余边界](/Users/jef/ResilioSync/code/rsTimes/docs/rsTimes全库CodeReview修复方案二审回审答复-20261118.md)
