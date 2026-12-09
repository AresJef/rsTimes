# rsTimes ProductReady 最终讨论决定

**决定日期：2026-11-13，Asia/Shanghai。状态：50项处理方式全部确认；本文件没有启动产品修改。**

## 1. 本文件的用途、依据和当前对象

本文把 PR-001—PR-045、T-002—T-006 的逐项确认归并为10个板块。重复保护集中在第2节；每项仍保留独立编号、例子、具体处理边界和验收条件。后续针对这50项制定实施计划、开发及复核时，以本文的完整处理方式为准；不能只取标题或用原审查中更宽的建议替代已经收窄的决定。

现行根 [AGENTS.md](../AGENTS.md) 及其中引用的基础最终决定继续适用，本文只确定本次50项的处理，不另抄一套核心断言、不扩大原有公开支持域。原审查和开发复盘保留其事实、证据和历史身份；其中已被本次明确收窄或纠正的建议，不作为另一套并行要求。

| 材料 | 用途 |
|---|---|
| [原ProductReady审查](rsTimes-ProductReady全库深度审查-20261112.md) | 原问题、源码定位、原方案及原证据 |
| [独立开发复盘](rsTimes-ProductReady审查开发复盘-20261113.md) | 独立预期、反证、方案边界和已发现的证据限制 |
| [逐项讨论记录](rsTimes-ProductReady逐项讨论决定-20261113.md) | 逐项用户确认的历史记录 |
| [50项批准记录冻结副本](../tasks/evidence/product-ready-final-decisions-20261113/discussion-approved-50.md) | 本次归并的固定输入，包含304条编号决定 |
| [逐条覆盖映射](../tasks/evidence/product-ready-final-decisions-20261113/coverage-map.json) | 原编号、原条款、来源位置与本文的对应关系 |

当前核验对象是本地 `review-triage/final04`，包元数据仍为 `0.2.0b3`，不是公开b3、names01或未来修复候选。CP313实际加载的native SHA-256为 `26d3a785026fbfe813666d11a1b3e5aead57279c47e1504d561ac0bbc9b3c938`。本次新进程读回Python3.13.3、NumPy2.5.3、pandas3.0.6、Polars2.0.0、python-dateutil2.9.0.post0；137项根生产输入匹配final04冻结清单，28项已安装Python／类型载荷匹配根源码。详见[本次基线](../tasks/evidence/product-ready-final-decisions-20261113/baseline.json)。这是身份核验，不是重新通过整套功能、六ABI或跨平台验收。

50项的处置性质如下，不能都称为50个已确认功能bug：

| 性质 | 数量 | 处置 |
|---|---:|---|
| 行为、协议或边界修正 | 26 | 按各项范围修复；罕见边界不升级为普遍故障 |
| 净结构整理 | 14 | 删除确无职责的状态／分支，或复用已有同义实现 |
| 纯性能候选 | 2 | 仅PR-004、PR-020；证明自身收益后才采用 |
| 类型声明／产品说明 | 3 | PR-042、PR-043、PR-045；保持正确运行行为 |
| 待修测试／demo／CI工具 | 3 | T-003、T-004、T-006 |
| 已完成勘误的证据事项 | 2 | T-002、T-005；保持历史原件，不重开产品修复 |

## 2. 合并后的共同处理要求

### Q01：只改已经定位的职责，不为罕见hook扩建框架

优先处理真实状态、来源保护、正常子类和实际外部协议。虚拟 `__class__`、特殊字符串hook等少见反例，只作已定位入口的真实类型／原生存储修正，不新增hook检测、双算对比、兼容模式、永久业务资格缓存或全调用锁。不把“报告有反例”写成普通调用普遍失败，也不因反例少见而破坏已明确的准入规则。

### Q02：宽中间值、精度、缺失位和最终容量分开

宽中间结果可以复用已有i128日历／整数内核；扩宽后的运算须保持checked安全。只有PR-003、PR-029列出的、有输入范围证明的局部转换可以去掉不可能错误。Pydt/datetime的1—9999、各目标最终整数容量、固定unit精度、NumPy NaT和Polars独立validity／有效MIN保持各自职责；不自动调unit、截尾、回绕或用NaT冒充成功。源数据、必要owner／快照和独立输出所有权保持。

### Q03：同一准备值复用，真实协议按角色执行

本库解释真实str／int时按已批准规则读存储；分流依据真实type／继承和原生元数据。普通快路保留，已捕获的kind仅对同一对象有效，转换／回调换成新对象后按新对象判断。真实iterator、index、DateOffset、时区、getter、exporter、copy/reducer等仍按其入口合同执行，保回调次数、真实返回和原异常；不把“一次准备”推广为所有外部方向只能一次回调。完整成熟委托不额外包装或改造其内部类型判断。

### Q04：验证和应用同批浅条目，不混同各类codec

默认状态捕获固定的是条目集合和浅引用，不是深冻业务对象图。Delta、Pydt、Configs各自严格codec准入保持；Pddt／Pldt默认业务状态按已批准D02接受的真实dict子类读取内置存储。dictionary／slots、前后namespace的校验顺序和成功提交条件不改变。真实getstate/setstate/reducer与业务setter仍按实际协议，保同一deepcopy memo、别名、自环及原异常，不额外补用户没有选择的字段，也不承诺回滚任意业务副作用。

Configs的B3回调后live接收者复核、名称copy回调后的来源检查、插件／反序列化独立输入验证，均不是同一不可变值的重复检查，不能为去重删除。

### Q05：共享小核，保原生执行和资料时点

复用现有函数、准备结果和最终出口，不把标量塞入一行数组，不新增通用访问器／错误／快照／查询框架。worker只处理Rust原生资料；host/eager必要业务协议不迁入worker。保Configs更新、复制恢复、名称字符长度索引、调用内格式缓冲、Expr创建时资料快照，以及每行输出独立所有权。不把少Python对象作为压倒真实协议或整体效率的硬目标。

### Q06：错误顺序、原异常和可信位置各守原职责

保持实际公开入口、真实参数角色、可靠行位置、首错、空／全缺失选项验证及安全预览。业务原异常、args、cause、历史notes、严重异常和必要次生失败不被说明层覆盖。Expr只声明可靠批内位置，不能写成全表原始行号。原生String目标与Python列表目标的既有准备时点不同，不为“统一错误”重写其先后顺序。

### Q07：以独立正确答案验收，不把复现脚本绿当修复绿

保留旧正确样本、已修错误样本和正常控制；新增回归按批准规则写正确断言。原探针中“accepted=True”“退出0”可能表示成功复现缺陷，不能直接搬作修复通过。精度使用独立整数／Fraction／明确格式预期，状态检查业务字段与memo，协议检查实际回调／返回／原异常；不只比较两个共享同一错误的入口。Expr／LazyFrame须实际select/collect。

后续计划按真实改动和共享调用图明确必要ABI、依赖视图、Rust检查、Pyright、安装包与重建验收；本文不凭空设定新矩阵、采样数、修复预算、远端CI或发布授权。产品运行修改后须取得适用的新证据；源码、wheel/sdist、安装载荷、native、文档和demo的身份分别核对。

### Q08：三种采用判断和历史性能证据分开

1. 行为修正及确实减少复杂度的结构整理：必要功能、安全和性能保护合格时可以持平采用，不要求逐项提速。可靠退化仍须分析并优先作直接修正，不能仅因“重构更统一”自动接受。
2. PR-004／PR-020：须证明该候选自身可辨别收益且必要保护通过；不能借另一项平均收益抵消损失。尚未测量或不稳定不等于无收益；有界补证后确无价值、复杂度上升或有不可接受退化时保留原实现。
3. 纯声明、Markdown及工具断言：不改变运行算法时不为此无差别重采全库性能；实际扩大到可执行路径则按真实影响保护。CI触发修正的代价是作业量，demo短计时仍仅是探索观察。

所有性能比较须测同结果、同工作量的完整公开调用。旧版提前报错或跳过业务状态不是成功新路径的等工作量速度基准。编译器可能消除静态重复，不能把少几行源码宣称为已提速。具体门槛、样本、复测次数及收益目标留后续计划明确，已冻结者保持；没有候选就没有候选收益结论。

final04的历史340项为325严格PASS、12稳定性INC、3稳定速度FAIL，原3%／5%／5%和216对／36worker属于原合同与原对象；具体采用取舍、初始负面和幅度不确定性保持，不转给后续候选，不改写为全部严格通过。新版Budget／Noise规则不重置冻结协议、次数、预算或批准范围。

## A. 宽中间值、日历容量和共享ISO规则

<a id="pr-001"></a>
### PR-001：大日历量抵消前的假溢出｜P3，行为修正

- **例子与问题：** `n=10**14`，执行 `Pddt(["2024-01-31 12:34:56.123456789"], unit="ns").add(years=400*n, weeks=-20871*n)`。公历400年恰为146097天／20871周，净效果为零；当前临时i64序数提前溢出。
- **决定：** 仅修改 `calendar::move_date` 大日偏移路径，以已有 `civil::ordinal` 的宽序数合并days，再进入现有解码和最终出口；不新增日历引擎、datetime或日期类中转。
- **保留边界：** 零／小日偏移快路、signed64入参、总月份年份边界、时钟组合安全、Pydt自身容量、ns／NaT／有效位和来源不改。不能借此扩宽其它独立边界。
- **验收：** 正反400年、小量／巨大抵消、add/sub、月末、各支持unit及缺失、真实最终超界。覆盖Pddt/Pldt eager和实际Expr；独立整数恒等式作答案，普通年月及小／大日偏移作性能保护。

<a id="pr-002"></a>
### PR-002：NumPy Y/M到整数出口的中间容量｜P3，行为修正

- **例子与问题：** `parse_to_epoch(np.datetime64(2**63-1, "M"), unit="ns")` 的合法非NaT来源应得 `24255125720430699259296000000000000`，可容于i128；当前临时年份／天数i64限制误拒绝。
- **决定：** Y/M分支保i128年份，复用 `civil::ordinal`，完整换算后交真实出口。扩宽后的年／月、减纪元和乘纳秒均checked；真正超原生容量须OverflowError，不回绕或panic。
- **保留边界：** 真实dtype、tick、单位倍数和NumPy NaT。宽整数出口不扩大Pydt/Pddt/Pldt目标容量、精度或准入，不把普通路径改成Python大整数或datetime转换。
- **验收：** Y/M、3Y/7M、正负tick、零年、NaT、普通日期、刚超i128组合及窄目标拒绝；用独立公历整数公式，不能只用同样可能溢出的NumPy转换。保护普通Y/M完整parse_to_epoch及共享调用者。

