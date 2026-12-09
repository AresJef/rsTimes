# rsTimes 1.0.0 首次正式发行与验收

**rsTimes 1.0.0 已正式发布，约定的公开发行、安装验收和本机同步均已完成。** 这是本轮唯一发布的版本。公开安装覆盖八个 64 位平台和六个 CPython ABI。安装名为 `rsTimes`，Python 导入名为 `rstimes`。 [GitHub Release](https://github.com/AresJef/rsTimes/releases/tag/v1.0.0) · [PyPI 1.0.0](https://pypi.org/project/rsTimes/1.0.0/)。

```bash
python -m pip install rsTimes
```

干净 CPython 3.13 环境以默认公开索引、不锁版本安装，选中了 1.0.0。安装落到该环境的 `site-packages`，wheel 与 native SHA-256 和正式分发一致。直接执行该包 METADATA 所附的 README 原样示例，输出 `2024-02-29`。公开 GitHub 和 PyPI 首页、Release、正式说明、自由线程指南、类型指南和问题入口均已在内建浏览器查看。 [默认安装证据](../.local/releases/1.0.0/qualification/R17/default-pip-smoke.json) · [README 原样执行](../.local/releases/1.0.0/qualification/R17/default-pip-readme-exact.json) · [公开页面](../.local/releases/1.0.0/qualification/R17/public-pages.json)。

## 1. 各层验收

| 项目 | 结果 |
| --- | --- |
| 配置与版本 | Python、Cargo 和 Cargo.lock 项目版本均为 1.0.0，正式分类为 Production/Stable。Release 文案来自随源码提交的英文说明。 |
| 构建与 Actions | 发行 PR #4 的八位置 pilot 通过。合并后同一 main 提交的完整 CI 首轮 **56/56**，封存 48 个 wheel 和 1 个 sdist。 |
| 性能资格 | 正式 CI 的六个 macOS ARM64 wheel 对各自采用版，共 **105 严格 PASS、0 FAIL、0 INC、0 例外**。 |
| GitHub 发布 | 正式 Latest Release 和 **52 个上传资产**全部实际下载并逐件核对。 |
| PyPI 发布 | 通过 OIDC 上传同一批 **49 个分发文件**，每个文件的字节、SHA 和发布者签名均已核实。 |
| 公开安装 | **48/48 位置、144 个依赖视图**实际从 PyPI 下载、安装并执行验收，两次尝试的来源分别留存。 |
| 本机与维护 | 已采用 PyPI 1.0.0。四个 demo 从两个目录共实跑八次。两文件维护 PR #5 的正常 pilot 和合并均已验收。 |

本机 Chrome 的 PyPI 登录可用于核对所有者和 Trusted Publisher。核实的发行身份为 `AresJef/rsTimes`、`publish.yml` 和 `pypi` 环境。实际上传由已授权 tag 触发的 OIDC 任务完成。 [权限核查](../.local/releases/1.0.0/qualification/R01/authority.json) · [发行 PR](https://github.com/AresJef/rsTimes/pull/4) · [发行工作流](https://github.com/AresJef/rsTimes/actions/runs/44704979606)。

## 2. 唯一正式发行身份

| 记录 | 可验证的值 |
| --- | --- |
| 源码提交 | `d900219a0360e780cb10b108fd15d402879db572` |
| 源码树 | `f6a95e4e5e30678f0e38c5f948adcc74c649f231` |
| 正式注释 tag | `v1.0.0`，对象 `915480e175d8d41dab7c4ba050e72e1e409550b2` |
| 完整 CI | `44667590001` 第 1 次 |
| 发行清单 SHA-256 | `d536e4c2bf3e6ec7a30b49b3146b6e90c8c2360ec250df1e1f62c6aefd07a2de` |
| sdist SHA-256 | `e3a830babbe3fd00337a180ec7164f22d4fb94e7de0593f3ed612e4b9ce5bf45` |
| macOS ARM64 CP313 wheel SHA-256 | `6154955596e9210e035b94de9a5f19e2913dc71fb7b81a88535eaee56ca2b684` |
| macOS ARM64 CP313 native SHA-256 | `c045c00eb090f80f367b3b65b06684e953cbc758ec0d9966df29cd850ae3c927` |

同已采用的 `seven-final-roll01` 对照了 137 个生产输入。133 个完全相同，另四个为 Cargo.toml、Cargo.lock、pyproject.toml 和 README.md 的发行改动。GitHub 自动生成的源码链接和正式上传的 sdist 各有独立身份。历史 b3 的注释 tag 和 49 个 PyPI 文件也再次读回，与发行前核对的摘要一致。 [正式源码](https://github.com/AresJef/rsTimes/commit/d900219a0360e780cb10b108fd15d402879db572) · [封存清单](releases/1.0.0/records/release-manifest.json) · [最终远端引用](../.local/releases/1.0.0/qualification/R18/final-remote-refs.txt)。

## 3. 跨平台测试及实际用时

每个平台覆盖普通 CPython 3.12、3.13、3.14、3.15，以及自由线程 CPython 3.14t、3.15t。正式完整 CI 覆盖 181 个原生安装视图、三次独立 sdist 重建和两条上游对照。累计读回 104 份原始归档和 186 个 XML。两条上游对照各有八个 Configs 用例按已批准规则更新，真实字符串子类从拒绝改为读取自身文本，同时检查不调用子类改写的 lower()。新用例均通过，其余旧用例结果与跳过原因逐项一致。 [完整 CI 原始审计](../.local/releases/1.0.0/qualification/R09/full-ci-audit.json) · [用例迁移说明](../.local/releases/1.0.0/qualification/R09/case-preservation-disposition.json)。

| 平台 | 完整 CI 位置 | 同平台经过时间 | 六个 job 耗时之和 | 最长单个 job |
| --- | ---: | ---: | ---: | ---: |
| Linux manylinux ARM64 | 6/6 | 1小时57分11秒 | 2小时24分17秒 | 44分45秒 |
| Linux musllinux ARM64 | 6/6 | 1小时36分51秒 | 4小时18分56秒 | 1小时26分5秒 |
| Linux musllinux x86_64 | 6/6 | 1小时51分20秒 | 3小时17分4秒 | 1小时3分10秒 |
| Linux manylinux x86_64 | 6/6 | 1小时44分26秒 | 2小时7分17秒 | 36分49秒 |
| macOS ARM64 | 6/6 | 2小时6分38秒 | 2小时55分57秒 | 54分26秒 |
| macOS Intel | 6/6 | 3小时0分38秒 | 5小时47分12秒 | 2小时3分13秒 |
| Windows ARM64 | 6/6 | 1小时46分39秒 | 3小时52分30秒 | 1小时17分1秒 |
| Windows AMD64 | 6/6 | 2小时3分9秒 | 3小时36分28秒 | 1小时15分20秒 |

**成功完整 CI 的端到端墙钟用时为 4小时19分56秒**，从工作流启动到最后一个封包任务完成。各平台经过时间从该平台第一个原生 job 启动计至最后一个结束，包含其间的调度空档。56 个任务执行用时合计 29小时18分40秒，不同平台并行。完整 CI 的 16 个内部官方 Polars 运行时资格任务均经历冷缓存。每个 ABI 的实际解释器补丁版本、构建步骤、缓存命中和观测排队耗时见时间明细。 [完整 CI](https://github.com/AresJef/rsTimes/actions/runs/44667590001) · [逐平台、逐 ABI 的时间原始记录](../.local/releases/1.0.0/qualification/R19/verified-workflow-timings.json)。

公开安装使用对应平台解释器实际运行 core、core + Polars 和 pandas 3 三个视图。16 个自由线程位置用已资格的固定官方 Polars 运行时，记录了实际操作后的 GIL 关闭。使用自由线程集成需要兼容的上游依赖。 [48 位置公开安装证据](../.local/releases/1.0.0/qualification/R17/public-ci-audit.json) · [自由线程指南](https://github.com/AresJef/rsTimes/blob/v1.0.0/docs/free-threaded-python.md)。

## 4. 性能与重测

105 项均对完整公开调用进行同输入、同结果、同依赖比较。每项有 216 个选定有效配对和 36 个真实新 worker，两轮均含 AB/BA。独立复算覆盖 22,680 个选定配对、1,890 个逐项控制对和 900 个去重 worker。最大精度误差 **2.603%**、最大稳定性波动 **4.468%**、最大保守耗时增加 **2.752%**，均在 3%／5%／5% 的冻结门槛内。这些结果适用于实际受测的六个 macOS ARM64 发行 wheel 与所列比较。

初采 104 项严格通过。CP312 的 Delta 构造加法场景 B01 首轮组间波动为 5.124%，标为 INC。保留 20 和 40 ms 的质量验证，80 ms 固定九周期预试质量改善后取得一次完整双轮替换。该项最终稳定性为 4.468%，保守耗时增加 2.639%，原 INC 原样保留。证书预演对错提交、错 CI attempt、错包、缺项、INC 和错 native 等六个负控均判拒。 [105 项逐项数据](../.local/releases/1.0.0/qualification/R13/all-performance-items.csv) · [独立复算](../.local/releases/1.0.0/qualification/R13/raw-recomputation.json) · [首采记录](../.local/releases/1.0.0/qualification/R12/first-formal-results.json)。

## 5. 公开发行及恢复

GitHub Release 正文和正式说明相符。GitHub 的 52 个上传资产、PyPI 的 49 个分发件以及封存集按 SHA 读回核对。下载 GitHub 资产时发生一次连接中断，复用已核好的 47 个并补取剩余五个。读取 PyPI 证明时另补取一个因连接中断缺失的证明。49 份签名均验证通过。 [GitHub 资产审计](decisions/origins/tasks/evidence/release-1.0.0-48h-20261120/R14/readback/github-release-audit.json) · [PyPI 公开文件和签名](../.local/releases/1.0.0/qualification/R15/pypi-readback/pypi-files-audit.json)。

发布工作流首轮共用时 **27分13秒**，47 个公开位置一次通过。Windows ARM64 CPython 3.15t 的实际 wheel 和 native 正确，受控阻塞已到预期位置且子进程按时回收。该用例缺少异步堆栈诊断文本，因此相关测试失败。具体缺少输出的调度原因未能单独证实。随后仅重跑该位置，在同 tag、同文件与同测试下三个视图通过，实际重跑 job 用时 **5分11秒**。从发布工作流第一次启动到最后一项恢复完成为 **35分15秒**。核对了 50 个继承成功任务的原执行时间和步骤。 [发布工作流](https://github.com/AresJef/rsTimes/actions/runs/44704979606) · [失败诊断](../.local/releases/1.0.0/qualification/R16/recovery/windows-arm64-315t-diagnosis.json) · [重跑和原任务归属](../.local/releases/1.0.0/qualification/R16/recovery/lineage.json)。

## 6. 本机采用与维护记录

本机从公开下载的 CP313 wheel 建立独立主环境和对照环境，更新当前 demo 选择器。137 个根生产输入与正式发行清单一致。两个目录的八次示范运行全部通过，两个 Delta 示范各执行 150 个对照场景，未知差异为零。旧采用版的主环境和对照环境也均可实跑。根分支、HEAD、index 和 27 个范围外已跟踪补丁已经逐项核保。既有未跟踪文件名在范围外无丢失，本轮按实际同步范围核对内容摘要。 [本机采用记录](../.local/releases/1.0.0/qualification/R18/local-adoption.json) · [回退环境复验](../.local/releases/1.0.0/qualification/R18/rollback-readback.json) · [根工作区核查](../.local/releases/1.0.0/qualification/R18/root-preservation.json)。

统一发布流程追加了稳定版的实际记录，并通过普通 PR #5 合入 main。该 PR 的八位置 pilot 和 Rust 等共十个必要任务通过，24 个 XML 视图完成对照。这次合并提交为 `304fd25a0741ce2d1712127f2866b2390e32ad4a`，所改文件为 AGENTS.md 与 docs/RELEASING.md。正式 tag 仍指向原发行提交，维护记录已读回并同步本机。 [维护 PR](https://github.com/AresJef/rsTimes/pull/5) · [本机发布流程](RELEASING.md) · [读回证明](../.local/releases/1.0.0/qualification/R18/maintenance-readback.json)。

## 7. 执行时间与最后核查

R07 普通位置从接手该阶段到读回用时 157 分 11 秒，比 140 分钟软目标多 17 分 11 秒。实际轮次和调度空档均留档。R05 的部分本机检查和 R17 的页面、默认安装核查与前序阶段重叠，实际经过时间按台账只记一次。正式计时在完成真实 CI 工件封存和资格检查后启动。

[执行计划](decisions/sources/rsTimes-1.0.0首个稳定版公开发行四十八小时执行计划-20261120.md) · [唯一执行台账](../.local/releases/1.0.0/qualification/ledger.json) · [完整交付读回](../.local/releases/1.0.0/qualification/R19/completion-readback.json)。

采用原 T0 `2026-11-20T01:52:00+08:00` 和 48 小时预算。规划用时 15分7秒。纯执行交接等待单列 7小时14分52秒。包括规划、排队、构建、测量、发布、恢复和交付在内，实际有效用时 **8小时49分27秒**，余 **39小时10分33秒**。台账记录 17 次每 30 分钟自问、纠偏和简报，最大实际迟延 58 秒。

20 个阶段全部验收，完成权重 100/100。最终结算时间为 `2026-11-20T17:56:19+08:00`。 [完成核查](../.local/releases/1.0.0/qualification/adoption-completion-audit.json)。

## 开发基线迁移附记

发行时的 186 份 XML 对照以此前公开的 b3 为基线。另用此前本机采用版核对，正式 CPython 3.12 CI 视图因缺少 PyArrow 跳过了两个模块。迁移期间已用正式 CP312 wheel 和 PyArrow 26.0.0 独立执行其中 169 例，全部通过。这项本机补证的用例、实物和时间与发行时的 CI 分别登记。发布当天查出的四个 GitHub Release 正文链接见独立审查，本次本机迁移未操作公开文案。[迁移验收](rsTimes-1.0.0唯一开发基线迁移与清理验收-20261120.md) · [原始节点对照](../.local/releases/1.0.0/independent-audit/adopted-312-arrow.json)
