# rsTimes 1.0.0 首个稳定版公开发行计划

交付终点是让普通用户能在支持的平台上，从 PyPI 安装 rsTimes 的第一个正式版，照着 GitHub 首页得到示例中的结果。GitHub Release、PyPI 和本机默认安装都能追溯到同一个已验证的源码提交和同一批发行文件。

本计划于上海时间 2026-11-20 制定。总预算为 **48 个有效小时**，包括规划、执行、验证、故障恢复和交付。用户将启动 prompt 交给执行 Agent 后，由该 Agent 接手续行至公开发布及验收。唯一执行状态以[本轮台账](evidence/release-1.0.0-48h-20261120/ledger.json)为准。

## 一、发行哪一份代码

| 对象 | 规划时核实的身份 | 执行时如何使用 |
| --- | --- | --- |
| 本地采用版 | `seven-final-roll01`，Python 包元数据仍为 `0.2.0b3`。发行源归档 SHA-256 为 `561a30ea1922299055231d1b893c29fd73af3cdde2c9887035e2f316f553aac7`，CP313 安装的 native 为 `773bc14d2b9ac553daf97886419460bff000006013ef4839c2387a8218735b41` | 唯一的产品实现及性能基线。规划时已对冻结树重算 137 个生产输入、483 个具名文件及归档与 CP313 安装文件的摘要，均相符。归档另有 1 个内嵌清单。六个 ABI 的 wheel/native 身份逐一取自采用清单。 |
| 上次公开版 | `v0.2.0b3`，源码 `dc878ef53f531f09c3bfe22348850bf9f163c7ee`。规划时官方远端 main 为 `9fff01a52853e863deb5b23cd14202e105892fff`，未列出 `v1.0.0`，PyPI 的 1.0.0 版本接口返回 404 | 用于核实升级说明、既有发行机制和之前公开承诺。执行前及打 tag 前重新获取远端状态。 |
| 根工作区 | 分支 `codex/delta-native`，HEAD `985f836219203bfc10010b93c11076a04d7a9d0c`，含大量既有工作。本地缓存的 `origin/main` 与实查远端不同 | 在独立目录从官方最新 main 开发行分支。三方比对远端、冻结源和根工作区。保留正在进行的工作、index、采用环境和回退前像。 |

执行起点先读 [AGENTS.md](../AGENTS.md)、[本地采用清单](evidence/business-day-rollforward-12h-20261120/final-manifest.json)、[最后一次修复验收](../docs/rsTimes工作日正向滚动跨午夜修复与本机验收-20261120.md)、[发行流程](../docs/RELEASING.md)和[上次公开发行实录](../docs/rsTimes-0.2.0b3合并发布与验收-20261105.md)。本地采用已经有六 ABI、十条完整功能路径和 11 项严格性能保护。本轮应取得 **1.0.0 正式发行文件**自己的资格与公开安装证据。

## 二、48 小时的执行顺序

原 T0 为 **2026-11-20 01:52:00 +08:00**。表内为步骤软预算，共 **2,160 分钟（36 小时）**，另有 **720 分钟（12 小时）**处理能改变发行结论的缺口。验收权重合计 100。并发的 Actions 按实际经过时间只记一次。相邻行可读取同一次运行的不同产物。