<a id="pr-007"></a>
### PR-007：日历diff的宽中间日坐标｜P3，行为修正

- **例子与问题：** `Pddt(["1970-01-01"], unit="s").diff(-(2**80), "Y")` 应得Int64可容的 `38309334171900670`；当前Y/Q/M在桶计算前收窄天数而失败。
- **决定：** 复用 `civil::from_ordinal`，日坐标、年份和年／季／月桶保i128，最终走既有finish；保普通日期快路及调用内结果复用，不另建引擎或临时目标日期对象。
- **保留边界：** 目标角色一次准备、真实协议／原异常、aware/naive、长度、缺失、空输入、首错、source固定unit及absolute/inclusive顺序。仍是日历边界计数，不改平均时长除法；Pydt合同和Polars原生Series.diff不变。
- **验收：** 正负宽目标、Y/Q/M临界、跨年闰日、重复／逐行目标、缺失、absolute/inclusive及实际Expr。同例W合法而D最终Int64超限仍拒绝，不能借宽中间量扩大返回域。

<a id="pr-029"></a>
### PR-029：仅删除有类型范围证明的两处容量错误｜P3，结构整理

- **例子与问题：** 当前正常结果正确；typed numeric buffer乘固定系数及fixed_hours源日序数的中间错误分支不可触发，最终结果检查仍可能失败。
- **决定：** factory八字节i64/u64解码并扩大i128后，系数仅1000或十亿，最大乘积不足94位，可直接有界乘法。fixed_hours的i64 tick、s/ms/us/ns和已准备固定偏移，使源日序数约在±1.07×10^14内，可直接转i64。仅删除这两个局部错误出口。
- **保留边界：** 通用Python/index的i128 checked_mul、之后的Delta移动及最终刻度检查不删；buffer长度／storage／mask、浮点／缺失、真实时区、业务回调、有效位、NaT碰撞、精度、所有权和首错保持。
- **验收：** 就地保输入宽度和尺度证明，以正系数、正除数下取整单调性覆盖全域，并做独立端点与公开控制；最终容量不足仍OverflowError，精度不足仍ValueError。未来扩宽来源／系数须重审，不以随机未触发代替证明。

<a id="pr-040"></a>
### PR-040：Pydt ISO年周复用已有小核｜P3，结构整理

- **例子与问题：** 当前isoyear/isoweek正确，但标量另维护一套跨年／53周算法，与列实现重复。
- **决定：** `_pydt_iso` 从真实PyDateTime存储读年月日、算ordinal后直接调用 `calendar_query::iso_at`；按原year_field选整数，删除long_year闭包及第二套算法。复用现有Error→PyErr，私有绑定可用PyResult<i64>，不unwrap/expect、不新造日期／一行数组／缓存。
- **保留边界：** Pydt1—9999、真实字段快路、普通int返回；不调用子类日期属性或isocalendar覆写。isoweekday和继承isocalendar不改；列零／负／宽年、null／有效MIN、当地日、单位／时区／owner及标准ISO表UInt32容量独立保持。
- **验收：** 用独立stdlib答案覆盖完整400年、1/9999端点、52/53周及跨年；补真实子类、列宽年／缺失／当地日、Expr和ISO格式消费者。源码确实只保一套规则；原同native穷举仅是基线证据，不能替新共享候选验收。

## B. Delta值核、时长运算、比较、复制和指南

<a id="pr-004"></a>
### PR-004：多浮点分量重复位拆解｜P3，有条件性能候选

- **例子与问题：** `Delta(seconds=0.1, microseconds=0.1, nanoseconds=0.1)` 当前正确为100000100ns；Compact/Wide部分分支有重复位拆解源码，尚未证明编译器未消除或完整调用已变慢。不是全部浮点重读，也没有额外Python Delta对象。
- **决定：** 局部评估复用first_fraction可产出的BinaryTerm，重复分支直接combine/add_term；保Single和首项快路，不先合并状态、不加模式或缓存。
- **保留边界：** binary64精确合并、完整整数贡献、唯一最终ns取偶，真实relativedelta原字段／回调后必要检查。`Delta(seconds=0.1, nanoseconds=0.5)` 仍为100000001ns，不能把浮点乘积先舍成整数。
- **验收与采用：** Fraction独立答案覆盖微小／不同数量级／抵消／端点／NaN/inf/超限及原异常；完整构造和原字段导入测多分量、整积、宽回退，并保护整数／单浮点。只有自身可辨别收益与必要保护均成立才采用；持平、收益不可辨或更复杂时保原实现，测量不稳按Q08补证，不虚报无收益。

<a id="pr-005"></a>
### PR-005：标准timedelta直接进入既有固定分量出口｜P3，结构整理

- **例子与问题：** `Delta` 与标准timedelta四方向及apply_many当前正确；私有路径先合成总ns，再经from_totals造临时原生DeltaValue、拆回合并。不是多造Python Delta。
- **决定：** 两个已确认标准规范字段入口直接保days，计算 `clock_ns=seconds*1000000000+microseconds*1000`，复用with_fixed_parts／PreparedAddition.add_fixed_parts完成唯一最终原生值及输出。
- **保留边界：** pandas/NumPy时长和真实子类不机械当标准规范字段；t-d相对月份取反、d-t保相对月份、既定绝对字段选择、负借位、ns、容量、混合批量／回调／首错及原子失败保持。
- **验收：** timedelta.min/max、Delta日组端点、加减及反向、绝对字段、apply_many首项／前缀／混合项、真实子类与NumPy邻接控制。独立整数答案和完整公开运算保护；净简化可持平，不宣称已减少Python对象或机器指令。

<a id="pr-008"></a>
### PR-008：Delta默认复制尊重真实业务重建选择｜P2，行为修正

- **例子与问题：** 真实Delta子类继承库默认copy/deepcopy，同时提供getstate/setstate、reduce/reduce_ex或copyreg；当前仍抓默认存储，用户选定字段遗漏、排除字段反被带入。精确Delta注册也被基类早退绕开。
- **决定：** 在默认快路前处理当前真实注册／业务协议，定制者走其实际recipe／状态及成熟重建出口、同一deep memo；无定制者保原生快路。用户自有copy/deepcopy的优先选择不变，不另造pickle格式或解释器。
- **保留边界：** 这是GN10/C22.3的本库默认继承职责，不声称stdlib永远先copyreg。识别实际PyO3 builtin绑定方法，不能直接套Python MethodType；动态属性、descriptor、None／假值与不同复制模式须按真实选择处理。保外部返回、原异常、用户选定构造，不强改为Delta或补未选字段；真实自定义状态不套默认格式。
- **验收：** 精确基类注册／注销、普通／被动／业务子类、各真实协议、动态／descriptor／None、外部返回、同memo别名／自环，检查实际hook和业务字段；finally恢复注册。无协议默认仍保17字段、新外壳和浅引用，现有pickle及Pddt/Pldt保持。完整默认copy/deepcopy保护；补回业务工作不与旧跳过路径冒称等工作量。

<a id="pr-009"></a>
### PR-009：datetime完成链删除恒定私有参数｜P3，结构整理

- **例子与问题：** 五个现行datetime调用的VECTOR均true，唯一finish的unchanged恒false，因为上游已早退；当前输出正确。
- **决定：** 仅从apply_datetime_fields_impl、finish_datetime_subclass两层删除VECTOR，在底层固定true；删除finish的unchanged参数和重复早退。保上游真正empty/unchanged判断。
- **保留边界：** construct_subclass仍有date false消费者，BUILTIN仍区分内置与子类，均保留。Pydt时区／fold、ns最终投影、owner、一次真实子类构造、原异常不重试和无变化零构造保持；不机械删全部泛型。
- **验收：** 全Rust调用点编译／fmt／Clippy及date/datetime/Pydt/Timestamp、真实子类、非空同值、混合批量和构造失败。价值是维护简化，编译器可能已消除恒定分支，不要求或宣称实际提速／少构造。

<a id="pr-011"></a>
### PR-011：比较资格只查所需特殊方法｜P3，行为修正兼简化

- **例子与问题：** 普通Delta子类新增名字为 `chr(0xD800)` 的无关属性后，字段相等比较可能因扫描全部类属性并转UTF-8抛UnicodeEncodeError；不是该属性覆写了比较。
- **决定：** 在真实MRO中仅按本次操作所需的__eq__/__ne__/__hash__固定名字读取最近首次定义并持有owned引用；删全namespace遍历、无关key.to_str及只为遍历准备的t字典副本。
- **保留边界：** t安全读取、type/MRO/方法生命周期与真实协商保持。仅ne覆写不取消继承eq，hash=None不取消已批字段相等；真实eq/hash、descriptor、NotImplemented、自定义返回、原异常和动态修改后的后续比较均保持。不永久缓存业务资格，不把本项解释为Delta整体禁hash。
- **验收：** 原48项角色／属性／方向，补!=、真实覆写、NI、异常、动态替换；普通/t及精确Delta／相关协商调用者。测完整比较和普通／子类／大namespace控制；源码省扫描不等于已获倍率。

<a id="pr-045"></a>
### PR-045：Delta活动指南同步真实ns值核与demo身份｜P3，文档修正

- **例子与问题：** 当前Delta保ns，指南仍暗示固定小数先舍到us、列15字段并漏纳秒关键字；另一处把本机final04示范写成PyPI下载包。运行行为不因此改变。
- **决定：** 完整同步DeltaAPI构造、小数、字段表、来源导入和目标出口：weeks至nanoseconds精确合并，Delta值出口一次ns取偶；datetime/Pydt/timedelta在完整目标的最终us出口另一次取偶。from_relativedelta读原字段、不调用normalized；支持的Timestamp／列保ns，列固定unit，精度／容量错误仍提示用户主动as_unit。
- **保留边界：** 仅关键字nanoseconds是相对增量，nanosecond为绝对0—999尾数，None未设／0清零；原19位置不动、归一化17字段、signed64公开整数与各浮点角色不变。demo通过当前checkout的runtime.json选择并校验安装产物，身份链接demo/README和清单，不硬编码永远final04。公开b3本已有ns值核，历史发行和成绩不改。
- **验收：** 逐页执行所有改动页示例，核1/500/1500ns及最终0/0/2us、两关键字、17字段、19位置和邻接错误；完整检查相关旧段落而非替一行。当前inspect.signature原探针绑定错误不是新公开契约，不为此增加内省功能；文档不新建生成框架，旧demo执行不冒称新跑。

