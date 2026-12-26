# rsTimes 核心断言（C01–C26）

本文保留 C01–C26 共 26 组、77 个编号子条款。总控操作指引见 [AGENTS.md](../../AGENTS.md)，产品要求总表见 [requirements.md](requirements.md)，原始批准出处见 [README.md](README.md)。

## 按改动定位现行契约

基础契约见 [PLDT 与 Delta 最终决定](../PLDT与Delta纳秒升级最终讨论决定-20261030.md) 和 [Pddt 重写最终决定](../Pddt重写最终讨论决定-20261026.md)。下表 P 编号指后者，PL、A–N、GN 编号指前者，以后来明确批准的覆盖决定为准。

| 改动域 | Pddt／Parser／Pydt | PLDT／Delta 及具体边界 |
|---|---|---|
| 对象、输入、参数与生态 | P01–P04、P18 | PL01/02、A01–A04、B01–B05、M01–M04。Pldt 自有输入拒 Mapping/set/frozenset，长度一集合不广播。 |
| 单位、宽年份、有效位与导出 | P05、P15 | C01–C06、K01–K04。Pddt 支持 s/ms/us/ns 与 NaT 哨兵；Pldt 支持 ms/us/ns，独立有效位可保留有效的 int64 最小值，含 C04 的 `allow_nat_collision=False` 边界。 |
| Parser／Configs、default、文本与格式工厂 | P04–P08、P10、P16、P17 | D01–D04、D01.O1–O4、E01–E05、N01。Expr 创建时固定配置，eager 保留活回调。独立整数/浮点文本另读 [NumericParsing.md](../NumericParsing.md)。 |
| strptime、date_range、时区与 Snap | P08–P10、P13、P17 | C、D04、E01–E05、H01–H06、I01–I03。明确原生与委托边界；H01 按 Polars 的时区字符串规则交付。 |
| 日历字段、周期移动、加减与 Delta | P03–P05、P11、P12、P17 | F01–F04、G01–G03、H01–H06、I01–I03。字段替换走 `.pddt.replace`／`.pldt.replace`，宿主 replace 保持原义。Delta ns 按 G01.N、GN01–GN13（尤其 GN03–GN05、GN10）；U1 逐字段合并、U2 NumPy 左侧、U3 真实回调。 |
| 日期查询、diff、语言与输出 | P05、P14、P15 | J01–J04、K01–K04。自 1.1.1 起，Pddt／Pldt／Series.pldt／Expr.pldt 的 `isocalendar()` 年份按 [isocalendar-year-int64-20261123.md](isocalendar-year-int64-20261123.md) 返回 `Int64`，`week`/`day` 返回 `UInt32`。格式输出的 `%f`、`%.[1-9]f`、`%.0f` 按 K03 与各类已批准精度；1.2.0 候选线中三类 `strftime` 4 位补零、负年与 `toseconds` 精确舍入等覆盖项见 [shared-native-wave-a-20261217.md](shared-native-wave-a-20261217.md)。 |
| 结果、频率、子类、复制和 pickle | P16、P17 | L01–L04、M01–M04、G03。核宿主容器、元数据和真实回调，区分非 elementwise 伴随列、聚合标量和惰性 schema。 |
| 错误、文案、验证与发行 | P18、[异常标准 Q1–Q8](exception-standard-20261226.md) | N01–N04。严格成绩按实际工件归属，权限与预算按当轮明确授权。 |

---

### C01 依据、目标版本与修改边界

- **C01.1** 以最新明确决定及现行主讨论决定为准；Delta、Parser/Configs、Pydt、Pddt、Pldt 一律按全部已批准契约与覆盖决定核查。区分现状事实、已批待实施设计与剩余缺口，不把设计草案写成已采用。
- **C01.2** 不引入未批准的兼容参数、废弃别名、转译层或旧状态格式自动迁移。既有回归测试代表已签收契约，仅在契约正式覆盖决定批准后更新旧预期。Configs 恢复仅接受 v2 六元组，dateutil 在实际使用其集成入口时按需加载。
- **C01.3** 共同日期含义与 Pydt 一致，保留已明确的标量/整列、us/ns、NaT/独立有效位、单位和年份容量差异，不为表面统一削弱 Pddt 或 Pldt 能力。
- **C01.4** 跨模块共享修改须符合已批准契约边界。区分调查、讨论批准、实现和验收／采用。涉及产品契约的实质未决取舍须先获明确决定。同工件、同输入和同条件的有效证据可复用；受改动影响的入口按 C25 验证。