| 步骤 | 工作及依赖 | 分钟 | 权重 | 达到什么结果可以签收 |
| --- | --- | ---: | ---: | --- |
| R00 | 规划与交接 | 45 | 2 | 计划、启动 prompt、实际对象、发行机制及唯一台账相互一致。 |
| R01 | 接手、版本占用、账号与仓库 | 60 | 4 | 唯一执行者、根工作区前像、远端 refs、权限、保护规则、PyPI 项目和发布身份有记录，明确当前处于首发还是已授权续接。 |
| R02 | 从最新 main 集成冻结源 | 130 | 6 | 137 输入和影响验收的测试、类型声明、工具、锁文件、许可证有逐路径对照。每个差异可归于采用内容、发行改动或远端独立工作。 |
| R03 | 统一版本号、状态、发行门禁和性能合同 | 100 | 6 | 活动版本面全部为 1.0.0，正式状态正确。105 项合同已冻结，稳定版正控与错误版本、缺项等负控能区分。 |
| R04 | 撰写 GitHub 首页、PyPI 长描述和正式发行说明 | 120 | 6 | 交付可直接发布的英文原稿、可执行示例及逐条升级依据，满足第三节。 |
| R05 | 隔离安装及发版前检查 | 120 | 6 | 实际安装包版本、README 示例、批准修复的回归、类型声明、打包载荷和发行工具检查通过。Rust、类型及依赖视图的剩余验证有明确 CI 位置。 |
| R06 | 发行 PR、pilot 与正常合并 | 135 | 5 | 核对 PR 完整 diff、最终 head、8 位置 pilot、Rust 及仓库要求的检查或审核。正常合并至 main，记录 merge commit 和 tree。 |
| R07 | 启动并跟踪该 main 提交的完整 CI | 140 | 7 | 同一 full 运行的 32 个普通 ABI 位置均有实际安装结果，Rust 质量检查通过，记录 job、环境及原始日志。 |
| R08 | 同一 CI 的自由线程、sdist 和官方对照 | 180 | 8 | 16 个 t 位置、3 次 sdist 独立重建、2 条固定上游对照和汇总均通过。逐名核对同一 run/attempt 的 56 个必要 job。 |
| R09 | 独立下载、读回并封存 CI 发行文件 | 110 | 6 | 原分发包与每个 wheel/native、唯一 sdist、依赖、许可证、README、安装回执和 XML 一致。48 个唯一位置无缺重。 |
| R10 | 正式性能测量准备 | 100 | 4 | 六个实际 CI macOS ARM64 wheel 和六个采用版分别安装。105 项输出、ABI、依赖、计时边界、控制与采样配置核准，短窗预测可行。 |
| R11 | 普通 ABI 的必要性能配对 | 200 | 6 | 本节分配的所有行双轮配对、双顺序、控制样本及真实 worker 均可重算。 |
| R12 | 自由线程 ABI 的必要性能配对 | 150 | 6 | 同合同的 t 行全部交齐，实读 GIL 和结果。将两批合并后逐行核对精确集合。 |
| R13 | 独立复算、证书和公开前放行 | 90 | 6 | 严格 105 PASS、0 FAIL、0 INC。49 个文件、完整 CI 和性能收据通过冻结源码中的门禁，并确认可在余量内完成公开验收。 |
| R14 | 注释 tag 与正式 GitHub Release | 55 | 4 | 唯一 `v1.0.0` 指向已验 main SHA，正式 Release 正文和 52 个上传资产逐项读回。 |
| R15 | 同批文件经 OIDC 发布至 PyPI | 50 | 3 | 发布 job 与 PyPI 版本 JSON 成功，公开 48 wheel + 1 sdist 的名称和 SHA 集合与封存件完全一致。 |
| R16 | 48 个位置实际从 PyPI 安装 | 115 | 5 | 每个目标实际下载本版本的 wheel，在其目标解释器上安装并运行既有公开验收，取得三种依赖视图的回执。 |
| R17 | 独立复核公开安装、首页与升级入口 | 95 | 4 | 逐项读回 48 个位置的功能结果、144 个预期视图和相关 XML，另查公开 sdist、默认 pip 安装解出的版本、两个首页的示例和链接。 |
| R18 | 本地默认同步及发行记录 | 100 | 4 | 本机用已验证的公开文件建立主环境和独立对照环境，四个 demo 从两个目录实跑。通过独立的常规后续 PR 同步可公开的记录与流程。 |
| R19 | 结算及独立读回 | 65 | 2 | 交中文交付报告、公开链接、版本身份、阶段判定、失败与恢复记录、分平台时间、唯一台账和可续接位置。 |

每累计 **30 个有效分钟**核对成果、缺口、已用/剩余时间和下一证据，在台账和对话简报。步骤首次超出软预算或新的检查点时，在首个安全边界即时自查，写明已缩小的缺口、超时原因、更直接的办法、预计追加时间及下一检查点。只有证据签收后才计该步权重。普通下载、排队、CI、构建和测量等待均计时，仅纯用户交接或必须由用户处理且无其它可做的等待单列。并行时以实际区间并集结算。

余量优先给跨平台或冷缓存恢复、测量噪声、公开登记或安装故障。每次转入具体步骤时在唯一台账扣除。上次 b3 冷启动完整 CI 实际用时 3 小时 6 分 37 秒，16 个内部 SDK 位置均未命中缓存，供估时。每次长任务前用本次实测更新预测，保留公开核验与收尾的时间。预计不足时先封存现状、给出缺口和最小续做时间，在做不可逆动作前取得决定。达到完成条件就交付。