## C. Parser与Configs解析、词表和缓存

<a id="pr-012"></a>
### PR-012：删无消费者Parser状态和已排除条件｜P3，结构整理

- **例子与问题：** `parse_str("2024-01-02 12:34:56")` 当前正确；post_time标记被唯一消费者丢弃，两处私有_strict从未使用，若干后置条件已由同路径前置分支排除。
- **决定：** iso_time/prefix只返回实际继续位置；删除build_region、zones::resolve无用_strict及调用实参。删除numeric已排除的后置冒号分支、iso_week已拒00后的next!=00，以及objects::convert已拒bool后的第二次bool条件。
- **保留边界：** Fields.resolved等真实状态、公开strict、Policy／字段冲突／完成校验、地区存在性、前置识别与拒绝及独立入口保持。ISO优先／通用回退、HMS/AMPM、cfg/default、输出类型、精度／容量／首错均不改；本地token／位置之间无回调才适用该去重。
- **验收：** 冻结完整旧正确parse_str与已修错误集，冒号优先、ISO周00、strict两值、bool拒绝、地区真实构造／原异常、整数／列出口及全部私有调用点。不得将删内部返回值宣传为减少datetime中转或已提速。

<a id="pr-014"></a>
### PR-014：长时／分小数使用有界精确换算｜P2，行为修正

- **例子与问题：** `0.5h` 与在 `0.5` 后补40个零再接 `h` 都是半小时；当前长者因u128分子／分母和乘法中间量溢出而拒绝，分钟同源。
- **决定：** 仅替换已过ASCII小数语法的h/m换算，小数位从右向左执行 `carry = (digit * F + carry) // 10`，小时F=3_600_000_000_000，分钟F=60_000_000_000，精确得到floor(F×小数)，中间界不随位数增加。
- **保留边界：** 整数部分、set_clock/set_fraction、精度存在标记、strict冲突、秒路径、非法文本、首错和目标容量保持。不用浮点／大整数依赖／任意截前几位／只裁尾零，不新增缓存或unsafe。独立数值文本函数、strptime语法和Delta binary64／半偶规则不套此算法。
- **验收：** 原160项、补零／长非零／极小值、进位、真正非法时钟、strict/ISO两值、各精度unit，覆盖共享parse_str/parse/parse_to_epoch、Pydt/Pddt/Pldt文本及实际Expr；Fraction作独立答案，完整旧解析正确样本保持。原302数学参考只证公式／上界，集成候选仍须验收；旧提前报错不能作同工作量速度基准。

<a id="pr-015"></a>
### PR-015：Configs规范状态验证并应用同一owned批次｜P2，行为修正

- **例子与问题：** canonical月份状态原条目 `a: 1` 为普通整数，校验后被另一线程改成__index__返回2的对象；replace重读原表并执行它，严格codec实际应用了未经该批校验的值。
- **决定：** 每个namespace按原顺序捕获一次owned条目，在该批完成规范类型验证及准备／应用；提取replace现有Vec之后的消费逻辑供公开编辑／恢复按各自准入复用。允许应用捕获的合法旧值或拒绝捕获的非法值。
- **保留边界：** 版本／shape／exact容器字段、词条／范围／跨表冲突、地区加载、提交前警告、首错和全成功提交；不能提前后表检查覆盖前表错误。公开set_month等仍执行合法index一次并保原异常，B3回调后接收者live冲突复核仍保留，不加trusted／全锁／整图深复制。
- **验收：** 稳定非法状态拒绝且index零调用、固定t窗口、合法旧／非法新快照、原子失败及前后表双错顺序；公开编辑一次index、回调修改接收者保持。原313未触发、314t一次触发是固定观察，不是发生概率；普通parse不为恢复修正新增检查。

<a id="pr-018"></a>
### PR-018：删除ext_order和重复generation｜P3，结构整理

- **例子与问题：** ext_order只有push/clear/派生Clone而无消费；DisplayEntry已有持规则强Arc，generation对同快照的额外比较没有独立职责。当前解析结果正确。
- **决定：** 删ext_order字段及维护；删generation字段、两处自增、传递和缓存元组位置。同一规则Owner的强Arc身份保持，两个小改可分别验证；不建立替代版本状态或缓存体系。
- **保留边界：** 真正ext识别表、base_order基础顺序／保存、word_lengths名称匹配、DisplayEntry强Owner和展示值均保留。证明依赖Arc::make_mut写时分离及持强Owner，不能换裸地址/id；浅复制Configs共享规则，不立即深拷全表。八表词义、原子发布、Expr快照、展示独立外壳、t同步及B3保持，不跨业务回调／owner析构持锁。
- **验收：** 默认／自定义／重复别名、增删和失败、copy/deepcopy/pickle/恢复、Expr前后collect、展示返回修改隔离，t旧新Owner交错缓存。以cfg.month等实际词表属性验证，不以只显规模旗标的str(cfg)证明display缓存。潜在成本在初始化／重建／COW，不承诺逐行parse提速。

<a id="pr-019"></a>
### PR-019：复用小写准备值并删恒定私有模式｜P3，结构整理

- **例子与问题：** 动态base已normalize成小写，默认base也已小写；rebuild的唯一variants调用却再次lower。normalize两个现行调用均ensure=False，错误风格分支不被选中。
- **决定：** variants小写项复制既有owned key，upper/title沿现有ASCII／Python Unicode规则；decode准确返回实际标准PyString，删重复exact-type分支；删私有ensure参数、固定实参与死错误分支，保实际执行的类型／空词报错。
- **保留边界：** 返回字符数组仍须owned，不称零复制；Straße→STRASSE及字符长度索引、合法str子类／np.str_真实存储保持。入口validate_token_type／ensure_token仍有职责；不把normalize前移越过真实数值转换，不改回调次数／原异常／首错、冲突、原子性、默认八表、copy／恢复／Expr。
- **验收：** 小写／upper／title、Unicode扩展、默认及编辑／重建、非法输入、真实数值回调和错误顺序。静态默认词条检查不冒称八表功能重跑；完整配置调用及普通parse保护，不把删除可能已内联的分支当收益。

<a id="pr-020"></a>
### PR-020：缺失删除避免无效COW｜P3，有条件性能候选

- **例子与问题：** del_*当前正确返回False；Owner克隆后经DerefMut/Arc::make_mut对缺失词做remove，先复制对应namespace Rules，再丢弃。不是复制整个库或八表。
- **决定：** PR-018完成后，原normalize/encode顺序不变，在同一已捕获稳定Owner上不可变查找；miss直接False，hit走既有COW删除／重建／发布。无miss缓存、新锁、全表预扫描或跨分离可变entry；不机械改另一实现del_tzone。
- **保留边界：** 非法类型／空词先报原错，不能用空表或miss绕过准备；大小写删除、True/False、base顺序／长度索引、复制隔离、状态／Expr、t编辑和B3保持。
- **验收与采用：** 独立测本项增量，不能把PR-018将删除的成本算作收益。完整公开del_*覆盖miss/hit、默认／空／小／大／共享词表；hit每次调用须有真实词条，不把连续删除后的False计作命中。hit增加一次查找也要保护，无可靠频率不造平均权重；按Q08自身收益和补证规则决定采用或保留。

## D. Unicode、专用ISO及格式输入输出

<a id="pr-013"></a>
### PR-013：专用ISO按Python码点读取单字符分隔｜P3，行为修正

- **例子与问题：** 日期与时钟间放单个 `chr(0xD800)`，datetime/Pydt.fromisoformat可接受；Pddt/Pldt Python标量／列表先to_str而误拒绝。普通Unicode分隔并非都失败。
- **决定：** 专用ISO scanner复用CharacterRead，Python用TextView，原生Polars UTF-8用既有native reader/worker；ASCII数字规则保持，分隔只前进一个code point。Pddt缺失判断与解析复用同一已准备文本。
- **保留边界：** 完整消费、字段／偏移、ns、来源／目标tz、最终unit容量、缺失与owner；不整串替换代理字符、不造开关、不用datetime中转。专用ISO与普通Parser仍不同，不扩普通parse负年／分隔语法；UTF-8 Series自身不能表示的文本不是插件失败。
- **验收：** 原30项、普通/t、标量／列表／空／缺失、合法str子类，多分隔与尾部垃圾拒绝，零／宽年／周历／年内日、ns／单位／时区容量。Expr用实际可表示文本select/collect，Pydt保成熟协议与自身容量；两次to_str不等于已证两次整串复制。

<a id="pr-016"></a>
### PR-016：Pddt.strftime两分支共用一次真实字符串准备｜P2，行为修正

- **例子与问题：** 被动 `class Format(str): pass` 或np.str_传 `%Y`、空串、`%%f` 时普通分支TypeError，传 `%f`/`%.3f` 则成功。合法准入不应取决于是否触发本库小数扩展。
- **决定：** 自有strftime入口将格式准备成一次标准str：exact str复用，子类／np.str_用str基类读存储；Rust计划和成熟pandas出口共用该值，原对象仅按错误定位需要保留。沿现有_unit／格式准备，不用 `str(format)`触发覆写。
- **保留边界：** 不改pandas、不加开关／缓存／逐行转换，不顺带重写Pydt/Pldt真实分派。系统格式、%f/%.nf、ns、宽年实际容量、真实时区／原异常、空串／空列／NaT、name／缺失及owned输出保持。
- **验收：** exact str、被动子类、np.str_在普通／扩展格式成对覆盖，原60项及旧正确样本保持；完整普通／小数格式调用保护。此项解决类型准入，不替代PR-017码点接线。

<a id="pr-017"></a>
### PR-017：Python格式字面量不被UTF-8中转缩窄｜P3，行为修正