### C02 真实容器与返回职责

- **C02.1** Pydt 真正继承 `datetime`，Pddt 真正继承 `pandas.DatetimeIndex`，Pldt 真正继承 `polars.Series`。Pddt 正常 DataFrame 索引／日期选择可用；Pldt 按 PL01／PL02 提供 Series／Expr 的 `.pldt` 入口，Expr 方法直接返回原生 `Expr`，正常 DataFrame／LazyFrame 接入与真实外部协商保持。
- **C02.2** 自有日期结果返回相应日期类，整数、布尔、字符串、时长、数组和 DataFrame 按各自职责返回。Pddt 标量索引取有效日期得到 `pandas.Timestamp`，取缺失得到 `pd.NaT`，一行切片仍是 Pddt。显式 `datetime` 导出按约定为 Pydt。
- **C02.3** 源日期缺失且目标合法时，自有布尔日期查询返回 `False`。自有整数查询按入口约定使用可空整数；pandas 兼容属性和整表按各自合同（如含缺失的 `Pddt.year` 返回 `float64/NaN`；`isocalendar()` 年份按 1.1.1 覆盖决定为 `Int64`）。日期 NaT 哨兵限于对应日期角色。目标缺失按 C08.2 处理。

### C03 pandas 默认与完整成熟接口复用

- **C03.1** Pddt 默认行为以 3.x 现行契约为准，pandas 2.x 适用线使用同一本库规则，本库明确差异优先。发行与本机采用的平台／ABI、解释器及依赖下限查 `pyproject.toml`、`.github/native-matrix.json`、选择器及当轮冻结合同；同一次性能比较须保证依赖一致。历史成绩仅适用原工件；默认语义的改变须有明确批准。
- **C03.2** 明确完整复用成熟公开入口时，参数、转换、广播、返回及原异常一起保留；不同契约由本库完整实现。共享小 Rust 算法或最终容器复用不等于完整复用某公开方法。
- **C03.3** `take`/`repeat` 完整沿用 pandas，不额外加本库整数/bool/float/文本/协议限制、预处理或错误包装；标准广播、索引和填充保持。该例外不扩大到自有 `size`/`periods`/字段/`add`/`sub`。

### C04 最小共享 Rust 内核与完整路径效率

- **C04.1** 语义相同的日历/解析/单位/边界共用最小明确 Rust 函数，标量/批量输入和目标容量/输出分开；不把 Pydt 强塞一行数组，不让 Pddt／Pldt 逐行调用公开 Pydt/Parser。Pldt 插件 worker 只处理 Rust 字段／typed buffers，不接触 Python 对象或重新 attach；必要真实外部协议限明确 eager 适配边界。
- **C04.2** 共享内核不依赖宿主特化开关，薄壳出口优化留在各端，共享时保留单位、有效位、回调与失败阶段差异。 普通计算在紧凑原生字段/整数/缓冲中完成，尽量只构造最终对象；查询/整数导出不先造临时 Pddt。不重复解析、包装或分配，不以塞满开关的大函数替代共享。
- **C04.3** 安全、可维护性及同语义完整公开调用性能优先；在保留绑定、回调、快照、委托与失败阶段的前提下，去掉无业务逻辑的 Python 转发壳与同阶段可避免的跨语言往返。必要协议载体或有整体效率证据的 `datetime` 适配可保留并独立携带 ns。不强制零 Python 对象，不为少对象损坏真实子类行为。

### C05 真实类型、元数据与依赖准备

