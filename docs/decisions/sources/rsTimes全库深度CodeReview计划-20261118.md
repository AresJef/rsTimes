# rsTimes 全库深度 Code Review 计划

**2026-11-18，上海。状态为规划完成，正式审查待启动。** 本计划与[现行产品要求与验收标准](../docs/rsTimes现行产品要求与验收标准-20261118.md)配套。审查的目标是给出可以用于产品决策的结论：哪些公开能力经过验证，哪些实现破坏契约，哪些复杂度可以移除，哪些检查确有职责，以及哪些性能结论有同产物的证据。

**建议给未来的单人正式审查安排 64 个有效小时**，其中必做步骤 60 小时、定向补证余量 4 小时。这个估算包括正式启动后的准备、阅读、验证、必要的本机采集和报告。当前交付仅含两份规划文档；本次资料整理单独计时。新审查的 T0、总预算和执行权限由届时的启动指令确定。

## 1. 起点、规模与审查方法

规划时以采用记录、实际根源码和冻结清单三方定位。根目录和冻结目录均匹配全部 137 项生产输入，主环境 CP313 native 文件也匹配。当前目标是 `ProductReady-ICR/final01`，物理目录名 `candidate01`；同名包版本 `0.2.0b3` 还对应其它历史产物。正式首步重读当时的采用记录，若已更新，保留本文快照并重新绑定变动的文件、规则和测试。工作区已有未提交内容，直接以 Git HEAD 做全库审查会选错代码。[当前采用](../AGENTS.md#L5) · [生产清单](../tasks/evidence/product-ready-icr-fix-20261115/candidate01-source.json) · [实际环境索引](../tasks/evidence/product-ready-icr-fix-20261115/P05/installed-views/runtimes.json)

| 规划时实点的范围 | 为什么影响时间预算和检查方式 |
|---|---|
| `rust/` 下 96 个 .rs、57,161 行，根 `build.rs` 另 55 行 | Rust 含生成的 8,429 行 CLDR 数据。手写代码逐文件阅读；生成数据核来源、哈希、编码、查表和独立样例。不能用生成数据行数估算同等人工审读时间。 |
| `src/rstimes/` 有 17 个 .py、16,990 行，9 个 .pyi、22,269 行；另有 CLDR 来源 JSON 和 py.typed | `pldt.py` 单文件 8,286 行，`pldt.pyi` 11,658 行，含说明、同名方法及重载。按公开宿主＋方法＋结果角色拆开，对齐实现和声明；同名方法不能只勾一次。 |
| 137 项组成是 96 个 Rust 模块、28 个 Python 包文件、13 个根构建/元数据/许可输入 | 逐文件建清单；另外枚举未列入 manifest 却在产品树中的文件，以及 wheel 中实际安装的包文件。当前盘点未见清单外的 .rs/.py/.pyi/.json/py.typed 产品文件。 |
| 测试有 262 个自有 .py（含 16 个 typing 文件）；工具 26 个自有 .py，benchmarks 有 32 个 .py；另有 4 个 workflow、一个本地 action、四个 demo 和其选择器 | 逐件判明它能证明的范围。优先检查案例选择、skip/负例、基准结果消费与安装身份。历史 CSV、原始轮次、第三方 node_modules、对照源、多个冻结副本按来源建索引，避免把副本重复计入产品分母。 |

**独立性。** 首先按需求与真实公开入口写最小可观察预期，沿调用图追到输出及失败路径，然后对照现有测试及历史报告。一个已经修过的地方可以再次发现问题，一个曾被报告的问题也可以有保留理由。公共入口、每个手写产品文件和每个可达的本地边界都要有去向。历史 50 项/304 条用来查漏、去重与识别边界，不能充当审查范围或本轮通过凭证。

审查分三个结果层次。**产品符合性**回答行为、精度、所有权和协议；**实现质量**回答同义行为是否直接复用、重复是否真的产生工作；**证据与交付**回答运行、性能、分发和对外承诺究竟覆盖了什么。工具、文档和过程问题单列。严重性与证据强度分别判断。

规划采用的本机 skills 有明确分工。`code-review-and-quality` 用于将正确性、架构、可读性、安全和性能归到同一条实际调用链；`code-simplification` 用于判明删掉一个分支后谁接手它的职责；`rust-best-practices` 用于借用、释放、FFI 与错误边界；`noise-resilient-benchmarking` 用于冻结比较及有限补证；`budgeted-project-planning` 用于步骤、单一台账与收尾。具体产品行为和门槛沿用本项目明文决定。

## 2. 全库分工到文件和调用者

下表是按当前代码拆出的阅读路线。执行时展开为逐文件记录。一个文件可在多条调用链作为证据，文件完成度只计一次。每个手写产品文件须记录“完整阅读”；仅阅读了某个函数、只检索符号或只运行了测试，各记其实际状态。

| 责任面 | 逐文件展开的范围 | 从公开入口追到的终点 |
|---|---|---|
| 包入口、错误、构建与可选能力 | 根 `build.rs`、Cargo/pyproject/toolchain/lock、README 和许可；`rust/{lib,batch_shape,error_context,python_cache,serde_values}.rs`；Python `__init__,_optional,errors` | 根导出与懒加载 → native 注册、例外类身份和 capability 初始化 → 最终错误/真实可选依赖缺失；编译期按目标 Python 生成 Unicode 表 → 安装版本可用的字符语义。 |
| Delta、复制、协议与外部适配 | `rust/{delta,bulk,protocol,interop,state}.rs` 和 `rust/delta/{prepare,fixed,value,runtime}.rs`；Python `delta,_class_protocol,_state_storage` | 构造、字段、算符、eq/ne、协议方向、copy/deepcopy/pickle → 准备与规范值 → 普通/GIL 或 t 槽位 → 结果对象、业务状态或 `NotImplemented`。沿同一值核反查 Pydt/Pddt/Pldt 调用者。 |
| Parser、Configs、数字/纪元 | `rust/{parser,numeric,numeric_epoch,numpy_scalar,epoch,date_input}.rs`、`rust/parser/` 全部 14 文件，Python `parser`、根 Unix 毫秒 API | 日期文本和原生输入、目标工厂、独立数值文本、词表编辑/还原；含 `config.rs` 中嵌入的 Python `from_parserinfo`。追 eager 真实回调与无 Python 的 Expr 快照。 |
| 共享日历、日期输入输出、格式与时区 | `rust/{civil,calendar,calendar_query,date_parts,date_transform,clock,period,precision,boundary_count,local_infer,host_zone,range_calendar,range_frequency,range_generate,temporal_operand,temporal_output,temporal_target,temporal_zone,strftime_plan,strftime_output,localization,localization_data}.rs`；Python `_formatting,_range,_localization` 及 CLDR 来源 JSON | 日期转序数、ISO 周、宽年、经过时长、diff、取整、日历范围、时钟与文字输出。给每个共享内核列出 Delta、Parser/Configs、Pydt、Pddt、Pldt 的实际调用者或适用性说明。 |
| Pydt | `src/rstimes/pydt.py`、`rust/{pydt,pydt_compare}.rs` | 构造、parse、工厂、字段、周期、时区、比较、状态及宿主 datetime 委托；追真实子类构造及最终 us/年份出口，分清库有意日历语义与标准描述符。 |
| Pddt | `src/rstimes/{pddt,_pddt_state}.py`、`rust/pddt.rs` 与 `rust/pddt/` 全部 17 文件 | 输入、freq、年月日/日历/时区/范围/向量运算直到 pandas Index；值/validity/owner、空列参数、首错以及委托给 pandas 的路径。 |
| Pldt、两个 namespace、SDK 与插件 | `src/rstimes/{pldt,_polars,_pldt_state,_pldt_timezone}.py`、`rust/pldt.rs` 和 `rust/pldt/` 全部 19 文件 | Pldt 类、Series.pldt、Expr.pldt，逐一标出 eager-only、schema、kwargs、worker、输出及恢复。当前代码有 15 个 `#[polars_expr]` 导出，逐个对上 Python 注册、eager 对应能力、输出 schema 和实际 collect。 |
| 类型、文档、测试与分发 | 根包/Delta/errors/parser/Pydt/Pddt/Pldt 的七份公开 .pyi，加 `_native.pyi`、`_backend_types.pyi`、py.typed；tests、工具、benchmarks、demo、.github 配置与 action、requirements、用户指南 | 从实际安装的公开成员和重载去找实现、运行期说明、适用示例和独立预期；反向找已导出但无说明、声明存在却运行不可达、真实执行未被选择的 case。工作流逐个查触发、构建、安装和消费产物的关系。 |

大型模块按**入口族**拆成可在一至两小时内复核的单元。例如 Pldt 分成“类与 Series 适配”“Expr/schema”“worker/恢复”“输出/所有权”。静态覆盖台账还应识别 Rust 宏生成注册、PyO3 方法、嵌入 Python、动态 namespace、反向运算符和单独的恢复/插件输入。工具目录的第三方安装物按包锁和使用位置登记。对生成表做来源与语义抽查时标“生成数据核查”，同时完整阅读自有生成器和查询代码。

## 3. 优先验证的实际调用链

下表列出从本版源码读到的职责分界，以及正式审查如何区分两种可能的结果。**这些都是待检验的问题。** 优先检查普通用户走的完整路径，协议反例用于证明对应边界；不以罕见程度代替作用分析。

| 入口和实现锚点 | 正式审查要作的区分、独立预期与现有测试入口 |
|---|---|
| 根包 `to_unix_ms/from_unix_ms` 与 Parser 整数入口。[Python 毫秒函数](../src/rstimes/__init__.py#L21) · [Rust 数值准备](../rust/numeric.rs#L58) · [纪元入口](../rust/epoch.rs#L843) | 同一名义“数值”在根函数、日期字段、裸 tick 和秒数中的准入不同。分别使用 −1 us、负纪元、int 子类、合法 index、仅实现 `__int__` 的对象、布尔。用独立整数先算预期单位和舍入；时间对象的方法异常原样传播。 |
| Delta 数值、日历与投影。[值准备](../rust/delta/prepare.rs) · [二进制分量合并](../rust/delta/fixed.rs) · [日历投影](../rust/civil.rs#L145) · [四类调用适配](../rust/interop.rs#L683) | 针对日常月末、大小分量抵消、半纳秒与投影到 us 各写独立答案，追到 date/datetime、Pydt、两列宿主及 NumPy 左侧。用 [Delta 纳秒测试](../tests/delta/test_nanosecond_upgrade.py) 和 [宽日历测试](../tests/pldt/test_product_ready_pldt_wide_calendar.py) 补齐中间值/最终容量及反向协商。 |
| 标量与批量解析。[Pydt.parse](../src/rstimes/pydt.py#L211) · [parse_str](../rust/parser.rs#L379) · [Pddt 输入准备](../src/rstimes/pddt.py#L201) · [Pldt worker](../rust/pldt/text.rs#L161) | 同一普通文本、原生 str 子类、显式顺序 False、严格冲突、无效行和本地时间，分别走到字段与各出口；全程记录重复解析、创建 datetime、扫列和失败次序。一个精度受限的标量出口不能当整列 ns 的答案。[Parser 入口](../tests/parser/test_entrypoints.py) · [批量文本](../tests/pddt/test_native_string_optimization.py) |
| Configs 词表、长度索引与两个准备时点。[词表与所有者](../rust/parser/config.rs#L24) · [导入边界](../rust/parser/config.rs#L2230) · [Expr/eager 资料](../rust/parser/prepared.rs#L72) | 加、改、删最后一个同长度词、空表、复制、反序列化；观察原/复制品和新旧 Expr 的输出。核 Unicode 字符长度、大小写规范化及归属，分别记录查询与编辑成本。用真实 parserinfo 的表、空 None、错外层、词条子类测试来源只读取应有次数。[名称索引](../tests/parser/test_formatted_name_lengths.py) · [导入](../tests/parser/test_from_parserinfo.py) |
| Pddt 构造/parse 与频率。[构造](../src/rstimes/pddt.py#L805) · [parse](../src/rstimes/pddt.py#L884) · [最终容器](../src/rstimes/pddt.py#L167) · [频率准备/附加](../src/rstimes/_range.py#L169) | `parse` 调用实际 cls；`_wrap` 处的 pandas 3.1 分支用标准 Index 验 freq。用两天间隔+显式 D、不带 freq、原生 offset、业务子类分别观察职责、构造次数、原异常。若拟合并验证，要证明旧错误顺序、类构造和宿主行为仍相同。[频率测试](../tests/pddt/test_release_frequency_metadata.py) |
| 跨宿主单位与有效位。[源 mask 解释](../rust/pddt/validity.rs#L10) · [Polars 输入与转换](../rust/pldt/input.rs) · [共同精度](../rust/precision.rs#L48) | 一列含 [MIN, null, 1]，切片、不同 chunk、跨宿主导出。检查物理 tick、validity、offset 和落在目标时产生的合法冲突。另验 Pddt([1], ns) 加有效 MIN ns Duration 得 MIN+1。可写来源、负 stride、非原生字节序分别说明是否需快照。[有效时长](../tests/pddt/test_polars_duration_validity.py) · [物理边界](../tests/pldt/test_physical_tick_boundaries.py) |
| 日历、范围、时区与错误角色。[范围生成](../rust/range_generate.rs#L33) · [周期取整](../rust/period.rs#L233) · [本地时区服务](../rust/host_zone.rs) · [来源/目标分工](../src/rstimes/_pldt_timezone.py#L53) | 对同一段跨 DST 的日历区间核日期序列、UTC 时刻、单位、freq。普通时区、同 key 不同来源、真实回调分别做对照；严格 replace 与便利边界分开。先写错误应来自来源、目标或行参数，再看实现是否为省一次校验改变了它。[时区来源测试](../tests/pldt/test_timezone_origin_and_roles.py) · [Pydt 标量协议](../tests/pydt/test_timezone_protocols.py) |
| 日期输出、格式与缓冲。[Pddt.strftime 两出口](../src/rstimes/pddt.py#L3473) · [格式计划](../rust/strftime_plan.rs#L60) · [Polars 格式输出](../rust/pldt/format.rs) | 普通系统格式、扩展小数、不同长度 Unicode 行、空/全缺失、合法和非法 precision。核最终值、缺失、名称、字符串所有权以及第二行、第二次并发调用是否污染前值。把读取、转为 bytes、输出构造分别计成本。[Pddt 扩展格式](../tests/pddt/test_native_fraction_format.py) · [Polars 字符串输出](../tests/pldt/test_shared_strftime.py) |
| Expr 规划、列形状与 worker。[Python 注册](../src/rstimes/pldt.py#L296) · [schema](../rust/pldt/text.rs#L49) · [执行](../rust/pldt/text.rs#L278) | 在普通输入、infer 和等长伴随列间对照 `is_elementwise`、标量/长度一列和分组域。重排 chunk 而不改逻辑行，核 eager/select/collect 结果、输出 dtype、空源、失败时点；有顺序依赖时保原序。[执行模式](../tests/pldt/test_elementwise_execution.py) · [独立插件资料](../tests/pldt/test_rule_payload.py) |
| 无 GIL、FFI 与缓存发布。[模块声明](../rust/lib.rs#L87) · [Delta 缓存条件](../rust/protocol.rs#L35) · [Python 信息准备](../rust/python_cache.rs#L13) · [detach](../rust/pddt/operations.rs#L200) | 追接收者、owner、借用结束、真实回调及析构。区分普通 GIL 分配缓存和 t 的实现；不能仅从 `gil_used=false` 推出运行安全。用共享只读 Configs、独立编辑、同实例读写、释放原持有者检验合同，记录实际 GIL 和工作结果。[自由线程合同](../tests/test_free_threaded_contract.py) · [detached 计算](../tests/test_pddt_transform_detached_threads.py) |
| 默认状态、真实 reducer 与独立恢复。[Delta 选择](../rust/state.rs#L627) · [成熟重建](../src/rstimes/_class_protocol.py#L62) · [Pddt 应用](../src/rstimes/_pddt_state.py#L44) · [Pldt 恢复](../rust/pldt/state.rs#L114) | 空壳、带业务 dict/slots、共享子对象/环、真实 getter 返回 None 或非 None、结果 setter、活 copyreg 和版本化载荷。观察源/结果对象身份、原异常及 memo。比较“准备同批状态”和“接收独立持久化数据”两处检查的前提。[状态快照](../tests/test_default_state_snapshot.py) · [Delta 业务复制](../tests/delta/test_product_ready_copy.py) |
| 安装与声明。[包清单生成](../tools/distribution_manifest.py#L113) · [静态检查器](../tools/check_typing.py#L197) · [demo 启动](../demo/_runtime.py) | 从安装包反查公开导出、重载、py.typed、可选依赖、四 demo 选择和工作目录。将 Pyright 预期诊断与意外诊断按位置分开；举出一个会被旧工具误判或漏判的控制（如缺实际输出断言），单列工具结论。 |

## 4. 执行步骤、依赖和退出条件

工时为有效经过时间。表内括号是可独立验收的子块，以小时计。权重衡量审查交付及证据的完成度，产品仍可被判有缺陷。每步结束即登记“已取证、缺证、下一最小动作”。阶段重叠阅读同一文件只计一次时间。

| 步骤 | 依赖 | 工作与退出条件 | 小时 | 权重 |
|---|---|---|---:|---:|
| S00 身份与可运行起点 | 启动授权 | 采用/工作区与系统（1），冻结源、wheel、实际导入及最小公开调用（1）。输出版本/ABI/依赖/差异表；若漂移，确定新对象再使用旧 raw。 | 2 | 3 |
| S01 合同与覆盖底表 | S00 | 按日期核决定及例外（2），枚举文件、API/宿主/插件/状态入口和 304 条关联（2）。给每个入口定行为来源、独立答案、责任步骤和证据类型；真正冲突单列。 | 4 | 7 |
| S02 数值与日历共享核 | S01 | 单位/缺失（2）、日历/范围（2）、跨调用者（1）。覆盖有效 MIN、负刻度、抵消、容量、边界查询和独立公历/整数答案。 | 5 | 9 |
| S03 Delta、互操作与状态 | S01，引用 S02 | 值准备与协议方向（2）、状态与真实构造（2）、外部类型/原异常（1）。交付数值到全部容器的投影表、copy/reducer/恢复分支与双向协商记录。 | 5 | 8 |
| S04 Parser、Configs 与两个数值文本函数 | S01 | 日期/纪元（2）、词表/格式/快照（2）、数值文本（1）。覆盖默认值、严格性、ISO/一般路径、导入与恢复、数值边界，能区分共错与真正一致。 | 5 | 8 |
| S05 Pydt、时钟和时区服务 | S01，引用 S02/S04 | 标量及子类（2）、时区/时钟/与列的相同和不同职责（2）。以独立瞬间、钟表字段、fold、查询和真实返回核对。 | 4 | 7 |
| S06 Pddt/pandas | S01，引用 S02–S05 | 构造/工厂/委托（2）、字段/算符/查询（2）、导出/元数据/状态（1）。每族均追到真实 pandas 结果，过空列、错误和 pandas 兼容路径。 | 5 | 9 |
| S07 Pldt、Series/Expr 与 15 个插件 | S01，引用 S02–S05 | 类/Series（2）、Expr/schema（2）、worker/kwargs/逻辑组（2）、输出/状态（1）。15 项均有输入签名、输出类型、调用位置、实际执行或说明阻断的证据。 | 7 | 11 |
| S08 所有权、错误、并发与重入 | S02–S07 的边界清单 | FFI/unsafe/缓冲（2）、锁/可重入/两个 t（2）、异常与原子失败（1）。逐站给前提持有者和失效点，记录普通和 t 的独立结果。 | 5 | 9 |
| S09 统一性、类型、文档与测试工具 | S01–S07 | 反向追查语义重复、死开关、重复扫列（2）；pyi、示例、诊断、测试敏感性与选例（2）。每项精简回答下节五问，正反例有对应预期。 | 4 | 7 |
| S10 性能与成本覆盖 | S00/S01，取 S02–S09 已就绪场景 | 复算 final01 自有 raw（2）、跨模块真实公开工作负载画像（2）、同工作量比较与疑点补证（2）。输出覆盖、相对/绝对成本和未知项，见第 6 节。 | 6 | 9 |
| S11 本地交付与测试矩阵 | S00，随 S02–S09 安排验证 | 旧用例/skip 与新包实跑（2）、包/重建/实际载荷与 demo（2）、平台证据归属/工具缺口（1）。输出逐 lane 和逐层证据、本地采用边界及哪些平台无本版结果。 | 5 | 7 |
| S12 独立反证、归并与报告 | S00–S11 | 重查高影响结论和反例（2）、全覆盖对账与交付（1）。每个报告结论可反查行号、输入、期望和证据，未核项有影响与下一判断条件。 | 3 | 6 |
| **必要步骤合计** | | | **60** | **100** |
| 定向补证余量 | 已定位、可能改变结论的缺口 | 可用于某个 t 环境、真实 collect、特定所有权疑点或不稳定比较。使用前记理由、上限与停止条件。 | **4** | — |

**可行性。** 源文件体量主要集中在 Pldt 的实现/声明、Rust 共享核与配置，S02–S08 合计 36 小时，另有跨模块核对、性能、安装和报告。已有本地环境和 raw 可复用，避免把新构建、全平台 CI、产品修复或重新优化塞进审查预算。实际同产物环境缺失或额外正式采集超出余量时，保留已完成模块，指出受影响结论及所需追加范围；不能因为耗尽时间就宣布覆盖完成。

## 5. 怎么判“防御过度”、不统一或需要保留

对每处拟改动逐答五问。① 条件是什么，哪个公开/独立边界负责？② 上游产生的是哪个值、类型、owner 或快照，下游是否始终复用它？③ 两次检查之间有无真实回调、重新构造、外部别名、并发编辑、pickle/插件再次输入？④ 删除后，空输入、首错、原异常、精度、来源数据或结果身份是否改变？⑤ 哪条更短的既有路径能承担全部职责，实际少了多少次准备、扫描、转换、分配或选择？

| 真实代码给出的审查线索 | 作为问题成立的证据 | 应保留的反例 |
|---|---|---|
| 已准备 str/整数/频率、解析选项在不同层再次解释 | 沿真实调用追到同一个不可变值，以普通输入/合法子类展示重复工作或行为分歧。验空列和错误先后。 | 用户明确调用的转换；真实 `__index__` 或 DateOffset；类在回调后已变、对象已换，或新的独立输入。 |
| 中间 date array、Series、bytes、list 或 Rust clone | 标出“生产 → 消费 → 最终返回”及规模，记录能否直接给同一消费者，核换掉后单位/validity/生命周期；对热路估算每行搬运量。 | 目标 dtype 不同、独立输出、读取可写缓冲后 detach、宿主频率验证、业务子类整列构造等有独立职责。 |
| eager 与 Expr 多处同名规则；类型、格式和元数据缓存 | 比较相同输入域、有效状态和输出职责，查所有调用者、缓存键/失效及执行时点。可共用已存在的小核时标出使用位置。 | eager 活配置、Expr 创建快照和插件接收外部参数是三处边界；整组 infer 也不能变为任意逐块计算。 |
| 过长函数、历史开关、回退、仅内部包装、看似多余的错误分支 | 用所有可达调用者证明参数恒定、分支不可达或保护已由同一值承担，检查嵌入 Python、PyO3、注册表、pickle 名称及 t 专用编译分支。 | 标准委托的原异常、真正可选依赖的导入错误、仅在某 ABI 生效的路径、v2 恢复的版本/容量验证。 |

发现分为行为错误、安全/所有权、结构精简、性能候选、工具或文档。每项写最小改法或明确保留理由。没有同结果计时的成本线索保留为候选。常用输入错误、持有者失效、导致错误采用的工具缺陷优先；已批准协议中的小范围缺陷写明实际触发率或未知，避免让它遮住普通路径。缺少可靠使用频率时不编造百分比。

## 6. 怎样审查最终性能

**先审能成立的旧主张，再补本库的成本图。** 当前 76 个比较主要覆盖 Delta copy/deepcopy、Pddt.strftime 及邻接保护，主 ABI 26、其余各 10。不能据此回答“大列 parse、普通 range、DST、导出、Expr 全流程分别要多久”。这两个问题各自交付一张表。[76 项清单](evidence/product-ready-icr-fix-20261115/P06/all76-comparisons.csv) · [冻结协议](evidence/product-ready-icr-fix-20261115/P06/frozen-protocol.json)

1. **复算既有比较。** 从每个 ABI 的原始成员、控制、时钟和选择槽读数据，核源码/native/依赖/runner/输入、各角色分母、拒绝原因、真实进程、AB/BA 配额和独立轮。按原合同复算 216 对/36 worker、short/long 的 ratio 与 A/B role 及总 precision、组和双轮 stability、最差保守耗时。76 项共有 16,416 选定对，1,368 控制对是待核对的账面数。按 cohort 核真实 PID，避免把共享进程乘算成每项独有进程。G08 保完整 wall time，程序自身等待计入。保留原先不合格的控制及其有界调整。执行工具前审其写入路径，使用新目录保存复算结果。[原判定公式与边界](ProductReady审计残余修复与验收执行计划-20261115.md#L239)
2. **给全库主路径建立成本覆盖。** 矩阵每行列“公开方法/场景、规模、输出、现有同包原始证据、需要的新观察、可比对照和局限”。至少覆盖下表的成本族。优先定向采集缺乏本版依据、且会改变优先级的场景；保留未测场景。不设全库平均加速比。

| 成本族 | 公开工作与对照设计 |
|---|---|
| 包导入、首次准备、稳态缓存 | 在独立进程分开测 core 与可选模块导入、首次/再次解析和格式编译，跟踪缓存命中、失效和输出一致性。 |
| Delta、Pydt 标量、独立数值文本 | 普通日历加法、带小数的时长、日期/整数/浮点解析；短、长、合法失败单列；运算与最终 Python 结果都计入。 |
| Parser/Configs | ISO/一般语法、批量普通文本、词表读、真 hit/miss 编辑；命中删除每次必须有词条。预热/配置构建是否计入须预先说明。 |
| Pddt/Pldt 列 | 典型日常构造、固定单位变换、日历范围、跨区/DST、查询和 diff、格式化、导出；按空/小/大、多 chunk/切片、含缺失拆开。记录每次及每行耗时、必要复制的字节或有可核来源的峰值内存。 |
| Polars Expr 与线程 | 创建表达式、实际 eager select、lazy collect 各自计时；大列按 elementwise 与顺序依赖分开。普通 GIL 同角色回归、相同 Python 小版本下 t 单线程相对普通构建的成本、t 上 1/2/4 线程的吞吐与内存分别报告。t 与普通构建间无通用 5% 硬门槛；短任务也没有线性倍数要求。[三条性能判定线](../docs/rsTimes原生内核-Pyright-NoGIL统一项目最终讨论决定-20261102.md#L123) |
| 状态与外部委托 | 默认/真实业务子类、浅/深复制、带共享引用的恢复、成熟 pandas/Polars 委托分开。真正完成状态恢复与旧包提前异常之间不能算加速比。 |

3. **建立可解释的比较。** 包指纹、依赖、输入精度、输出类型/值/掩码、所有权、错误路径及重复次数先对齐。可选的直接前版是 costfinal02，限已证明语义和工作量相同的场景。没有等工作量对照时报告当前包的绝对代价、成本来源和验证办法。源码能证明一次额外分配，只有完整调用的实测才能证明它值得优化。正式新比较须先固定指标、对照、顺序、样本、噪声门槛、有限复测及预算。单次画像及 demo 短计时仅作定位。
4. **分类判定。** 既有 final01 协议按 3/5/5 和原分组逐项判 PASS/FAIL/INC；原协议的质量调整上限、正式后有条件的一次完整替换均保持。可靠退化先排查错误工作量和实现成本，提出最小修正与需保护的调用者；测量不稳定先在原协议内有界补证，仍不确定保留 INC；缺对照或样本属于证据缺口。功能/安全/精度/所有权没有性能豁免。结构精简持平能否采用、纯提速必须证明什么，按配套标准 R18 和 ProductReady Q08。任何新产物的取舍另行绑定。

## 7. 运行验证与交付层次（供正式执行）

- **先做最小通路。** 用采用环境的绝对解释器路径启动隔离的新进程，记录 `sys.executable`、`rstimes.__file__`、native SHA、版本和可选包。先走一次核心算术/解析，再走 Pddt 或 Pldt 的真实结果。此前不从工作目录导入 `src/` 代替已安装包。t 环境依其实际 framework 配置启动，记录真实工作前后 `sys._is_gil_enabled()` 和环境设置。
- **先写答案再跑。** 对值用整数/有理数/位模式、独立公历样例、固定 UTC 瞬间；对协议用回调序列、返回身份和异常身份；对列同时取 dtype/unit/name、物理值和 validity。为关键断言配一个能使其失败的正常对照或已知历史错误输入，记录其含义。优先复用现有 tests。仅在具体合同缺口出现时写最小探针，局限在本轮审查证据目录。
- **跨层集成。** 主环境执行相应公开功能，六本地 ABI 与四个补充依赖视图按同包完整 lane 对照；typing/rebuilt 按其单独用途。核对每项是本轮实跑还是同产物已有 XML，加上 node/case ID、重复次数、完整 skip 理由和结果。涉及 312/Arrow、pandas 2/3/3.1、Polars-only、core 无可选库、两个 t 或重建载荷的结论，必须指向确实具备条件的环境。对共享 native 的高风险行为做两类解释器及两 t 中适用的实际工作；不能由仅导入推出线程安全。
- **惰性执行。** 先查 `collect_schema`，然后在真实 DataFrame 上 `select`、真实 LazyFrame 上 `select(...).collect()`；核结果而非字符串计划。按功能覆分组/over、聚合标量、空/全 null、多 chunk、切片或 streaming，标出是否有可靠全局行号。时区/Configs/格式资料做“建两个表达式，中间修改来源”的时间对照。
- **质量与包。** Rust debug/release、fmt、严格 Clippy，Pyright 三个语言配置下的正例、预期拒绝、具体豁免、安装包 verifytypes，用户文档声明及可执行示例，按对象和真实输入对照。区分既有私有文档检查器的基线失败、公开说明和本次产品行为。对照四个 demo 的根目录/另一目录选择、主/对照环境与退出结果。静态工具绿与实际包工作分别列证。
- **分发与权限。** 读六个 release wheel 的 tag、METADATA/RECORD、native 和载荷、sdist 的 137 个输入、代表性已提取重建及 12 视图的路径。核正式发行目标和官方 Polars SDK/版本与 CI 工程接线，标出当前包实际覆盖的平台。缺远端同源资格只影响相应发布结论。正式审查的默认范围是本机独立、只读产品及新建审查证据；构建修复候选、切换采用、远端 CI、合并和发布如有需要属于另一项授权。

## 8. 记录、问题分级和完成条件

建议正式交付为 `docs/rsTimes全库独立CodeReview-<实际交付日期>.md`。正式启动时在 `tasks/evidence/full-library-review-<启动日期>/` 下建立唯一 `ledger.json`，若同名已有工作则选新目录。该台账记录 T0、来源与输入指纹、每步原预算/实际/偏差/剩余、风险、覆盖及证据路径。每个验证文件保存命令/解释器/依赖、预期、实际、退出码、日志/原始值、结论、限制。历史材料只读引用。按 C26 每 30 个有效分钟自查并简报，步骤超出软目标在首个安全点即时纠偏；正常工具等待计入，必要的纯等待单列，同时推进的工作不重复累加。已计时间和尝试数随续接保留。

| 正式报告或台账视图 | 最小字段与关闭条件 |
|---|---|
| 需求与覆盖 | 原条款/本文 R 编号、适用类和宿主、公开成员/模式、源码行、真实调用者、独立答案、现有用例与本轮证据。77 个子款、50 项/304 条均可追溯至对应行；政策项、勘误、未决项明确标用途。每个文件标完整阅读/重点调用链/静态扫描/生成数据核查，可同时标实际运行/同产物已有/未运行。 |
| 每条发现 | 新编号、板块、P0–P3、类别、关联决定、版本、源码符号/行号、触发条件、预期/实际、普通用户影响、最小复现或可验证的静态证明、根因、最小改法、要保住的独立职责、受影响调用者、验收条件、证据强度。按根因去重，多个出口保留各自的验收行。 |
| 分级与证据 | P0 表示应立即阻断采用的安全/数据损坏等问题；P1 是主要受支持流程错误或交付资格受到实质影响；P2 是明确可达的局部偏差或维护/运行成本；P3 是有限边界、文档或低影响精简。另写本轮实跑、源码可证、同产物记录、设计推断、未确认。一个低频问题仍可能严重，一项旧 P2 也须按实际影响重定级。 |
| 应保留/待决定 | 标明保护条件、谁能使它失效、删去后会坏的可观测行为。未决产品选择列现有两种结果、成本和受影响入口。可通过读取或试验解决的技术问题先自行补证。 |
| 性能与交付 | 绝对成本、可比相对成本、严格状态、具体采用决定、未覆盖范围。平台目标、当前本地采用、当前可核公开发行各有结论。缺必要证据时结论写“证据不足”，并给最小下一步。 |

正式收尾须完成三次对账：**规则 → 证据**（每条有判定或具体缺口）、**文件/公开入口 → 调用链**（逐模块分母与遗漏可核）、**报告主张 → 实际产物和原始结果**。只有达到实际覆盖门槛才可称全库审查完成；出现产品缺陷不妨碍提交完整审查，缺少必要覆盖要交付清楚的部分结论。最终报告按影响列阻断项、可后续修正项、保留的必要复杂度及最小后续处理，不按找出问题的数量评分。

## 9. 本轮规划交付的边界

本次已做的是阅读与时间归并、基线文件的只读比对、源码规模盘点、代表调用链定向阅读，以及两份文档之间的追溯与检查。本计划没有产品通过/不通过的预判。产品测试、性能采样、完整 raw 复算、构建、切换安装和远程操作均未启动。建议的 64 小时专用于未来审查；后续产品修复另计。

本次规划的首笔只读记录为上海时间 10:53，两份文档完成并进行交付核对时为 11:21，约 28 分钟。此段为独立规划用时，未来审查尚未开始计时。