- **例子与问题：** 当前平台datetime/Timestamp/DatetimeIndex可保留格式里的孤立代理字面量；Pydt/Pddt的strftime/strptime在准备格式时提前转UTF-8而拒绝。普通中文／英文／emoji正确，PR-016的被动子类错误不重复计入。
- **决定：** 分小片接通共享码点格式识别；strptime保已有u32 Literal与字段解析，格式标签／安全预览也不能再编码失败。strftime普通系统规则继续成熟委托，仅替换已批准%f/%.nf，其余字面量原样保留。
- **保留边界：** 不把修法缩成“转标准str三行”，不重写Parser、不遇编码错换引擎、不加公开模式。直达成熟出口仍须做本库格式校验，空列也拒绝 `%.12f`。Python输出域与Polars String UTF-8域不混同，worker只存Rust准备数据；私有计划／serde需逐项集成。
- **验收：** 普通／小数／转义输出，strptime匹配和不匹配字面量，ASCII／中文／emoji／NUL／代理字符、空串／空列／非法精度与成熟平台支持域；各目标精度容量保持。保计划复用、cfg/locale/Expr时点、名称长度索引、调用内缓冲与独立输出，不让普通ASCII重复扫描／逐行编译。本项不决定范围外L011的空白集合。

<a id="pr-042"></a>
### PR-042：私有格式返回声明写明float NaN｜P3，声明修正

- **例子与问题：** `_pddt_strftime` 实际返回str及缺失float NaN，stub却写 `list[str | None]`；消费者排除None后upper仍可能AttributeError。当前运行输出正确。
- **决定：** 仅将 `_native.pyi` 该返回注解／英文returns写为 `list[str | float]`，明确float在此为NaN；不转None、不新建类型框架／运行扫描，不扩大其它None出口。
- **保留边界：** 公开pandas.Index、dtype/name、缺失位置、格式／unit/ns及字符串独立owner不变；普通格式的pandas委托与含%f的native路径分别保护。普通 `%Y-%m-%d` 例本身不证明走native，须有直接私有和%f公开控制。
- **验收：** 正常／混合NaT／全缺失／空返回的元素真实类型和math.isnan，而非只pd.isna；Pyright／文档无意外诊断、包内stub读回一致。仅核实当前声明来源，不虚构专用生成脚本或宣称已排除所有外部流程。

<a id="pr-043"></a>
### PR-043：Pldt ISO说明使用现行小写别名｜P3，文档修正

- **例子与问题：** 运行正确接受h、m/min等，帮助与stub写H/M并漏min；跟文档输入H/M会ValueError。
- **决定：** 同步 `_OutputMethods.isoformat` 的共享runtime说明及pldt.pyi三面Pldt/_SeriesNamespace/_ExprNamespace，准确列auto、hours/minutes/seconds/milliseconds/microseconds/nanoseconds和精确缩写h、m/min、s、ms、us、ns。
- **保留边界：** H/M仍拒绝，不用文档错字扩准入；Pydt继续成熟datetime.isoformat支持域。eager/Series返回pl.Series、Expr返回pl.Expr，准备／首错、空／全null非法选项、显示截取、ns/name/缺失保持，不为几段文字建生成框架。
- **验收：** 四处源叙述、三运行帮助面与实际词表对应；完整名／缩写eager和实际collect、大写在普通／空／全null均拒绝、类型／文档／安装stub同步。统计有docstring不能替代词表准确性。

## E. 同批状态快照与独立恢复边界

本板块与PR-015共享“验证同批条目”的原则，但准入不合并：Delta/Pydt/Configs严格codec保持；Pddt/Pldt默认业务容器按D02。真实用户状态协议不套默认格式。PR-008的业务复制选择也不等于默认状态验证。

<a id="pr-006"></a>
### PR-006：Delta校验并应用同一个私有浅副本｜P2，行为修正

- **例子与问题：** 默认业务状态先从源dict取keys校验，稍后从活源dict复制；t期间插入非法键可混入恢复字典。普通子类／真实并发即可，不依赖str hook，也未证明内存损坏。
- **决定：** 经既有格式准入后先做原本就需要的一次浅复制，在该私有副本校验并应用；优先直接遍历它而不另建keys列表。dict/slots共享解码边界一并保护，不加第二次复制／全锁／快照体系。
- **保留边界：** Delta exact dict／exact str等严格格式、版本／核心规范、真实setter／原异常、memo／自环／浅引用和17原生字段／hash不变。允许合法旧快照或非法新快照被拒，不能混批；不扩大codec或承诺业务副作用回滚。
- **验收：** 稳定合法／非法、固定次数／窗口t并发、普通GIL对照、dict/slots/完整形式及实际恢复／copy协议；所有窗口保留、不重试择优，3/6等观察不是发生率。正常小／大状态和失败性能／内存保护；非法输入先复制的成本不能称零。

<a id="pr-022"></a>
### PR-022：Pydt验证到捕获之间也固定同一批条目｜P2，行为修正

- **例子与问题：** dictionary验证后、处理较大slots时，外部线程插入非str键；稍后items重读并update，未验证键进入业务字典。普通CP313也已复现，不能限定NoGIL。
- **决定：** 按dictionary再slots原顺序，各自确认exact dict/None，再复用 `_state_storage.snapshot` 浅捕获、验证并应用同副本；两部分都合法才应用，不重读活来源。
- **保留边界：** Pydt仍拒真实dict子类，不扩D02。保已有业务属性合并、真实self.__dict__ getter/update、tuple items参数、setattr次序与原异常、浅引用及回调边界；原生九字段／tz/fold/hash、memo／别名／pickle保持，不全锁／深冻／回滚。
- **验收：** 固定竞争窗口、普通GIL与t、合法／非法dict和slots、双来源首错、回调修改来源、空输入和实际属性协议。前一次setter前固定条目的既有保护继续保留；完整恢复、copy/pickle和大状态成本须测。原关联N07应更正为N04的同批状态机制，旧文件保持。

<a id="pr-044"></a>
### PR-044：Pddt/Pldt默认状态外层按真实类型分流｜P3，行为修正

- **例子与问题：** 合法dict子类把显示__class__写成tuple或抛错，外层isinstance误分流／执行无关属性；同字典包进真实二元组可成功，内层快照能力已有。不是Pydt同样需接纳dict子类。
- **决定：** 只把两个apply的外层状态形状及dictionary/slots准入改为真实type／继承判断，复用 `_state_storage.snapshot` 的同批内置条目；不加hook检测、第二次isinstance、trusted或新框架。
- **保留边界：** 真实tuple子类、二元组长度／现有解包协议保持，不缩exact-tuple或重写tuple数据读取。保None、dict/slots顺序、核心键禁止、slot名、真实setter／异常／副作用、同memo／循环、日期owner与元数据；capture的object.__getstate__有独立职责。自定义setstate自行负责，Delta/Configs/Pydt各自codec不变。
- **验收：** 普通／被动／显示tuple／显示属性抛错dict，直接状态与真实二元组成对；不读虚拟class/keys/items/getitem，日期/name/unit/validity保持。非法形状／核心字段／slot、D02 setter突变／getter变化、协议／memo和Pydt拒绝控制保持；原N07关联同样更正N04。

<a id="pr-039"></a>
### PR-039：combine恢复时严格解码静态时钟精度｜P3，恢复边界修正

- **例子与问题：** 健康producer只产us/ns；独立恢复prepared资料的未知／空／ms内部标记却被当us，空／全null和显式输出unit也能漏过。不是已证明普通combine日期算错。
- **决定：** 在现有Prepared反序列化入口，用仅us/ns的私有枚举替任意String，chosen消费已验证角色；合法字段和值保持原形式。若采用小解析函数，也必须先于全部显式unit早退，不只改chosen默认else。
- **保留边界：** prepared.unit是静态时钟精度，只us/ns；公开combine(unit=...)是输出单位，ms/us/ns均合法。schema与worker各为独立解码入口，验证均保；不对正常eager Parts或逐行重复验证，不造迁移／计划协议／validator／模式。
- **验收：** us/ns、unknown／空／ms／缺字段，未给及显式ms/us/ns，普通／空／全null，schema和实际collect；合法尾数、同环境pickle／原生恢复保持。版本／未知字段、zone/declared/validity/clock范围、标量长度及最终精度容量仍检查，不能用另一精度错冒充本边界拒绝。

## F. 真实类型、整数角色及顺序协议

同一类的各入口仍按各自角色准入。下列局部门槛复用真实kind，不建立全库isinstance替换工程；实际Mapping的正式ABC注册关系、成熟委托和转换后新对象的判断继续有效。

<a id="pr-021"></a>
### PR-021：Pydt数字工厂拒bool不读虚拟__class__｜P3，边界修正

- **例子与问题：** 真实float子类／合法数值协议对象显示__class__为bool，三处isinstance门槛误拒绝或调用显示属性；普通fromseconds小数正确。
- **决定：** fromseconds复用已捕获kind，三入口按真实type/issubclass排Python bool与np.bool_，保普通int/float快路；仅修已定位门槛，不造显示身份适配。
- **保留边界：** fromseconds后续原生int/float及既有小数协议保持；fromtimestamp/utcfromtimestamp仍由成熟datetime支持／拒绝及index/float规则决定，不能统一先float或把Decimal/Fraction从seconds扩到timestamp。文本／真bool拒绝、转换次数、原异常、精度容量、tz和真实子类构造保持。
- **验收：** 原9项、门槛显示class零读取、真bool／NumPy／普通数值／真实协议、首错和子类构造，测完整工厂。刻意显示类边界不升级为一般数字错误。

<a id="pr-025"></a>
### PR-025：同义IndexInteger直接用Integer｜P3，结构整理

- **例子与问题：** IndexInteger::extract仅转调Integer::extract、包装同一i64；当前真实转换只有一次，没有额外校验或容量职责。
- **决定：** `_pydt_from_iso` 的year/week/weekday及 `_pydt_matches` 的expected四角色直接用Integer，删除IndexInteger及FromPyObject，不保别名层或新策略框架。
- **保留边界：** Python/NumPy整数、真实int存储、合法index一次及原异常；bool／float／文本拒绝，signed32端点／越界、字段范围／便利规则／首错保持。Integer/FieldIndex/WideInteger不同角色仍保留，fromdayofyear已用Integer只是邻接控制。
- **验收：** 四参数及_name_matches非文本等实际公开消费者，正常／非法／端点／原异常／回调次数、全调用点编译。包装可能已内联，不宣称消除两次转换或明显提速。