- **C05.1** 类型分流用真实类身份、继承和原生 dtype/单位/时区元数据；不按类型名、模块前缀、字符串化或首元素猜整列，不以名称门禁拦合法子类。真实 `str` 及其子类（含 `np.str_`）在本库解释文本及缓存／哈希／分流前直接读取原生存储内容，不以覆写的 `__str__` 或序列方法决定文本；用户先显式转换再提交时解释转换后的输入，真实业务协议仍按 C07.3。
- **C05.2** 必需导入、类型和能力在模块入口准备复用，热路径避免重复 import/getattr。核心安装按 `pyproject.toml` 声明 NumPy、packaging 及 Windows 的 tzdata。dateutil、pandas、Polars 可选；Pddt 须 pandas，Pldt 须 Polars，Delta／Parser／Pydt 可在无后两者时使用。核心入口不主动导入或探测 pandas／Polars；需要识别候选类型时只被动读取已加载模块，缺失时不缓存。Pddt／Pldt 各自按需加载自身依赖，只被动识别已加载的跨端对象；各适配器首次加载时核自己已成功加载的依赖，低于本环境下限时从用户导入处发 `DependencyWarning`，默认继续。警告升错则中止，放宽过滤后可在同进程重试；Polars 升错应先于命名空间注册。区分顶层缺包与依赖内部加载失败，后者保原异常。dateutil 准备真实顶层能力／类型，缺包后安装须重启；损坏／嵌套导入失败不得缓存为缺失。保留 `relativedelta` 首次有限重入；pytz 依自身可选适配规则，勿泛用永久缺包缓存。

### C06 一维集合与按用途配对

- **C06.1** Pddt 自有批量入口共用 list/tuple、一维 ndarray、pandas Series/适用 Index/ExtensionArray、可选 Polars Series、生成器/iterator/range 及合法一维 Iterable；合法非连续切片也支持。外层可读不表示每种元素合法。
- **C06.2** Pddt 自有集合入口中，Mapping 只迭代键，set/frozenset 按实际顺序，不取 values/猜字段表/排序。`str` 为文本标量，`bytes`/`bytearray` 不拆字节；DataFrame/Polars DataFrame/LazyFrame、零维/二维、嵌套行不自动取列/收集/展平。Pldt 自有输入拒绝 Mapping/set/frozenset。
- **C06.3** 普通构造须集合、不隐式重复标量；命名工厂标量须合法 `size`、列不同时给 `size`；多分量标量广播到共同列长、全标量须 `size`。freq/周期/unit/tz/cfg/default/普通开关/格式/locale/inclusive/size/periods/fsp 精度等仍按单值职责。
- **C06.4** 已批准逐行目标为标量广播或严格等长列；长度 1 集合不当标量、Series 按位置不按标签、多列等长。空列也校验所传选项。`ambiguous` 布尔列按原完整行策略，`nonexistent` 不扩成逐行列；继承索引/集合操作保留 C03 及自身用途。

### C07 一次准备与原生值

- **C07.1** 外部边界校验结构与语义值域，内部由类型承载已证明的不变量。R13 独立插件与 C22 反序列化各自校验。 实参按实际角色准备一次：已约定读取原生数据的入口直接取真实存储，接受外部协议的入口执行约定协议并保留结果／原异常；后续复用同一已准备值，不重复转换／迭代，不先 int 判零再转换一次，不检测或执行覆写来与原生值比对。标量整列外准备，不展开 N 份。不为刻意 hook 组合新增专用兼容层、全调用锁、永久业务资格缓存或 trusted 开关；真实协议与回调后可能失效的独立条件按 C07.3 保留，不将原生读取泛化为忽略所有子类覆写。
- **C07.2** 合法原生列尽量直接读取并持有 owner/必要快照；普通内核使用紧凑原生整数、布尔和必要缺失/存在标记，不让公开 None/Python 数字进入计算循环。Polars Datetime 单值纪元与进入 Pddt 自有算术的 Polars Duration 按实际 Polars tick／unit／timezone／validity 与同一 owner 读取，不把内部 `to_numpy`／`cast` 当隐式业务转换；显式转换结果、主动数组导出协议（`__array__`/`to_numpy`）和其它真实协议各守原职责。dtype／形状／长度／有效位／精度／最终容量及并发稳定性仍独立保护。
- **C07.3** 外部真实协议按既定调用、返回、原异常保护，不把一次读取泛化成所有方向只许一次回调。`relativedelta` 原字段转换既有 weekday/leapdays 在数值回调后的必要活状态复核保持，不为“一次”删掉安全规则。既有 Timestamp 子类反向 `NotImplemented` 边界保持：Pydt 在左一次；Timestamp 子类在左可全局两次并有状态差异。