## 三、首个正式版要让用户读到什么

**GitHub 首页是给第一次遇到 rsTimes 的人看的。** 以英文撰写，沿用项目对外语言。首页宜约 200–350 个英文词加一个短示例，读者实际理解程度优先于字数。按“它能帮我做什么 → 怎么装 → 试一次 → 我该往哪里看”的顺序写。以下内容必须由执行 Agent 写成成稿、运行、预览后交付。

| 面向用户的材料 | 要写什么 | 如何验收 |
| --- | --- | --- |
| 根 `README.md`，同时作为 PyPI 长描述 | 首屏一两句话讲清 Python 用户为什么用它。展示一条基础安装命令和一个短例子，点明日历运算与固定天数的区别。一小段说明何时用标量、pandas 或 Polars，再给可选安装、简短支持范围、MIT 许可和少数有用链接。 | 读者仅看首页就能安装、选入口并复现结果。从核心安装逐块运行，涉及可选库的代码在声明的 extra 环境实跑。分别预览 GitHub 与 PyPI 格式，在小屏或窄视口检视代码、段落与链接。 |
| `docs/releases/v1.0.0.md` 和 GitHub Release 正文 | 以“首个稳定版”开篇。用用户任务串起日历运算、解析、标量和两种列接口。列出从公开 b3 升级可观察到的变化、需要采取的动作、支持平台与依赖边界、安装/升级命令、帮助与问题反馈入口。说明 1.x 用户可依赖的已批准公共接口与重要限制，升级承诺以仓库已有合同为限。 | 每个“新增／修正／需迁移”均对应公开 b3 与发行树的来源或可观察例。区分早已公开的能力和 1.0 的新增。GitHub 和 PyPI 的发布记录给出实际日期，可跨日的草稿不预填日期。Release 正文与冻结文件相符。 |
| PyPI 短描述、分类、项目链接及已有用户指南 | 短描述一句话说清用途。同步正式分类、兼容范围、必要的安装与类型说明。详细的自由线程前提、可选依赖、序列化迁移或 API 细节放在对应说明，首页保留能帮助选择的入口。 | 读回 wheel 的 METADATA 与 sdist 的 PKG-INFO，核对包名、版本、描述、Markdown、依赖和正式分类。所有新公开入口在 GitHub 和 PyPI 上均可达。 |

可用的首页起笔是 *“rsTimes helps you work with calendar dates in Python, pandas, and Polars. Add a calendar month, parse a date string, or apply the same date operation to a column.”* 基础安装写作 `python -m pip install rsTimes`，正文提醒安装名为 `rsTimes`、导入名为 `rstimes`。需要某个集成时给出对应 extra。一个足够的核心示例如下，原采用源码 README 已有相同断言，执行时仍用发行 wheel 验证。

```python
from datetime import datetime
from rstimes import Delta

invoice_date = datetime(2024, 1, 31)
print((invoice_date + Delta(months=1)).date())  # 2024-02-29
```

醒目位置留给用法。完整 ABI 矩阵、跑分、CI 过程、内部修复编号和维护命令放到对应报告或维护流程。PyPI 也使用该 README，长描述中的指南链接应能从 PyPI 打开。可使用指向 `v1.0.0` 仓库文件的绝对链接，打 tag 前核对目标文件，发布后点击验证。旧 **GitHub Pages** 站点、源码/部署分支和配置留待后续单独处理。本次新公开 README、发行说明、包元数据、正文和外链不出现其名称、地址或更新预告。历史发行说明原样保留。

## 四、版本升级、构建与支持范围