<a id="pr-026"></a>
### PR-026：频率分流用真实类型，业务偏移完整委托｜P3，边界修正

- **例子与问题：** 合法timedelta/DateOffset子类显示__class__为str，被自有频率分流当文本；普通频率正确。
- **决定：** 自有_range.frequency/rounding_step及Pldt范围／取整按真实type/issubclass；真实str／np.str_读存储一次。解析后offset仍用 `_NATIVE.get(type(offset))` 的精确真实类型，不能复用原字符串kind。
- **保留边界：** 精确标准偏移可进静态计划，真实业务偏移仍完整成熟委托，保返回／回调／原异常；不包装pandas内部isinstance、不要求其虚拟class读取归零。Pldt原本正确的timedelta范围快路保留；不扩大取整频率支持域。
- **验收：** 频率词表、日历日／24小时、DST、端点、单位、name/freq、空输入／首错／可选pandas及返回类型；普通／被动／显示子类成对。Pldt取整用正确.pldt.round而非原生round，探针用错不作产品缺陷。

<a id="pr-028"></a>
### PR-028：DST bool数组直达既有策略准备｜P3，边界修正

- **例子与问题：** 合法一维bool ndarray子类显示__class__为DataFrame时误拒绝，普通／被动数组正确。
- **决定：** Pddt表格过滤用已捕获真实type／继承；Pldt先按真实类型识别Expr，真实ndarray经现有维度／dtype检查后直接交 `_pldt_policies(ambiguous, nonexistent)`，不再做无关表格分类。
- **保留边界：** 原Rust一次准备、真bool、实际迭代／导出／原异常、独立mask及Expr快照；仍验证nonexistent。一维／完整位置／严格长度、长度1不广播、空选项、infer／标量／首错保持。Pddt可接受真实bool元素的object ndarray，Pldt该路径要求bool dtype，两个现有域不合并；nonexistent不变逐行列。
- **验收：** 普通／被动／显示子类的eager及实际Expr，mask长度、非法值／选项和来源保持；Expr长度错为既有ComputeError，不强改为eager ValueError。仅整列前分流，不新增逐行检查、中间数组或缓存。

<a id="pr-030"></a>
### PR-030：算术接纳真实C顺序协议，迭代只做一次｜P2，行为修正

- **例子与问题：** 一维等长容器仅实现整数位置__getitem__、以IndexError结束，Python可正常迭代；算术按hasattr(__iter__)却误拒绝。这是正常顺序协议。
- **决定：** 保已识别原生列、日期／时长／Delta标量、文本／字节排除；仅未知非列门槛用实际type iter槽或C顺序资格。持有type owner，复用公开PyType_GetSlot(Py_tp_iter)/PySequence_Check，之后沿现有一次try_iter和逐行准备。
- **保留边界：** 不以Iterable/Sequence ABC或PyO3 PySequence安全cast替真实C协议，不预转list／试读再读／手写type布局／永久缓存。__iter__=None、非iterator返回继续拒绝，真实TypeError/RuntimeError保同一异常，IndexError正常结束；标量不支持仍NI／成熟协商。
- **验收：** Delta／固定时长算术、日期相减及Pldt add_delta/sub_delta eager与Expr常量列；元素域、严格长度、首坏顺序、缺失、unit精度容量、owner／失败来源不改，普通/t的FFI安全均保护。Expr仍快照普通Delta字段、拒动态Python执行；不扩大元素类型。
- **已收窄范围：** 原date_difference探针是日期减法，不是命名diff。Pddt.diff、Pldt.pldt.diff和Expr.pldt.diff的同类目标读取本已正确，保其独立路径。新成功路径不能以旧快速拒绝作为等工作量基准。

<a id="pr-034"></a>
### PR-034：Pldt其余已定位角色复用真实类型和原生入口｜P3，一致性修正

- **例子与问题：** ndarray／Series子类刻意覆写显示class时，构造／工厂／字段／算术等残留分流误拒绝；普通和被动子类正常，不说成普遍不支持子类。
- **决定：** 已定位12入口及相关数值／日期工厂、combine、整数目标、算术／diff按type/继承，入口内复用kind；与PR-026/028共用门槛一并整理。转换换对象后重判新对象；Mapping正式ABC和PR-030顺序协议保持。
- **保留边界：** ndarray/Series走既有原生读取，dtype／维度／长度／validity／精度／容量／owner／必要快照不删，不加中转。原本拒的DataFrame/LazyFrame/Mapping/set仍拒；fromdatetime64不扩为Polars列。真实getter/iterator/Arrow导出／构造与异常／首错保持。
- **验收：** 两种来源的普通／被动／显示子类，12入口及fromdate/fromdatetime/fromdatetime64邻接，真实不支持输入，实际Lazy select/collect；自有分流不读显示class，成熟协议仍可有自身读取。不做全库机械替换或资格框架。

<a id="pr-041"></a>
### PR-041：from_unix_ms读真实int存储再运算｜P3，行为修正

- **例子与问题：** 真实int子类覆写__mul__使1毫秒变epoch、超界值被接受或抛无关异常；普通／被动整数正确。
- **决定：** 既有真实int且非bool门禁之后，用 `int.__index__(value)` 准备普通int一次，再沿现有乘法/timedelta/UTC标准datetime出口；不用int(value)或value.__index__，不检测hook／双算／为此单入口搬Rust。
- **保留边界：** 根helper仍int-only：Python int／真实子类可用，bool、NumPy整数、float／数字文本、仅index或int对象仍拒。返回标准datetime、timezone.utc，精确正负值及合法两端 `-62135596800000`、`253402300799999` 保持，邻接仍OverflowError。
- **验收：** 普通／被动／覆写mul/int/index子类的0、±1、两端、邻接及大整数，按存储值且这些hook零调用；原46测试、拒绝类型和错误上下文保持。to_unix_ms真实datetime／utcoffset／astimezone及负向取整不改；完整短调用要测新增基类读取成本，不承诺零开销。

## G. 时钟、范围、时区身份、DST与错误出口

<a id="pr-003"></a>
### PR-003：系统纳秒私有转换直接返回i128｜P3，结构整理

- **例子与问题：** 标准Duration最大纳秒量不足2**94，纪元前负值同样可容i128；system_nanos的i128容量错误不可能触发，当前时间结果正确。
- **决定：** `clock::system_nanos`直接返回i128，去无效try_from错误通道；同步删Pddt同义包装、Pldt私有时钟闭包虚假可失败返回及只为它服务的map_err/问号。不用unwrap，不机械把整条工厂／查询／combine的Result删掉。
- **保留边界：** duration_since纪元前分支和负号、非空一次取钟／空不取钟、ns、tz解析转换、size/内存及最终unit容量继续负责；只改真实共用该时钟的Pddt/Pldt，不扩Pydt另一时钟。
- **验收：** 纪元0、前后及亚秒、Duration极值数学证明、公开调用、空列、真实目标容量与时区错误。净整理可持平，编译器可能已消除旧检查；不把短源码写成提速证明。

<a id="pr-027"></a>
### PR-027：不同ZoneInfo同key不自动视为同规则｜P2，功能修正

- **例子与问题：** `ZoneInfo.from_file` 可用UTC文件而标key为Asia/Shanghai；与真正上海同key但规则不同。中午12点保钟表替成真上海应为04:00Z，反向为12:00Z，当前错误no-op可保住旧规则。
- **决定：** 共享same_zone先看同一对象身份；已证等值固定偏移保原判断；不同地区对象只有可信命名来源且实际能力无业务覆写时才按key等价。不能证明就不提前合并，不以一日偏移或几个样本证明全历史规则相同。
- **保留边界：** 复用既有Rust来源／实时能力检查，适当提取宿主共享小函数；不写TZif解析、全年比较、trusted框架或永久业务资格缓存，不使pandas-only Pddt依赖Polars。弱身份来源标记、真实回调／异常／锁边界保持。
- **验收：** file↔named两方向、同对象、普通named/no_cache／被动子类、MRO／实例遮蔽和业务协议；Pddt合法from_file aware来源及可表达目标仍按真实规则处理，不能套Pldt原生目标拒绝。无显式tz的混规则由既有冲突报ValueError，显式目标转换保时刻，replace保钟表；反查Rows／变换／范围等实际消费者，ns/unit/NaT/name/freq/owner及容量保持。原混合构造UTC tick本身正确，误接纳与替区错八小时须分开。

<a id="pr-031"></a>
### PR-031：成熟date_range一次准备端点carrier｜P3，结构整理

- **例子与问题：** 正常Pddt成熟委托准备中，start/end/carrier_unit三属性分别重算同一carrier；中间没有新业务回调或值改变。当前日期结果正确。
- **决定：** 私有接口一次给 `(start_tick,end_tick,carrier_unit)`，复用不可变Rust坐标和单位的一次证明；删被替代getter、冗余tick验证和私有pyi。Pddt调用既有 `_range_mature_units(metadata,inputs.unit,carrier_unit)`，删手工max；Pldt已一次carrier和第三参数，仅删外层重复max。
- **保留边界：** 两类候选单位顺序／容量不强行统一。临时当地carrier与最终UTC输出unit独立，us carrier／s输出继续保s；原生宽范围不强制成熟carrier。真实业务DateOffset完整委托及原异常，外部生成新数据后的DST／精度／容量出口仍有职责。
- **验收：** 起终点／显式unit和首错，periods0/1也验证，inclusive／反向／省略端点／normalize／ns/name/有效freq；临时us最终s、原生宽范围／成熟容量、真实异常身份及现有helper等价。不要为旧探针保私有旧名、加永久缓存或新框架；省准备不声称逐行倍率。

<a id="pr-032"></a>
### PR-032：DST marker读取原始时长，不借UTC us投影｜P3，一致性修正

