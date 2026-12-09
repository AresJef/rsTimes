# rsTimes 1.0.0 正式发行交付独立审查

交付日期为 2026-11-20（上海）。审查对象是公开的 `v1.0.0`、实际分发文件以及执行 Agent 对 R00–R19 的交付记录。

**接受 1.0.0 作为正式生产版本，继续作为本机默认版本。** 原计划要求的版本升级、全部平台发行、公开安装验证和 105 项性能门槛均有可复核证据。对执行台账的 100/100 有两处保留，其中一处影响用户从 GitHub Release 查阅指南，另一处涉及交付报告对测试覆盖范围的表述。[原计划](decisions/sources/rsTimes-1.0.0首个稳定版公开发行四十八小时执行计划-20261120.md) · [执行方报告](rsTimes-1.0.0首次正式发行与验收-20261120.md) · [GitHub Release](https://github.com/AresJef/rsTimes/releases/tag/v1.0.0) · [PyPI 1.0.0](https://pypi.org/project/rsTimes/1.0.0/)

## 一、两项审查发现

### REL-01 · P2 · GitHub Release 正文的四个指南链接返回 404

**触发与影响。** 普通用户从 GitHub 的 Releases 进入 1.0.0，点击数字解析、类型检查、自由线程配置或 README，四个入口均返回 404。反馈问题入口成功。四份文档在 `v1.0.0` 下都存在，逐份按正确地址访问均返回 200。对需要配置自由线程依赖的用户，这会中断安装指引。GitHub 仓库首页与 PyPI 首页各自的四个 README 链接则全部可达，样例也可运行。[Release 实际页面](https://github.com/AresJef/rsTimes/releases/tag/v1.0.0) · [正文链接 HTTP 实测与正控](../.local/releases/1.0.0/independent-audit/public-readback.json) · [两个首页的八次点击](../.local/releases/1.0.0/independent-audit/homepage-browser.json)

| 正文位置 | GitHub 实际解析的仓库内路径 | 正确的版本化路径 |
| --- | --- | --- |
| 第 18 行，数字解析 | `/blob/NumericParsing.md` | `/blob/v1.0.0/docs/NumericParsing.md` |
| 第 22 行，类型检查 | `/blob/type-checking.md` | `/blob/v1.0.0/docs/type-checking.md` |
| 第 33 行，自由线程 | `/blob/free-threaded-python.md` | `/blob/v1.0.0/docs/free-threaded-python.md` |
| 第 35 行，README | `/README.md` | `/blob/v1.0.0/README.md` |

**原因与验收。** 正式说明使用了相对其源码目录的链接。发布工具核对 Release 正文与冻结原稿逐字相同，同一段 Markdown 在 GitHub Release 上却从另一位置解析。R17 原记录检查了 Release 标题、Latest 标记和单独打开的指南，没有验证这四条从正文出发的路径。原计划第三节要求所有新公开入口均可达，此项未通过。[冻结原稿](https://github.com/AresJef/rsTimes/blob/v1.0.0/docs/releases/v1.0.0.md#L18) · [正文一致性检查](https://github.com/AresJef/rsTimes/blob/v1.0.0/tools/github_release.py#L43) · [原 R17 页面记录](../.local/releases/1.0.0/qualification/R17/public-pages.json)

**最小收尾。** 取得公开文案勘误授权后，仅把这四个链接改为指向 `v1.0.0` 的绝对 URL，记录正文相对冻结原稿的四处差异。原 tag、公开包及签名继续作为 1.0.0 的发行凭据。用公开 Release 页面重新点击全部五个入口，核目标文件、版本和最终 HTTP 200。下一次发行在冻结原稿时即使用版本化绝对 URL，即可继续沿用逐字一致检查。

### REL-02 · P3 · 交付报告应注明旧用例对照的基线和 PyArrow 覆盖边界

**依据与实际差异。** 执行方报告第 42 行写“其余旧用例结果与跳过原因逐项一致”。R09 的比较器实际读取上一次**公开 b3** 的 186 份 XML，这一基线下的迁移说明成立。另按本次产品来源 `seven-final-roll01` 对齐九个可比视图，macOS ARM64 CPython 3.12 本地基线装有 PyArrow 26.0.0。正式 CI 对应的 pandas 3 视图缺少该可选依赖，两个模块在收集时明确跳过。此前通过的 169 个具名用例没有在该视图执行。其余八个可比视图均未发现丢失的旧用例。[执行报告](rsTimes-1.0.0首次正式发行与验收-20261120.md) · [原比较器第 17 行](../.local/releases/1.0.0/qualification/check_case_preservation.py) · [按本地采用版复核的用例差异](../.local/releases/1.0.0/independent-audit/adopted-case-coverage.json)

| 本地采用版已执行的模块 | 该 CP312 正式 CI 视图未执行的用例 |
| --- | ---: |
| `tests/pldt/test_arrow_outputs.py` | 6 |
| `tests/pldt/test_arrow_timestamp_inputs.py` | 163 |

正式 CI 对应的归档编号为 `14600826971`。逐节点清单同时给出了两个原始 XML 的 SHA-256、正式 wheel 文件名及模块跳过原因。[169 个旧节点及两个 skip 原文](../.local/releases/1.0.0/independent-audit/adopted-312-arrow.json)

**影响与最小收尾。** 正式 CP313 wheel 在带 PyArrow 的环境确实完成了 A01–A04 四项公开调用，覆盖 Pldt 构造、解析和从日期输入构造。那四项的输出核对和性能原始记录可以采用，169 个用例涉及的导出、大范围时间戳、有效位及失败路径另计。原计划没有把 PyArrow 列为 48 个公开位置的必装依赖。现有差异有明确原因，建议在交付记录补一句基线和这两项 skip，即可准确签收。若另需声称“正式 CP312 wheel 已重跑这 169 例”，最小补证是在已留存、带 PyArrow 26.0.0 的正式 CP312 wheel 环境运行这两个模块，登记 wheel/native 指纹、169 个节点及结果。[CP312 基线 XML](../.local/releases/1.0.0/provenance/d10a8b8ade13c29604fcad3a22a1820664793b410ea9103fc94de9f6aeaacf72) · [正式性能输入和实物绑定](../.local/releases/1.0.0/performance/case-manifest.json)

## 二、R00–R19 逐段签收

| 计划步骤 | 独立审定 | 可复核的执行结果 |
| --- | --- | --- |
| R00、R01、R02　交接与集成 | 通过 | 台账接续原 T0。三方比对含 500 条路径。137 个生产输入逐一比对采用版、发行树、封存源与本机，133 个与采用版相同。四处发行差异为 `Cargo.toml`、`Cargo.lock`、`pyproject.toml`、`README.md`。 |
| R03、R04、R05　版本、文案与预检 | 版本和预检通过，公开文案保留 REL-01 | Python、Rust 包、锁文件项目条目均为 1.0.0，分类为 Production/Stable。发行包中的 README 同源，基础安装只有一条命令，月底续费例子能清楚说明日历月的含义。执行方留有两个首页的 360 像素窄屏检查、固定 Pyright 的三个视图、997 项声明和 181 个示例记录。正式文案未引用旧 Pages，发行与维护改动均未触及其工作流。 |
| R06、R07、R08　合并与完整 CI | 通过 | PR #4 经八位置 pilot 后正常合并。同一 main 提交、同一次完整 CI 首次 56/56 成功。32 个普通位置和 16 个自由线程位置覆盖八种 64 位平台。原生安装共 181 份 XML，另有三次独立 sdist 重建、两条上游对照，共 186 份。Rust fmt、严格 Clippy、debug/release 各 111 项可从当次 CI 核实。 |
| R09　封存与用例读回 | 文件封存通过，覆盖表述保留 REL-02 | 复核 104 份完整 CI 原始归档。48 个位置逐一与 wheel、native、依赖视图、实际安装及测试 XML 对上。sdist 的 137 个生产输入和包说明与发行树一致。 |
| R10、R11、R12、R13　性能资格和放行 | 严格通过 | 六个实际 CI macOS ARM64 wheel 对各自采用版。原 94 项与工作日 11 项均进入冻结合同，最终 105 PASS、0 FAIL、0 INC、0 例外。下节说明唯一一次复测。 |
| R14、R15　GitHub 与 PyPI | 发行实物通过 | 注释 tag 指向已验提交，GitHub Release 标为正式 Latest。52 个 GitHub 上传资产包括 48 个 wheel、1 个 sdist 与 3 个校验或证明文件。49 个 PyPI 分发件全部逐 SHA 对上，公开记录均未撤回。以原始签名材料离线验证 49/49，并核发布者仓库、工作流与环境。 |
| R16、R17　公开安装与用户入口 | 安装通过，正文链接部分未通过 | 48 个目标均保有从 PyPI 下载、安装和实跑的证据，core、core + Polars、pandas 3 共 144 份回执及 XML。每个位置的 Polars 视图都核实了 10 个具名通过用例，实际 `select` 和 `collect` 核值、dtype、列名及 null。16 个自由线程位置有工作前后的 GIL 关闭记录，回归入口也在运行测试前后检查 GIL。两个首页的四个链接均已逐一打开。 |
| R18、R19　本机采用、维护与结算 | 本机采用通过，交付报告宜补 REL-01、REL-02 | 两个本机 CP313 环境导入同一公开 native，在源码目录外原样运行安装包内的 README 均得到 `2024-02-29`。八次 demo 的原日志与摘要一致。PR #5 只更新 `AGENTS.md` 与 `docs/RELEASING.md`。根分支、HEAD、index 及原登记的 27 份范围外补丁有保护记录。 |

[逐文件和逐位置复核](../.local/releases/1.0.0/independent-audit/delivery-replay.json) · [49 份签名独立验证](../.local/releases/1.0.0/independent-audit/attestation-verification.json) · [发行 PR #4](https://github.com/AresJef/rsTimes/pull/4) · [维护 PR #5](https://github.com/AresJef/rsTimes/pull/5) · [完整 CI](https://github.com/AresJef/rsTimes/actions/runs/44667590001)

**首版文案。** 两个首页都用 1 月 31 日续费的短例子说明日历月，接下来给读者选择标量、pandas 或 Polars 入口，符合简洁易读的要求。升级材料在公开 b3 与发行预览上各留有 15 个具名结果，其中 11 个展示行为变化，4 个保留旧行为。正式说明也准确交代了日历运算和自由线程 wheel 在 b3 中已经提供。[公开 b3 的 15 个结果](../.local/releases/1.0.0/qualification/R04/upgrade-public-b3-final.json) · [对应的发行预览结果](../.local/releases/1.0.0/qualification/R04/upgrade-v1-final-preview.json) · [正式首页](https://github.com/AresJef/rsTimes)

## 三、身份、复测与预算

**发行身份。** 注释 tag 对象为 `915480e175d8d41dab7c4ba050e72e1e409550b2`，源码提交为 `d900219a0360e780cb10b108fd15d402879db572`。在线读取的发行清单 SHA-256 为 `d536e4c2bf3e6ec7a30b49b3146b6e90c8c2360ec250df1e1f62c6aefd07a2de`，与 tag 内登记一致。本轮另从 PyPI 重新下载 macOS ARM64 CP313 wheel，SHA-256 为 `6154955596e9210e035b94de9a5f19e2913dc71fb7b81a88535eaee56ca2b684`。两个本机安装实读 native 均为 `c045c00eb090f80f367b3b65b06684e953cbc758ec0d9966df29cd850ae3c927`。其余文件用当前官方记录与执行时保留的完整下载逐件比对。[实时公开身份及文件摘要](../.local/releases/1.0.0/independent-audit/public-readback.json) · [本机实物读回](../.local/releases/1.0.0/independent-audit/delivery-replay.json)

**正式性能。** 独立重读 2,730 份原始证据索引条目，按原 AB/BA 顺序、时钟和样本有效性规则，从成员数据复算 22,680 个正式配对及 1,890 个选定控制对。每项 216 对、36 个实际工作进程。CP313 有 60 项，其余五个 ABI 各 9 项。最大测量精度误差 2.603108%，最大稳定性波动 4.468095%，最差保守耗时增加 2.751808%，均在冻结的 3%／5%／5% 内。首轮 CP312/B01 组间波动 5.124115%，原判 INC。另复算 20、40、80 ms 各九周期的预试，80 ms 是首个满足预定改善条件的窗口。仅该项完整双轮替换，最终波动 4.468095%。上述结论限于六个 macOS ARM64 ABI 的这 105 项公开调用。[独立逐项复算及预试](../.local/releases/1.0.0/independent-audit/performance-replay.json) · [复算脚本](../.local/releases/1.0.0/independent-audit/replay_performance.py)

**公开安装的重试。** 发布工作流首轮有 47/48 个位置成功。Windows ARM64 CP315t 的受控阻塞测试缺少预期的堆栈诊断文本。子进程达到指定位置且已回收，具体丢失文本的原因仍未证实。该位置用原 tag、原公开文件重试后三个依赖视图全部通过。另 50 个工作流任务可追到首轮原 job。完整 CI 耗时 4 小时 19 分 56 秒，公开安装所在的发布工作流自首次启动至恢复完成用时 35 分 15 秒。[发布工作流](https://github.com/AresJef/rsTimes/actions/runs/44704979606) · [首次失败与重试的任务归属](../.local/releases/1.0.0/qualification/R16/recovery/lineage.json)

**48 小时预算。** 台账按原 T0 记有效时间 8 小时 49 分 27 秒，余额 39 小时 10 分 33 秒。纯交接等待 7 小时 14 分 52 秒单列。17 次半小时自查均有时间戳，最大迟延 58 秒。R07 实用 157 分 11 秒，超该阶段 140 分钟软目标 17 分 11 秒，有当时的自查和剩余工作记录。阶段重叠已去重。这项核查依据唯一台账和工作流时戳，未逐条核验用户收到简报的聊天时间。[执行台账](../.local/releases/1.0.0/qualification/ledger.json) · [工作流用时明细](../.local/releases/1.0.0/qualification/R19/verified-workflow-timings.json)

本轮新增的是审查报告及独立证据。当前公开页面、代表 wheel、签名校验、既有安装和 README 样例属本轮直接核验。跨平台测试、首次失败与重试、八次 demo 和正式计时的发生来自同批实物的历史原始记录，本轮对其身份、结果与统计做了复核。建议收尾范围限定为 Release 文案勘误和覆盖说明。现有证据支持维持 1.0.0 的公开发行和本机采用决定。