1. 在隔离检出中记录变更前后的版本来源。Python 的 `pyproject.toml [project].version`、Rust 的 `Cargo.toml [package].version` 和 `Cargo.lock` 中本项目 `rstimes` 条目均设为 **1.0.0**。更新 Trove 分类为 `Development Status :: 5 - Production/Stable`。保留 Cargo 的 `publish = false`，Rust 扩展随 Python 文件交付。保留依赖锁，核对 `cargo metadata --locked`、`importlib.metadata.version("rsTimes")`、wheel 文件名及 dist-info、sdist 文件名及 PKG-INFO、Git tag、GitHub Release、PyPI JSON。当前根包未公开 `rstimes.__version__`，用既有元数据接口验收。
2. 查找 `0.2.0b3`、`0.2.0-beta.3`、beta 分类和旧基线名称，逐处判定用途。更新当前安装命令、当前修订的发行工具/工作流默认值（含 `verify-published.yml`）、性能合同、文档入口和最终 demo 选择器。历史 tag、原报告、原始证据及有意测试旧版的 fixture 保留其身份。`tests/test_release_candidate.py` 的活动正控现混用当前合同与硬编码 b3/R18，应让活动正控读新合同，历史负控继续验证原错，再加能证实 stable 标志和缺失新行会失败的最小覆盖。
3. 冻结目录含产品源及配套测试工具。[清单](evidence/business-day-rollforward-12h-20261120/final-manifest.json)中的 137 项含 README，`demo/runtime.json` 不在归档。将采用实现逐文件带入发行树，评审差异白名单。版本、README、正式版说明和必需的流程接线可以变，新增产品功能及独立优化另行安排。核对远端工作流的实际触发范围，使站点部署留在本次发行之外。公开 PR 和分发件仅携带可公开的内容。私用台账、原始证据、机主绝对路径、凭据和临时 SDK 留在本地。发行树里的 demo 选择器在 tag 前即写 1.0.0，使用项目相对的主/对照环境及 release-manifest 路径。在 demo 说明中写明下载原 manifest 到该位置、安装同版 wheel 的步骤。此时可用隔离候选和它自己的 manifest 验启动接线。正式 CI 产物的 SHA 在封存后写入独立收据，根工作区采用与公开实装记录在 R18 完成，避开提交引用自己未来哈希的问题。
4. 从 [native matrix](../.github/native-matrix.json)和 [distribution_manifest.py](../tools/distribution_manifest.py)生成位置清单。每个平台均为普通 CPython 3.12、3.13、3.14、3.15 和自由线程 3.14t、3.15t。平台为 macOS ARM64、macOS Intel x86_64、Windows AMD64、Windows ARM64、manylinux_2_28 x86_64/aarch64、musllinux_1_2 x86_64/aarch64。合计 **32 普通 + 16 t = 48 个 wheel，另加 1 个 canonical sdist**。逐个解析 wheel tag、目标平台及实际解释器。Linux 以固定容器内目标解释器和 libc 为准，记录桌面目标与 runner/宿主的区别。
5. 验证核心、Polars-only、pandas 3 和矩阵中适用的 pandas 2 / latest 等视图。按元数据标明 NumPy、Windows tzdata 和可选 dateutil/pandas/Polars 的前提。固定官方 Polars 2.1.0 的 t SDK 与内部运行时沿用既有供应流程，记录上游源码、构建/缓存身份和供应回执。16 个 t 位置分别验真实 ABI、导入前后及真实工作后的 GIL，实际做 Polars select/collect 并核值、dtype、名称和 null。对外讲清上游兼容运行时的取得条件。
6. 用安装包运行既有功能、类型和示例验收。保护近期日历/解析修复及真实列计算，代表例包括周六 2024-01-13 23:00 加两小时后滚到 **周二 1 月 16 日午夜**，覆盖 Pddt/Pldt 和两个工作日频率。检查 Rust debug/release、fmt、严格 Clippy、固定 Pyright 三个语言视图、公开声明及示例、wheel/源码上的资源与许可证。记录各位置实际跑到的层、case ID、结果及完整 skip 原因，核对过往用例没有无解释消失。

## 五、何时具备打 tag 的资格

**源码与文件。** 新分支从实查的官方 main 建立，保留无关上游工作。PR 正常合并且 main 提交固定后，使用该提交的 [ci.yml](../.github/workflows/ci.yml) full 运行。全矩阵 48 个 native job，另有选择矩阵、Rust 质量、macOS ARM64 CP313/CP314t 和 Linux musl ARM64 CP315 三个 fresh-target sdist 重建、两个固定上游对照及封包，共 56 个必要 job。取一次成功的 run/attempt，下载 `release-distributions-<run>-<attempt>`，保存原 ZIP、`release-manifest.json`、`SHA256SUMS`、49 个分发文件、安装回执及原始 XML。按实际清单核 SHA、唯一 sdist 及其可重建性、所有 wheel 的 Python/类型载荷、单一 native、LICENSE/NOTICE、README 长描述。PR pilot 和本机重建均有单独用途。