### C08 None、零、负数、缺失与原子失败

- **C08.1** 可选数字修改参数 `None` 保留，零为真实数值，相对负数反向；Pddt 零年/负年为真实年份。已移除旧占位约定的入口不使用 -1/0 代替 `None`；必填增量/offset 不额外增加 `None`。
- **C08.2** `tzinfo` 省略保留，显式 `None` 去时区，其它 tz 入口按各自用途。明确日期缺失可为 NaT，普通解析错误须报错。日期字段条件查询的 Python 缺失目标（`None`/`pd.NA`/`NaN`/`NaT` 等）报 `TypeError`，源日期缺失时也校验。支持 Expr 目标的入口按其准入 dtype 分阶段检查（例如 `is_year(None)` 在建 Expr 时抛 `TypeError`，`pl.lit(None)` 的 Null dtype 在推 schema 时触发 `ComputeError`，合法 Int64 表达式的 null 在实际算行时触发 `ComputeError`）。`is_year`/`is_quarter`/`is_month`/`is_weekday`/`is_day` 返回布尔，`leap_bt_year` 返回 Int64，各按其目标类型检查。`from_parserinfo` 表为 `None` 时不导入、不回填默认；工厂默认各按职责。
- **C08.3** 日期计算/解析/批量调用不修改来源数据、不交付部分成功结果；不把非法类型/值/缺失伪装“不修改”。Configs 设置和明确恢复业务状态等本来修改目标的入口按自身契约，不由本条取消其作用或承诺事务回滚；外部回调副作用按真实协议。

### C09 数值、布尔按角色读取

- **C09.1** 已批准统一整数协议的参数接受 Python/NumPy 整数及合法 `__index__`，先按 C09.3 排除 bool。真实 Python `int` 及其子类直接读取存储整数，不用覆写 `__int__`／`__index__` 替换原值；NumPy 整数及其它合法 index 来源按既定适配／协议准备一次，保原异常，不以 `int()` 作通用转换。float 含 `1.0`、数字文本、仅 `__int__` 对象报 `TypeError`。覆盖 Pydt/Pddt `frommicroseconds`、序数/ISO/年内日、offset、命名 add/sub、fsp、目标年份、绝对字段/选择/查询；范围依用途，合法查询非匹配返回 `False`。Delta `years`/`quarters`/`months` 同用整数协议，正负/零和 checked 范围保持；明确例外按 C09.4。
- **C09.2** Delta `weeks` 至 `nanoseconds` 支持整数/index 及 Python `float`/真实 NumPy `float16`/`32`/`64` 完整换算；独立 `longdouble`/扩展浮点、`Decimal`/`Fraction`/`complex`/文本、仅 int/float 转换对象拒绝。真实别名按身份，不依平台位数猜。NaN 报 `ValueError`，无穷/超范围报 `OverflowError`。构造、原字段导入、四方向/批量统一，不额外截掉来源小数。整数贡献保持精确；合法二进制浮点贡献在唯一 ns 准备核中精确合并，最后在 Delta 值出口取偶一次，不保亚 ns 残量，不降级回 us 近似。absolute `microsecond`／`nanosecond` 各自保存存在状态，字段合并按 GN04／U1。
- **C09.3** 自有数字/数量/日期/纪元和实际使用的数值 default 先拒绝 Python/NumPy bool；普通开关只收这两种真布尔，空/原生输入也检查，不调用任意真假协议。`fold` 仅按已批整数 0/1 和两 bool 例外；DST 策略/合法 mask/外部来源字段按专门语义。
- **C09.4** 明确例外保持：裸刻度可收整值 float 但不截非整数；秒数/实际数值 default 保留专用小数协议，不扩大为任意 `float()`。`relativedelta` 来源 bool 按含义处理，如 `month=False` 未设/`True` 一月、`hour=False` 零时、相对 `True` 为 1；不调用 `normalized`，不扩大 weekday/leapdays。`take`/`repeat` 仅 C03。