- **例子与问题：** 受支持业务时区的dst返回真实1ns pandas Timedelta时，压us后成0；接近24h的合法值也可误拒绝。普通时区正常。
- **决定：** 从Pydt daylight提取只消费已读dst值的小核：None→-1，合法零→0，合法非零（含负DST）→1，按真实时长严格(-24h,+24h)。保Timedelta ns、标准timedelta快路，不用__bool__判非零、不新增强依赖。
- **保留边界：** Pydt一次真实回调并保返回原对象；Pddt查询／timedf传各自已读值，不重调、不新造datetime。固定区按现有准备时点缓存并区分未准备与已得-1，动态业务值不跨调用缓存。bool用marker>0，不能marker!=0。
- **验收：** naive／标准timezone含UTC为-1，ZoneInfo UTC为0，NaT整行缺失／bool False，空／全缺失不调DST，utctimedf有效行0且不调DST，宽固定区无datetime年份限制。合法亚us／负DST及真正±24h拒绝、回调参数／次数／异常／时长owner保持；UTC offset_us原始与us投影双范围检查不改，不扩Pldt任意Python时区执行域。错误行号由PR-033外层负责，小核不带行状态。

<a id="pr-033"></a>
### PR-033：错误冷路保本次可信行号及真实角色｜P2，诊断修正

- **例子与问题：** 第二行fromutc业务失败的异常本身保住，却无行号；round外层还可能把来源时区错标成合法freq失败。不是日期结果错或异常被吞。
- **决定：** 已有可靠行号后，整段逐行fromutc／当地转换／日历／行输出复用现有定位出口；利用item/text_item的group/index，仅失败冷路补齐本次活动位置元数据。外层更新公开entry时保留本次可靠位置，不重读或重调来源。
- **保留边界：** 不全盘认“内层字段优先”；dtobj→dt64等真实角色映射仍做。重抛旧异常时历史注记保身份但失活，本次另建活动注记；不从消息/result[1]字符串猜行，不造通用框架、成功路径上下文对象或永久状态。保原异常／args/cause/notes、首错、空校验、严重及次生失败。
- **验收：** 原九个fromutc失败、非法dst的可靠行号及正常控制，同异常带历史note再抛、嵌套位置／角色映射；真正公开入口和实际职责准确，不能重建业务异常。数值marker与错误定位分别验收，正常naive/UTC/固定区不新增逐行说明对象、扫描或回调。

<a id="pr-036"></a>
### PR-036：local服务共享首次成功身份，后端表示仍分工｜P2，功能修正

- **例子与问题：** Python local_timezone先在上海成功，TZ变UTC后Pldt native local_rules首次成功，两服务各缓存不同地区，可差八小时；始终同区的正常路径不受此描述。
- **决定：** 一个不可变“首次成功有效地区身份”，各后端从同身份派生Python ZoneInfo／Rust规则及各自合理缓存。未成功时按已有TZ/iana-time-zone发现候选，先验证本次实际需要的后端再发布；失败不占位、不回退UTC，可纠正后重试。原生请求不强制验证未用Python后端，host成功前不能只凭Rust可构造就锁死身份。
- **竞争与失败：** 只发布首个成功身份；其它初始化若先胜，当前调用必须取得赢家的后端表示再返回／填host缓存，不能缓存或返回输家。已有身份后一后端不可用，按该后端原错失败，不能另选新地区。不跨业务回调全锁、不另造平台探测器／策略框架。
- **保留边界：** 导入不探测，worker不进Python／逐行发现；空／全null立即入口和显式aware/UTC/固定区原捷径保持。省略tz的fromtimestamp Expr按E02在创建时捕获local，即使未来数据为空也允许该次准备；collect/chunk不重探测或取钟。
- **验收：** host/native/expression_first，上海↔UTC、未变TZ、两后端首次失败重试、已有身份后单后端不可用、确定性不同候选赢家／输家、真实collect及按需边界。限消费本库local的Pydt.astimezone/Pddt/Pldt等；继承Pydt.timestamp仍datetime原描述符及系统协议，不顺带重写。保原异常／cause、精度／元数据／owner，不承诺Python/Rust不同tzdb所有历史规则逐字一致；同区并发控制不代替竞争候选验收。

<a id="pr-037"></a>
### PR-037：timezone纯Rust错误复用finish::Failure｜P3，结构整理

- **例子与问题：** 当前已核对错误类别／说明／位置正确；timezone::Failure重复表示finish::Failure已支持的三类原生错误及两个出口。
- **决定：** timezone直接导入finish::Failure及既有From<ZoneError>；可靠行号用 `Failure::from(error).at(row)`，无可靠位置就不加。删除本地结构、转换和python/polars重复方法，保meta/execute判断与外层包装，不新建异常层级或统一错误服务。
- **保留边界：** Python立即入口保TypeError/ValueError/OverflowError、完整公开消息／args／可靠位置；Expr仍ComputeError及批内可靠行号，不造全局行号。只合并纯ZoneError，不扩PyErr／严重错误／真实回调／完整pandas委托。
- **验收：** 普通／空／全null、DST策略、精度容量、target/base角色及首错／异常cause保持；成功和代表错误完整公开调用保护，含多chunk／不同批次行位置。zones::error仍有input/policy消费者，不连删；与PR-035同文件单位整理协调，保有效位和owner。共享String错误构造成本须验证，不从基线绿推候选绿。

## H. 原生列遍历与名称所有权

<a id="pr-035"></a>
### PR-035：复用同语义原生遍历和单位映射｜P3，结构整理

- **例子与问题：** operations/arithmetic等本地visit副本与已有共享遍历同义；当前结果正确，未证明一次公开调用重复扫列或已退化。
- **决定：** operations两处visit_source改input::visit_nanos并删副本；arithmetic的for_source唯一calculate消费者也复用它，dynamic真实业务回调接线不动。periods::snap_grid保push／网格／错误／出口，用input::visit_ticks替重复枚举；timezone直接复用input::epoch_unit。
- **保留边界：** Snap按当前tick，不为统一增加ns换算；Date按既有signed32天→ms职责。保入口dtype/unit、变换闭包、两policy、builder、Date/Datetime/ms/us/ns/ns尾数、独立validity／有效MIN、多chunk顺序／位置、owner／必要快照与独立输出。不造traits／动态派发／访问器框架、Vec、中间列、unsafe或依赖，已有无null快路可复用。
- **验收：** 保first_output_error延迟出口：先完成日历／时区变换再选最终输出错误，不能较早pack错提前遮住较晚真实计算错。schema/execute独立边界、字段／真实回调／原异常、最终精度容量、source/name/unit/tz、空／全null保持；Pldt eager及实际Expr、真实时间／边界／错误优先级控制。净合并有可靠退化仍须分析，不因“共享”自动接受。

<a id="pr-038"></a>
### PR-038：Pldt名称一次读真实文本，保护copy来源｜P2，行为修正

- **例子与问题：** 特殊str子类的真假／比较覆写可使部分工厂丢非空name或让命名copy修改来源。实际丢名例须用已复现的NumPy日期数组分支；普通日期文本列表简写本已正确，不沿用错误泛化。日期tick通常不受本项影响。
- **决定：** 现有_name保None／exact str快路；真实合法str子类含np.str_用 `str.__str__(value)` 准备exact存储文本，非str仍TypeError。后续默认／真假／比较／输出复用同值，不用str(value)、不检测hook或双算、不加缓存／模式／锁。
- **保留边界：** None继承来源、显式空名、来源getter时点／原异常与普通Series原生owner不变。真实copy/deepcopy/reduce仍一次实际选择、外部返回／同memo／别名／循环；业务返回source自身合法，不能强制新对象。
- **来源保护与验收：** 保回调后result-is-source和 `pl.Series.name.fget(source)` 检查，不提前缓存source名。同存储名允许，异名ValueError且库不额外改来源；真实回调自身副作用不承诺回滚。15入口名称矩阵、普通／np.str_／真假比较覆写、空/非空、typed/Object/String、None/空名优先；浅／深自返回、外部返回、setter异常、回调后当前名、memo及日期/unit/validity/owner一起验证。
- **类间边界：** Pddt任意合法hashable name（含tuple）和完整继承的Polars命名接口不改，Pldt自有string-name规则不机械套给上游或其它类。子类一次普通str构造成本须测，不承诺零开销。

## I. 失效兼容、无消费者定义和已排除条件

<a id="pr-010"></a>
### PR-010：删除不适用的NumPy1导入回退｜P3，错误传播修正

- **例子与问题：** 健康NumPy调用正常；冷准备现代模块导入抛ModuleNotFoundError，name=None会被TypeError覆盖，现代模块名会误入旧路径而显示ABI ImportError。受控故障不等于健康包失败率或真实ABI不兼容。
- **决定：** 当前最低NumPy2.5.3，直接导入 `numpy._core._multiarray_umath` 并传播原异常；删除NumPy1旧路径、为回退读取name的逻辑及旧注释，不加错误包装、兼容模式或新依赖判断。
- **保留边界：** 真实capsule/type/owner、热缓存、有限重入、成功发布、失败后同进程可重试保持；不永久缓存故障为缺失，不重做整个NumPy适配。当前已复验解除故障可返回1，不附加未证实的半初始化／失败缓存缺陷。
- **验收：** 正常、name=None、现代模块名、嵌套依赖名，按成功值或同一原异常对象判定；解除故障重试、普通/t首次准备／重入／多线程、NaT／单位倍数／精度／容量／真实类型。临时importer只在独立进程finally恢复，完整冷热公开调用保护，不宣称已提速。

<a id="pr-023"></a>
### PR-023：删除Pydt无消费者定义，保活跃Rust内核｜P3，结构整理

- **例子与问题：** 当前公开入口已走native；pydt.py的_DATE_DESCRIPTORS/_TM_KEYS无读者，_datetime_value无调用者，_pydt_lookup_optional仅定义／注册／私有声明，无产品或测试消费者。
- **决定：** 按核实引用清单删上述定义及未用timedelta/_tzinfo/_pydt_lookup/_pydt_from_calendar导入；删_datetime_value后清其独有_pydt_carrier Python绑定。删_lookup_optional函数／注册／私有pyi及文档清单，不为私有旧名建兼容层。
- **保留边界：** Rust _pydt_carrier仍用于真实时区／时刻比较／relativedelta协商，_pydt_from_calendar与lookup_selector仍活跃；Pddt同名_TM_KEYS有消费者。_UNSET/_BOOL_TYPES/_boolean、真实字段／子类／异常／可选依赖保持，不以Python导入未用推Rust无用。
- **验收：** 静态残留和真实Rust消费者、注册／pyi／安装载荷／文档同步；工厂、状态、时区、子类、名称查询和可执行例子。旧声明数量不是保死代码理由；普通日期路径不经旧层，不能宣称日期提速或已测导入／二进制收益。