**性能。** 本计划选定 **105 项**，保护已经采用的公共调用，范围在任何正式计时前冻结。沿用[原发行合同](../.github/release-performance-contract.json)的 94 个 `group/id/abi`、输入、调用及角色，把基线更新为 `seven-final-roll01` 的六个实际 wheel/native。再加入[最后一次修复预登记](evidence/business-day-rollforward-12h-20261120/R02/performance-registration.json)的 11 项，CP313 为 RF01–RF04、BF03、BF04，其余五 ABI 各 RF04。给新增分组独立且固定的名称，ABI 使用验证器的 `cp312` 等键。冻结 105 行映射、准备脚本/原出处、例子和新合同摘要。规划基准文件的字节摘要在唯一台账。历史通过项与旧产物例外不抵本次资格。旧 seven-final 的两条 Q222（CP313 对 B0、CP314t 对 reviewfix04）是早期产物的特定比较。它们原有的 INC 继续记在原报告，本次 105 项验收不声称已经复测那两组旧基线。

每项比较两侧使用相同解释器、依赖、输入、完整公开调用、输出生命周期。先独立核对结果、单位、名称和有效位。计时对象是 R09 正式 CI 的六个 macOS ARM64 wheel。每项 2 轮 × 9 周期 × AB/BA 各 6 对 = **216 个有效配对、36 个真实新 worker**，另核 12 短/6 长控制。105 项合计 **22,680 配对、1,890 个逐项选定控制对**，共享 cohort 时同时报告去重进程/控制数。保留原准备模型与时钟。将既有采集器的历史安装路径、基线、输出目录参数显式绑定到本轮，计时两侧使用各自的已安装 wheel。

依冻结算法分别报告精度 ≤3%、稳定性 ≤5%、最差保守耗时增加 ≤5%。使用 `noise-resilient-benchmarking` 的逐项短窗、控制与预试，按原能证明改善的 20/40/80 ms 路线有界调整。若需正式重采，每项至多一次经预试支持的完整双轮替换，保留全部负面及替换理由，按整组结果判定。稳定超速限是 FAIL，质量不足是 INC。当前公开门禁逐项只接受严格 PASS。因计时问题可并行整理不扰动采样的材料。相同问题反复出现且无新证据时，先定位原因再决定下一动作。门槛和规定样本固定，限于六个 macOS ARM64 ABI 的这些调用，不作全平台速度宣传。

**证书。** 用与采集器独立的读取路径重算 worker、配对、控制、轮次/分组/顺序、时钟及指标，保留 raw 文件摘要、审计结果及对照 manifest。按 [release_candidate.py](../tools/release_candidate.py) 的纯校验函数预演正确和错误证书（错 commit、错 attempt、错 wheel/native、缺行、INC、改包）。tag 注释使用 `rstimes-verified-release-v1`，绑定 `version`、`source_commit`、`ci_run_id`、`ci_attempt`、原始 manifest 文件哈希及完整 `rstimes-performance-completion-v2` 收据。性能合同/收据的摘要遵循工具的 `digest_json`，与磁盘文件字节 SHA 分别记录。打 tag 前复查 main/归属、版本未被占用、实际权限及剩余时间。若 main 已移动，辨别已验提交的可发布性和冲突。需要集成新改动时重新冻结并取得该提交的资格。

## 六、如何公开、恢复与签收