### C10 构造选单位、已有对象固定单位

- **C10.1** Pddt 构造统一使用 `unit`，单位转换使用 `as_unit(unit=...)`，支持 `s`/`ms`/`us`/`ns`。显式单位在解析/构造前确定，未指定按来源，原生日期保留受支持单位，混合按共同精度要求。
- **C10.2** 不简写为所有输入默认 `us`；普通文本/裸数字/原生列、空集合/有 dtype 的空数组按 Pddt 最终决定 P05.1 分别解释。
- **C10.3** 已有 Pddt/Pldt 普通日期运算保持 `unit`；精度不足报 `ValueError`、容量不足报 `OverflowError` 并提示显式 `as_unit`，不自动升降/截尾/回绕/变 NaT。
- **C10.4** 检查合并后的真实结果，允许 `microseconds=1, nanoseconds=-1000` 等合法抵消；必要原生安全仍检查，不让较窄中间表示制造假溢出。

### C11 来源精度与出口精度规则

- **C11.1** 共享解析／Pddt／Pldt 的来源 ns/大整数保留到出口，不先缩 us、不转 float、不一律转 int64 ns；没有真实细精度不伪造。Delta/Pydt 已定精度出口分别执行，不由本条新增其未批准的转换能力。
- **C11.2** Pydt 仍为 us 及自身容量，Pddt／Pldt 真 ns；必要 `datetime` 适配独立携带尾数。Parser/Pddt 小数秒到 ns 按已批直接换算，`parse_to_epoch(1e-9, unit="ns")` 目标 1，不先按 us 舍入。
- **C11.3** 精度减少只按明确功能：普通构造/数值工厂指定 unit 无损；`as_unit(round_ok=True)` 向更早刻度、`False` 无损；`now`/`today`/`utcnow` 按所选分辨率取得当前值；`strptime %f` 及主动 us 导出最后截取；`round`/`floor`/`ceil`/`fsp` 各自取整；Delta 在其值出口仅最后一次 ns 取偶；最终投影到 `datetime`／Pydt／`timedelta` 时另按目标 us 取偶，`date` 按午夜精确运算后选所在日；Pddt／Pldt 保持完整 ns 并检查固定 unit，不先丢尾数。不统一成一种截断/舍入/拒绝。

### C12 日历和目标容量决定年份

- **C12.1** 共同日历内核支持当前 unit 容纳的零年/负年/宽年；Pydt/`datetime` 最终 1–9999。便利上限选择/月末与严格 `replace` 分别按既定契约，不把目标容量偷偷改成字段截取。
- **C12.2** Parser ISO 优先/通用路径同义识别完整四位零年，明确零年不被 default 覆盖；最终 `dtclass` 决定构造，整数出口不套 `datetime`/64 位容器容量。保持原生 checked 安全，不因此扩普通 Parser 负年份语法；`strptime` 宽年按专用明确格式。

### C13 元数据、所有权与低成本复用

- **C13.1** Pddt 日期变换保留 unit、真实 ns、tz、name 和原 NaT 位置；freq 仅仍有效且验证时保留，不伪造日期/dtype/freq。
- **C13.2** 持有 owner，处理 lifetime/stride/字节序/外部可变数据及必要快照；`copy=True` 隔离、`copy=False` 安全时可借，不承诺所有输入零复制或共享数据绝对不可变。
- **C13.3** 低成本已知不变可返回原对象，不全列扫描只为证明 `is`；明确复制/业务状态/元数据改变不能被 no-op 省略。状态/复制按 C22。

### C14 共享 Parser 与选项优先级

- **C14.1** 普通文本统一 Rust Parser 语法/词表/strict，不新造 Pddt 方言或先采用 pandas 成功结果；原生日期/数字直接读，不转文本，不强迫每类都过同一公开 Python 函数。Parser 解释字段/tz/fold，目标类承担构造和地区存在性。
- **C14.2** 每个顺序参数取 `显式非 None > Configs > 库默认(yearfirst=True, dayfirst=False)`，显式 `False` 生效。`strict=False`、`isoformat=True` 保持共享含义，后者 ISO 优先可通用回退；`strict` 不是错误转 NaT/DST 策略；专用 `fromisoformat` 按严格 ISO 合同。