<a id="pr-024"></a>
### PR-024：只删六处同值已排除的后置判断｜P3，结构整理

- **决定与例子：** Pydt季度part已经optional_field限1..3，直接用part、去min(3)，0/4仍原入口拒；边界查询clock且kind=9已True，删后续重复9；Snap us/ns已原对象早退，删死步长，不让未知单位落默认毫秒。Pddt component_range只在Some越界出错，删内层None并保实际文字；日期操作数最后Date分支复用已捕获aware与zone.is_some，删同值重复判断。Pldt execute的read_targets成功后同Vec长度重复判断可删。
- **保留边界：** Pydt最小精度、clock=false拒时钟单位、名称／未知单位和时区条件；Pddt None保留、字段范围／上下文、空列标量date_domain、混合逐行、NaT次序以及真实callback新结果验证；Pldt每读一行push含缺失，首个Series长度检查、标量长度1、独立插件/schema边界保持。
- **错误顺序：** 原生String Series目标先native长度再解析文本；Python列表在_diff_target/_pldt_diff_objects已先解析元素，双错可先ParseError。只删native已成功后的同Vec长度复核，不把“长度优先”强加普通列表，不重新设计公开错误顺序。
- **验收：** 上述六处各保合法／非法／None／空／NaT／同值控制，补原生列与列表双错成对及实际Expr。已准备本地值之间无新回调才可删，不推成所有时区／长度检查都重复，不新增checked/trusted参数或策略框架；功能、precision/unit/validity/owner/DST/fold/周期不变。

## J. 测试敏感性、证据归属与CI触发

<a id="t-002"></a>
### T-002：C2错链已勘误，实际Pldt探测及原成本归属保持｜P3，已收口

- **事实：** 原采用报告C2指到Pddt prepare不准确；ProductReady及开发复盘已有明确更正。本项不再作为待修产品bug或新性能失败。
- **决定：** 后续引用实际Pldt `_text_eager` → `rust/pldt/text.rs::_pldt_text_needed`。仅default非None且普通文本路径，原生String的any遇首个非缺失文本即停；不是逐字段判断某文本缺年份。
- **边界与验收：** 原C2/O04保留实现决定不变，粗成本归rc14开发观察，不改署final04。M053是列表输入的邻接保护，不改称原生String探测。保历史报告、O04及负面／指纹；新勘误能定位真实语义和对象即可，不修一个想象的产品／工具、不重开优化或采集。链接存在不能替代语义正确。

<a id="t-003"></a>
### T-003：两处ISO拒绝测试检查ValueError家族｜P3，工具修正

- **例子与问题：** 八种非法ISO文本当前健康产品均ValueError；两处测试只raises(Exception)，临时换成无关RuntimeError也绿，说明断言不敏感，不说明当前产品自然报错不对。
- **决定：** 仅将 `tests/pddt/test_factories_state.py` 的test_fromisoformat_rejects_non_iso_or_invalid、test_iso_only_rejects_nonexistent_week_or_ordinal_day改raises(ValueError)，保八文本参数及合法子类；必要时核简短公开entry/角色，不锁整段措辞。
- **边界与验收：** 正常八条绿、独立进程无关RuntimeError时八个真实测试体须红、finally还原后绿；保日历／基本／周历／年内日／单字符／ns/unit合法控制。不改产品迎合断言、不把真实业务原错统一成ValueError，不机械替另外三处Exception+match或建全库mutation框架。无产品运行成本，故障探针退出0不是修正后的测试已通过。

<a id="t-004"></a>
### T-004：Pydt demo批准差异也必须核独立预期｜P3，工具修正

- **例子与问题：** `_show(...,difference=...)`仅打印批准说明，fromdate改成RuntimeError、错误年2025或fold1仍可正常结束；正常产品／demo正确，不否认旧正常执行。
- **决定：** 为demo/pydt.py现18处difference调用给独立新版预期，检查同一次已捕获Rust返回／异常。结果核返回类、真实日期／时钟／tz/fold/precision；规定拒绝核错误家族及必要角色。断言在宽Exception展示捕获之外传播，先验证再展示／计时；计时意外错误也不归批准，断言不进计时循环。
- **边界与验收：** 不重调一次代替证明、不从现结果生成答案、不要求和旧CyTimes相同。借Delta rust_expected局部思路，不复制大框架；18分支都有答案，正常通过，fromdate三类受控错误必须失败，还原后恢复。runtime指定oracle解释器／native守卫、四demo选择、真实业务异常和历史记录保持，不到其它环境装对照依赖或绕守卫。短计时仍探索，不升格正式性能；现动态故障只验Date input，不冒称18分支全注入。

<a id="t-005"></a>
### T-005：final04准备合同旧摘要已勘误，原数据不改｜P3，已收口

- **事实：** 历史合同candidate=final03、total_comparison_records=284、current_model_confirmation指final03；同时required_comparisons=340、source_identity与12组axes实际final04。三个顶层旧标签残留真实，但不单凭它推定跨包转记。
- **决定：** 沿用新报告既有勘误；四真实消费者按axes、显式final04模型、配置、分发/native选取，未发现旧摘要驱动数据选择。未来新合同的产物／模型／数量从同一实际选定集合填写，历史模型单独标来源，不为此建设生成框架。
- **边界与验收：** 保旧合同、模型、hash/raw和全部负面；勘误能沿source/axes/config/sample追到实际对象。原325PASS/12INC/3FAIL和产物取舍保持，不转未来；156154成员／6120控制对复算是引用原同产物V05，不冒称本次新算。现68配置／18native／4消费者／8组header/raw的身份核对不等于新计时。不改产品／测量模型、不重开采集。

<a id="t-006"></a>
### T-006：根README变化触发既有main/full｜P3，CI工具修正

- **例子与问题：** main push只更正根README安装说明，或README加其它已忽略文档，当前paths-ignore全部匹配而不跑CI；README却是METADATA正文和sdist生产输入。
- **决定：** 只从ci.yml的push.paths-ignore删除根README.md，保其它现行忽略路径；注释准确限定不改变分发载荷的记录。复用build.yml/full，不新增workflow、路径模拟器或重复构建框架。
- **边界与验收：** README-only/README+docs普通main push应full，docs-only仍忽略，README+Rust仍full；PR pilot、手动full/pilot、tag唯一发布、同批已测产物、精确提交与完整matrix闸门不变。手动full可补缺但不使默认表正确，旧head成绩不代新head；没有证据表明已经绕过发布或错发包。
- **证据与代价：** 当前配置＋[GitHub paths-ignore规则](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onpushpull_requestpull_request_targetpathspaths-ignore)＋四本地路径控制，只证明触发推断，未执行远端Actions。修正无库函数运行成本，增加README-only完整CI工作量／等待；未测远端时长或费用，不重采产品性能。

## 3. 合并后的依赖与独立职责

归为同一板块不表示必须捆成一次大重构。下列依赖属于已经确认的处理关系，其余实施次序和切片预算在后续计划中安排。

| 相关项 | 统一处理的部分 | 仍须独立保留与验收 |
|---|---|---|
| PR-006/015/022/044，关联PR-008 | 同批浅条目、已有存储／重建工具 | 各类codec准入、真实业务协议和同memo；PR-015的B3回调后live复核 |
| PR-018 → PR-020，关联PR-019 | 先稳定Configs结构，再测删除miss的独立增量 | 不能把已删ext_order/generation的收益重算给PR-020；upper/title及名称长度索引保留 |
| PR-016 → PR-017，关联PR-013 | 先分清类型准入，再接Python码点输入 | 专用ISO与strptime/strftime语法不同；Polars UTF-8域和L011不被扩大 |
| PR-021/026/028/034/041，关联PR-030 | 已定位自有门槛复用真实type／存储，重合位置只编辑一次 | 数字工厂、int-only helper、DST mask、真实C迭代、Mapping和成熟委托各自支持域 |
| PR-032/033/037 | 共享时长语义、既有定位／finish出口 | dst数值合法性、可信活动行号、纯Rust错误转换是三个职责，不以一个通过替其它通过 |
| PR-027/036 | 已有时区来源能力、小核与服务 | 同key等价判断不是local身份发布；Pddt真实时区与Pldt原生目标域不同 |
| PR-031/035/037 | 同文件或准备／遍历／出口中减少重复 | 成熟端点carrier、原生宽范围、延迟输出首错与独立外部输入边界不混并 |
| PR-042/043/045、T-003/004/006 | 同步准确声明、独立预期和适用资格触发 | 文档正确不等于产品已修、demo绿不等于正式性能、静态触发不等于远端CI已通过 |

## 4. 明确不在这50项批准中的扩展

**L011仍是范围外未决规则，不是第46个产品缺陷，也没有被本次50项同意自动批准。** 当前记录仅确认：U+001C—U+001F四码点在Python str.isspace与Rust char::is_whitespace的归属不同，影响自有strptime空白匹配。可以选择对齐Python，或保Rust集合并明确差异；现有材料未见用户最终选择。本次不改谓词、不新增公开模式、不将PR-017的字面量码点修正扩大为它的决定。它不阻塞本文50项收口，后续若要改变产品规则须另明确。

不自动扩展支持域、迁移旧pickle、修改依赖、实现任意Python业务时区worker、重写继承pandas/datetime/Polars功能、重采历史全矩阵或进行发行。已经确认的STR原文、Pddt构造/parse的freq、from_parserinfo词条、Delta等值协商按现行依据保留，不重复开题。

本文全部未来验收要求均为实施后的判定条件；本轮没有实现候选，没有候选功能／性能／包通过结论。现有正确控制、历史PASS和本文覆盖检查不能替代修复验收。

## 5. 原编号、源码和证据导航

下表将原50个编号逐一映射到本文。源码行号和证据属于本次核验基线；实施改变行号后应在新交付证据中更新，不修改历史原件。每项完整批准条款及其原始运行、失败恢复和限制保留于固定输入与原探针；本文第2节共同要求与相应项共同组成完整处理条件。