1. **GitHub。** 对通过 R13 的确切 main 提交只创建和推送一次带 JSON 证书的注释 tag `v1.0.0`，用能触发 tag push 的已授权维护者身份，回读 ref、tag 对象和 peeled commit。[publish.yml](../.github/workflows/publish.yml)从 CI 取回同一批文件。正式 Release 标题为 `rsTimes 1.0.0`，draft=false、prerelease=false，核查稳定版的 Latest 入口。正文来自冻结的 `docs/releases/v1.0.0.md`。实际下载 52 个上传资产，分别为 48 wheel、1 sdist、manifest、SHA256SUMS 及 performance-receipt。GitHub 自动生成的源码链接单列。
2. **PyPI。** GitHub Release 成功后，由同一工作流的受保护 `pypi` 环境通过 OIDC Trusted Publishing 发布封存的 49 个分发文件并核实 attestations。执行前读回仓库 `AresJef/rsTimes`、workflow `publish.yml`、environment `pypi` 的匹配关系及所需权限，妥善处理平台已有审核。长期 token、手工二次构建及上传内部 Polars SDK 均在发布路径之外。以版本 API 的完整文件集合和每个实物的 SHA 检查 GitHub、PyPI、封存件三者一致。[PyPI 的发布身份机制](https://docs.pypi.org/trusted-publishers/)
3. **真实用户视角。** 每个支持位置用对应目标解释器从正式 PyPI 索引无缓存下载指定 `rsTimes==1.0.0` 的二进制包，核其文件名、wheel/native SHA 及安装后的路径，再跑现有公开验收。Linux 在相应 libc 容器内运行，t 位置报告上游供应条件。收齐每位置 core、core+Polars、pandas3 三个实际视图和 JUnit，核每行结果、跳过及其原因，另下载核对 PyPI 的 sdist。选一个干净普通环境执行 README 的未锁版本安装与示例，验证无需预发布参数即可得到 1.0.0。查看 GitHub 仓库首页、GitHub Release、PyPI 展示正文与跳转目标的实况。
4. **中断与部分成功。** 先读远端事实和每个已存在文件的 SHA，记录原失败、run/attempt/job ID。tag 前若失败，只修确证阻挡这一发行的问题。已换 commit 或文件即重新绑定相应资格，完整正式 CI 需同一合格 attempt。tag 推送后发布流程自动串行，R14–R17 各自收证，无需在两个上传系统之间增加手动放行。GitHub 或 PyPI 部分上传时仅在已存在文件全部同名同 SHA 且流程能校验时续传缺件。上传成功而验证中断，可用原发布任务的有效重试或只读 [verify-published.yml](../.github/workflows/verify-published.yml) 针对原 tag 验证并合并同一文件身份的安装回执。保留原失败和实际重跑范围。已发布文件若真有产品缺陷取得用户处置决定，保全现物及用户可用的历史回退版本。
5. **采用和维护。** 公开实装验收通过后，新建本机两套环境，使用公开 wheel 的实际摘要切换默认，保留 `seven-final-roll01` 可恢复前像。对照环境中的 CyTimes/Babel 保持可选。四个既有 demo 均从仓库根及另一目录运行，记录 8 次结果、解释器、导入包/native 和 SHA。公开仓库的运行选择应依现有相对路径机制，机主的绝对环境路径只存本地。按既有机制独立正常后续 PR 收录可公开的采用及验收记录、`docs/RELEASING.md` 实绩或必要的验证维护。以发行 tag 固定正式 README、产品、wheel/sdist 与说明。
6. **何时上报。** 权限/2FA 或受保护环境需要所有者本人操作、已占用同名 tag/版本且身份有冲突、拟变更产品合同、需撤回/yank 或另发版本、或预计超出 48 小时时，说明实际阻碍、已完成范围及最小所需决定。其余已授权步骤自动推进。账号秘密不入日志。旧站及其部署、绕过保护、强推、挪动 tag 等均在本任务授权之外。

## 七、证据和交付

唯一台账 `tasks/evidence/release-1.0.0-48h-20261120/ledger.json` 记录执行权、原时间、步骤、证据入口、采用结论与恢复点。按步骤在同级目录存必要原始记录，临时构建/下载放入隔离工作区 `.local/release-1.0.0-48h-20261120/`，将封存件的位置及哈希纳入台账。首次交接在同一台账关闭纯等待区间。若已有执行者，先交接再写入。进度权重只计已验收成果。

中文交付报告保存为 `docs/rsTimes-1.0.0首次正式发行与验收-YYYYMMDD.md`，日期取上海实际交付日。报告开头给出是否已公开、用户现在如何安装、GitHub/PyPI 两个正式链接。随后分别给出版本与文案、完整 CI、严格性能、GitHub 资产、PyPI 文件、48 位置公开安装、本机采用及后续 PR 的实际状态。附 commit/tree/tag、run/attempt、manifest/receipt、分平台墙钟、总 job 分钟、失败及恢复、预算结算和具体未验范围。只有上述必要项全部签收时，才认定首个正式版完整发行。