### C15 独立 default 与有效 Configs

- **C15.1** `default` 须独立完整，实际需要时准备一次，不借今天补普通解析；补 YMD 及既定两位年参考，纯原生路径不处理无关 default。
- **C15.2** Pddt 不继承 default 时钟/tz/ns/fold 以决定整列歧义；Parser/Pydt 维持各自已定 fold 用途，明确零年不被覆盖，已识别字段优先。
- **C15.3** 词条、地区文本和 `strptime %Z` 用有效 Configs 明确规则，保留删除/自定义；成功识别保留 tz，不猜本机 CST/EST，不绕 cfg。Configs 独立状态快照、恢复重建 Rust 词表，内部查询/公开设置分工。公开 `__new__` 完成旗标及词表构造，`__init__` 不改状态；旗标只读，词表仍可编辑；`reset_settings()` 恢复词表但保留旗标，需要不同旗标时新建 Configs。
- **C15.4** 识别词表与 CLDR 月份/星期名称输出分工，复用现有服务及成熟 `iana-time-zone`，不引入外部语言包或另写平台探测备选。

### C16 原生实现与外部委托分界

- **C16.1** 安全可维护的共享 Rust 能力优先，可借成熟 Rust 组件或一次准备的静态资料；只在明确的复杂 pandas 规则/特殊 DateOffset/业务日历/真实自定义执行协议边界委托。
- **C16.2** `strptime`/`date_range` 按 Pddt 最终决定 P08/P09 逐格式/规则分工，不因解析失败、宽年或 tz 切换引擎求成功；普通解析始终按 C14。

### C17 日历、经过时长与边界计数

- **C17.1** Pddt/Pldt 命名日历/Delta 按日历顺序/月末/绝对字段语义；固定 `timedelta` 运算符按实际经过时间、日期相减返回真实时长、`diff` 按已定单位边界计数，不能全部加整数秒。
- **C17.2** 保留 Pydt 标准 `datetime` 减法/运算和 Delta 自身语义；不因批量列接口改变标量语义。Delta 共享算法与薄容器适配分工，不给 `relativedelta` 另建原生整列实现；继承的合法外部协商保持。

### C18 时区服务及附加/转换/去除

- **C18.1** 标准 UTC/`timezone`/`ZoneInfo`/IANA 字符串及受支持自定义 `tzinfo` 按既定规则；真实 pytz 只取有效地区名到 `ZoneInfo`，无效名报错，不强依赖 pytz、不猜固定偏移。自定义 `tzinfo` 无法形成 pandas 列时明确错误。Pldt、Series.pldt 和 Expr.pldt 的输出目标只接受 IANA `str`、偏移可编码的内建 `datetime.timezone` 或精确类型的具名 `ZoneInfo`。拒绝 `ZoneInfo` 子类和 `ZoneInfo.from_file` 目标。已有 aware 来源仍按真实来源协议处理。
- **C18.2** `local` 首次实际需要时发现并缓存成功 `ZoneInfo`，失败不回退 UTC；不导入即探测系统。（1.2.0 候选线 `E-02` 仅针对本地名明确为 `"UTC"`/`"Etc/UTC"` 且因缺 `tzdata` 触发 `ZoneInfoNotFoundError` 时兜底 `timezone.utc`，详见 [shared-native-wave-a-20261217.md](shared-native-wave-a-20261217.md)。）
- **C18.3** aware 有效时间点按真实时刻转换，naive 按明确来源/目标本地化；混合来源需要 tz 就明确给，不猜第一行/退 object；带区数组 UTC 刻度不能当本地 YMD。
- **C18.4** `tz_localize(None)` 去区保钟表；`tz_convert(None)` 先 UTC 去区且须 aware；`astimezone(None)` 为 local；`tz_switch(None)` 按既定保钟表去区，naive 来源转非空目标须 `base_tz`，`naive=True` 在完成转换后保目标钟表。`None` 逐入口解释。