| 原编号 | 最终板块 | 处置 | 批准条款数 | 源码／资料 | 核验依据 |
|---|---|---|---:|---|---|
| [PR-001](#pr-001) | A | 行为修正 | 6 | [calendar.rs:248](/Users/jef/ResilioSync/code/rsTimes/rust/calendar.rs:248) | [原核验](../tasks/evidence/product-ready-review-20261112/R01/calendar-cancellation-313.json) |
| [PR-002](#pr-002) | A | 行为修正 | 6 | [epoch.rs:618](/Users/jef/ResilioSync/code/rsTimes/rust/epoch.rs:618) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-002-probe-01.json) |
| [PR-003](#pr-003) | G | 结构整理 | 6 | [clock.rs:5](/Users/jef/ResilioSync/code/rsTimes/rust/clock.rs:5) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-003-probe-01.json) |
| [PR-004](#pr-004) | B | 条件候选 | 6 | [prepare.rs:125](/Users/jef/ResilioSync/code/rsTimes/rust/delta/prepare.rs:125) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-004-probe-01.json) |
| [PR-005](#pr-005) | B | 结构整理 | 6 | [runtime.rs:168](/Users/jef/ResilioSync/code/rsTimes/rust/delta/runtime.rs:168) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-005-probe-01.json) |
| [PR-006](#pr-006) | E | 行为修正 | 7 | [state.rs:275](/Users/jef/ResilioSync/code/rsTimes/rust/state.rs:275) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-006-probe-01.json) |
| [PR-007](#pr-007) | A | 行为修正 | 6 | [boundary_count.rs:46](/Users/jef/ResilioSync/code/rsTimes/rust/boundary_count.rs:46) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-007-probe-01.json) |
| [PR-008](#pr-008) | B | 行为修正 | 7 | [delta.rs:697](/Users/jef/ResilioSync/code/rsTimes/rust/delta.rs:697) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-008-probe-01.json) |
| [PR-009](#pr-009) | B | 结构整理 | 6 | [interop.rs:730](/Users/jef/ResilioSync/code/rsTimes/rust/interop.rs:730) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-009-probe-01.json) |
| [PR-010](#pr-010) | I | 行为修正 | 6 | [numpy_scalar.rs:81](/Users/jef/ResilioSync/code/rsTimes/rust/numpy_scalar.rs:81) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-010-probe-01.json) |
| [PR-011](#pr-011) | B | 行为修正 | 6 | [protocol.rs:682](/Users/jef/ResilioSync/code/rsTimes/rust/protocol.rs:682) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-011-probe-01.json) |
| [PR-012](#pr-012) | C | 结构整理 | 7 | [core.rs:113](/Users/jef/ResilioSync/code/rsTimes/rust/parser/core.rs:113) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-012-probe-01.json) |
| [PR-013](#pr-013) | D | 行为修正 | 7 | [iso_factory.rs:90](/Users/jef/ResilioSync/code/rsTimes/rust/parser/iso_factory.rs:90) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-013-probe-01.json) |
| [PR-014](#pr-014) | C | 行为修正 | 6 | [scan.rs:589](/Users/jef/ResilioSync/code/rsTimes/rust/parser/scan.rs:589) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-014-probe-01.json) |
| [PR-015](#pr-015) | C | 行为修正 | 6 | [config.rs:1413](/Users/jef/ResilioSync/code/rsTimes/rust/parser/config.rs:1413) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-015-probe-01.json) |
| [PR-016](#pr-016) | D | 行为修正 | 5 | [pddt.py:3498](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pddt.py:3498) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-016-probe-01.json) |
| [PR-017](#pr-017) | D | 行为修正 | 6 | [strftime_output.rs:37](/Users/jef/ResilioSync/code/rsTimes/rust/strftime_output.rs:37) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-017-probe-01.json) |
| [PR-018](#pr-018) | C | 结构整理 | 6 | [config.rs:26](/Users/jef/ResilioSync/code/rsTimes/rust/parser/config.rs:26) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-018-probe-01.json) |
| [PR-019](#pr-019) | C | 结构整理 | 6 | [config.rs:711](/Users/jef/ResilioSync/code/rsTimes/rust/parser/config.rs:711) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-019-probe-01.json) |
| [PR-020](#pr-020) | C | 条件候选 | 6 | [config.rs:1024](/Users/jef/ResilioSync/code/rsTimes/rust/parser/config.rs:1024) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-020-probe-01.json) |
| [PR-021](#pr-021) | F | 行为修正 | 5 | [pydt.py:513](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pydt.py:513) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-021-probe-01.json) |
| [PR-022](#pr-022) | E | 行为修正 | 6 | [pydt.py:3463](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pydt.py:3463) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-022-assessment-01.json) |
| [PR-023](#pr-023) | I | 结构整理 | 6 | [pydt.py:7](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pydt.py:7) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-023-probe-01.json) |
| [PR-024](#pr-024) | I | 结构整理 | 7 | [pydt.rs:2548](/Users/jef/ResilioSync/code/rsTimes/rust/pydt.rs:2548) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-024-diff-path-assessment-02.json) |
| [PR-025](#pr-025) | F | 结构整理 | 5 | [pydt.rs:18](/Users/jef/ResilioSync/code/rsTimes/rust/pydt.rs:18) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-025-probe-01.json) |
| [PR-026](#pr-026) | F | 行为修正 | 6 | [_range.py:169](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_range.py:169) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-026-rounding-assessment-02.json) |
| [PR-027](#pr-027) | G | 行为修正 | 7 | [common.rs:96](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/common.rs:96) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-027-assessment-01.json) |
| [PR-028](#pr-028) | F | 行为修正 | 6 | [pddt.py:140](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pddt.py:140) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-028-assessment-01.json) |
| [PR-029](#pr-029) | A | 结构整理 | 6 | [factory.rs:265](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/factory.rs:265) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-029-assessment-01.json) |
| [PR-030](#pr-030) | F | 行为修正 | 7 | [operands.rs:51](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/operands.rs:51) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-030-assessment-01.json) |
| [PR-031](#pr-031) | G | 结构整理 | 6 | [range.rs:282](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/range.rs:282) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-031-assessment-01.json) |
| [PR-032](#pr-032) | G | 行为修正 | 6 | [queries.rs:100](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/queries.rs:100) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-032-assessment-01.json) |
| [PR-033](#pr-033) | G | 行为修正 | 6 | [queries.rs:88](/Users/jef/ResilioSync/code/rsTimes/rust/pddt/queries.rs:88) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-033-assessment-01.json) |
| [PR-034](#pr-034) | F | 行为修正 | 6 | [pldt.py:217](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:217) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-034-assessment-01.json) |
| [PR-035](#pr-035) | H | 结构整理 | 7 | [operations.rs:252](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/operations.rs:252) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-035-assessment-01.json) |
| [PR-036](#pr-036) | G | 行为修正 | 8 | [_localization.py:16](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_localization.py:16) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-036-assessment-01.json) |
| [PR-037](#pr-037) | G | 结构整理 | 6 | [timezone.rs:41](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/timezone.rs:41) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-037-assessment-01.json) |
| [PR-038](#pr-038) | H | 行为修正 | 7 | [pldt.py:134](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:134) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-038-assessment-01.json) |
| [PR-039](#pr-039) | E | 行为修正 | 6 | [combine.rs:736](/Users/jef/ResilioSync/code/rsTimes/rust/pldt/combine.rs:736) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-039-assessment-01.json) |
| [PR-040](#pr-040) | A | 结构整理 | 6 | [pydt.rs:2100](/Users/jef/ResilioSync/code/rsTimes/rust/pydt.rs:2100) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-040-assessment-01.json) |
| [PR-041](#pr-041) | F | 行为修正 | 6 | [__init__.py:65](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/__init__.py:65) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-041-assessment-01.json) |
| [PR-042](#pr-042) | D | 声明／文档 | 5 | [_native.pyi:696](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_native.pyi:696) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-042-assessment-01.json) |
| [PR-043](#pr-043) | D | 声明／文档 | 5 | [pldt.py:1718](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:1718) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-043-assessment-01.json) |
| [PR-044](#pr-044) | E | 行为修正 | 7 | [_pddt_state.py:48](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/_pddt_state.py:48) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-044-assessment-01.json) |
| [PR-045](#pr-045) | B | 声明／文档 | 7 | [DeltaAPI.md:27](/Users/jef/ResilioSync/code/rsTimes/docs/DeltaAPI.md:27) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/PR-045-assessment-01.json) |
| [T-002](#t-002) | J | 已勘误收口 | 5 | [pldt.py:273](/Users/jef/ResilioSync/code/rsTimes/src/rstimes/pldt.py:273) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/T-002-assessment-01.json) |
| [T-003](#t-003) | J | 工具修正 | 5 | [test_factories_state.py:33](/Users/jef/ResilioSync/code/rsTimes/tests/pddt/test_factories_state.py:33) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/T-003-assessment-01.json) |
| [T-004](#t-004) | J | 工具修正 | 6 | [pydt.py:38](/Users/jef/ResilioSync/code/rsTimes/demo/pydt.py:38) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/T-004-assessment-01.json) |
| [T-005](#t-005) | J | 已勘误收口 | 5 | [final04-scope340-preparation-contract.json:432](/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/review-triage-fix-30h-20261111/Q06/final04-scope340-preparation-contract.json:432) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/T-005-assessment-01.json) |
| [T-006](#t-006) | J | 工具修正 | 5 | [ci.yml:8](/Users/jef/ResilioSync/code/rsTimes/.github/workflows/ci.yml:8) | [讨论核验](../tasks/evidence/product-ready-discussions-20261113/T-006-assessment-01.json) |

总计50个独立编号、304条批准条款；其中两个纯性能候选和两个已勘误收口事项按各自状态保留。编号不因板块重排改变。

## 6. 本次整理的交付与使用边界

本次完成的是决定归并、编号／条款／证据核对及原审查作者复核prompt，不是实施计划、产品修复或新版本采用。180分钟仅为本次文档任务预算，不是下一轮修复或独立复核预算；不沿用历史合理approve、性能例外或发布授权。

后续先由原审查Agent独立评估这些决定是否理解正确、方案是否足够直接、边界和验收是否完整，再据最终确认的行为要求制定实施计划。复核所需材料与交付形式见 [独立复核prompt](../tasks/ProductReady最终决定独立复核Prompt-20261113.md)。本Agent没有启动或咨询子Agent。

机械覆盖检查、逐条内容复核记录和原工作保持性见 [本次整理证据](../tasks/evidence/product-ready-final-decisions-20261113/ledger.json)；这些检查只验文档，不把任何未实施方案写成已通过功能、性能或分发验收。