### C19 集中 DST 及普通时区快路

- **C19.1** Pddt/Pldt 构造/parse/严格 replace/`tz_localize` 及解释 naive 来源的必要入口保留 `ambiguous`/`nonexistent` 默认 `raise`，不加 `fold`；aware 转换不重新本地化。Parser 不检查存在性，Pydt 严格创建/replace 缺失时间错误，`fold` 只选重复。
- **C19.2** `ambiguous` 支持 `raise`/`NaT`/`infer`、真 Python/NumPy bool 标量/一维布尔列，按原完整位置；True 选较早的真实时刻，False 选较晚的时刻。都柏林回拨时 True 选夏季标准时间，False 选有负 DST 的冬季时间。`infer` 由 Rust 按原序推断、证据不足报错，不排序/猜测/调 pandas infer。
- **C19.3** `nonexistent` 支持 `raise`/`NaT`/`shift_forward`/`shift_backward`/合法统一 `timedelta` 或 `Timedelta`，不扩逐行列；shift 为最近有效边界，不是恒按缺口长度移。数字 0/1、`None`/任意真假对象不作策略；显式 `NaT` 只处理对应 DST 问题，不吞普通解析失败。
- **C19.4** naive、标准 UTC/固定偏移不做地区候选、双 fold 和往返验证；必要类型/范围检查保持。统一策略外层准备一次，布尔列/推断仅相应分支，必要动态适配独立保 ns。

### C20 自动操作守原数学和周期含义

- **C20.1** `round` 中点取偶，`ceil` 不早于/`floor` 不晚于真实输入；`first`/`last` 保时钟，`start`/`end` 在目标周期取有效边界，`normalize` 留本日；不越周期冒充成功。
- **C20.2** 便利操作按既定自动规则，不给所有入口加公开 DST 参数；先方向/周期/有效性再参考原偏移，不机械复制 fold/假设 1 小时缺口/生新 NaT。整个周期不存在或不能可靠满足时错误。
- **C20.3** Snap 取最近有效周期起点、真实时刻等距取晚，重复的日历起点统一取首次（`fold=0`），例如 Havana 午夜的 `snap("D")`。时钟周期保留重复的两个真实时刻，完全缺失周期沿既定规则搜索。边界查询直接共用定义，合法不匹配 `False`、未知/空名 `ValueError`、非字符串 `TypeError`。`round`/`ceil`/`floor` 用 `freq`，Snap 用 `unit`。Pddt/Pldt 的原生频率字符串共用严格无空白的 ASCII 语法。`fsp` 单标量 `precision` 按各类上限截位，不扩逐行精度。

### C21 子类自有新日期结果

- **C21.1** 精确 Pddt/Pldt 直接出口，子类自有运算/工厂的新日期结果由库对整列发起一次正常构造，不逐行、不先父类再子类；标准 data/关键字应可接收，额外必填业务参数不猜。
- **C21.2** 保留正常 `__new__`/`__init__` 的实际行为、合法结果和原异常，不降父类/重试/回调后强改值；用户自己再构造不算库一次保证。当前 Pydt 可观察协议和 C07 外部比较边界保持。
- **C21.3** 不包装全部宿主继承操作；查询/时长/导出不强制子类。无变化复用无新回调；copy/状态按 C22，不把旧业务字典覆盖新日期构造结果。

### C22 复制/恢复独立于新日期构造

- **C22.1** 默认保存合法业务 dict/已设 slots，核心日期/unit/tz/name/有效 freq 与业务分开；不重复导出缓存/引用管理，不删所有下划线业务字段。Pddt／Pldt 默认业务状态应用对合法 dict 及真实子类按内置存储条目捕获稳定浅快照，验证与应用同一批条目；不把容器虚拟 keys／getitem 结果当默认状态数据。浅复制新外壳按规则共享日期及业务引用，`Pddt.copy` 默认 `deep=False`。
- **C22.2** 深复制同一 memo 保别名/循环，日期缓冲按规则独立；pickle 版本化验证核心后按协议恢复业务。默认不重跑业务初始化。仅支持现行版本化载荷，包括 Configs v2 六元组和 Delta v2 状态四元组 `("rstimes.delta", 2, tuple_of_17_ints, metadata)`（按 GN10 验证）。基础 Delta 的 `metadata` 为 `None`，四元组第三项要求 17 个精确 Python 整数的元组。第三项为 `bytes(144)` 时拒绝。Polars Binary 伴随列及标量 Delta Expr 使用 136 字节小端记录。pickle 归约的私有重建实参另加 8 字节标记，这些出口共享 17 个规范字段的顺序和范围校验。自定义真实状态协议仍按 C22.3。Pydt、Pddt 和 Pldt 共用 `__setstate__` 验证与 `__reduce_ex__(protocol)` 分派，无 `error_order` 开关。
- **C22.3** 尊重真实 `__copy__`/`__deepcopy__`/`__reduce*__`/`__getstate__`/`__setstate__` 及原异常，自定义状态不套默认格式，不丢字段/额外补用户没选的字段；用户协议自己选择构造则保留。C22.1 的默认容器存储与这些真实自定义协议分工，正常 setter、同一 memo、别名／循环及独立核心 codec 仍保留；浅快照不冻结整个业务对象图，不承诺任意回调副作用回滚。Delta 采用标准库 `copy` 分派。其哈希按规范字段在 Rust 中确定性计算，跨 Python 版本复用同一算法，零 Python 对象分配。

### C23 [异常标准 Q6–Q7](exception-standard-20261226.md) 错误架构

- **C23.1** 自有错误写实际公开入口、字段、可靠位置／范围和简短安全预览，仅在失败时构造上下文。保全原始阶段与角色，避免泄露整列或用内部 Rust 名替代公开入口。eager 可报告确定的全列行号，Expr 创建、schema 规划和 worker 算行按各自阶段诊断，只有能可靠定位时才报批内位置。
- **C23.2** 外部原异常、严重错误和必要原因链/二次失败保持，不吞错求成功；完整复用宿主保持原异常、不加包装。

### C24 用户文档、类型及 demo 同步

- **C24.1** 全部公开 `.pyi` 类/方法/独立函数有准确注解、英文用户 docstring、参数/返回及必要例子，明确 unit/tz/缺失/错误；不以内部源码说明代替用户用法。
- **C24.2** 采用时同步源码/`.pyi`/指南/调用方及四个 demo/`runtime.json`。demo 选择明确环境/版本/native 指纹，直接运行不静默旧包/临时编译，导入模块不替换调用方进程。

### C25 独立预期与同产物证据

- **C25.1** 以现行契约加独立正确预期（整数、公历不变量、标准库等）作验收答案；Pydt 共同范围成对验证，数组用固定宿主或独立整数预期。构建/加载/功能/性能分层并绑定同产物。
- **C25.2** 旧调查、PASS 和例外归原工件，保留负面、未明确及已接受取舍。区分实跑、源码可证、推断与未验证。量化目标、样本、判定及采用条件按当轮冻结合同和明确批准的调整执行，不得补造未约定硬门槛。分别记录严格 PASS／FAIL／INC、缺样（MISSING）和采用状态；例外绑定具体工件、比较、ABI、依赖及配置。

### C26 结构精简、工具纪律与授权边界

- **C26.1** 非公开实现不为旧写法保留兼容包袱。撤回缺乏完整公开调用实测收益的复杂快路，在根因层修复缺陷。 优先采用直接清晰的实现。拟删除检查或重复工作时，按 C04/C07 核负责校验的一层、下游使用的值与 owner、中间回调或外部写入，并指出省去的具体步骤。结构精简保正确性、安全、可维护性及适用性能保护；声称提速须以完整公开调用的可靠改善为据，无益写法记明依据、收窄或撤回。
- **C26.2** 新增测试、探针或工具须对应真实缺口与明确验收条件，优先复用仓库现有入口，不重复造框架。
- **C26.3** 任务范围、工时预算与操作权限以本轮用户明确任务及现行计划为准；已有采用清单用于识别产物，不自动授予修改运行代码、清理、回退或发布的权限。
