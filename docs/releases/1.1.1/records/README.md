# rsTimes 1.1.1 发行凭据与本机恢复

正式产品提交为 `5039f6cdba69baae96f284c0d55538517e86de16`。GitHub 和 PyPI 发布的 48 个 wheel、1 个 sdist 与正式 CI 受测实物一致。[正式清单](release-manifest.json) · [SHA-256](SHA256SUMS) · [签发与上线次序](origins/release/resume/release-identity.json)

| 核对项目 | 记录与原件 |
| --- | --- |
| 三个渠道的正式包 | [本机 49 件](../../../../.local/releases/1.1.1/dist/) · [CI 封存](origins/release/resume/R11/sealed-ci.json) · [GitHub 读回](origins/channel/github/) · [PyPI 读回](origins/channel/pypi/) |
| 公开安装与本机默认 | [48 个公开安装位置和自由线程运算](origins/release/resume/R19/native-public-installations.json) · [本机选择](../../../../demo/runtime.json) · [原采用回执](origins/release/resume/R22/local-switch/local-selection.json) |
| 性能 | [冻结合同](performance-contract.json) · [正式回执](performance-receipt.json) · [独立计算及反控](origins/release/resume/R15/first-complete-audit/) · [1,508 个入选原件](../../../../.local/releases/1.1.1/performance/measurements/) · [迁移路径表](origins/performance-paths.json) |
| 网站 | [预览资格](origins/release/resume/R16/qualified-preview.json) · [阶段 A](origins/release/resume/R20/qualified.json) · [阶段 B](origins/release/resume/R21/qualified.json) · [本机原归档](../../../../.local/releases/1.1.1/pages/) |
| 发行结案与后续勘误 | [原始最终读回](origins/release/resume/R23/final-readback.json) · [原发行台账](origins/release/ledger.json) · [独立审核](origins/independent/audit-index.json) · [REL-01–04 修订](origins/postrelease/acceptance.json) · [原报告](origins/reports/) |

在项目根按[本机开发说明](../../../development.md)重算性能，将得到逐项结果、七个反控和与原件逐字节比对的五份回执。原始 JSON 内的绝对路径和提交指向当时的运行现场；当前工具用迁移表读取原始字节。

恢复网站时按阶段选择 ZIP，打开其中的 tar，核 `_meta/build.json`、`_meta/files.json` 及成员哈希。A 的默认站点为 1.1.0，B 的默认站点为 1.1.1。从项目根运行 `python3 tools/replay_pages_build.py --output .local/cache/pages-replay-111`，会在新目录用阶段 B 的实物回执重建网站。先用 `python3 tools/provision_local.py docs` 供应建站环境。要编辑当前英文站，使用[Pages 工作树](../../../../.local/worktrees/pages/documentation/)。原阶段工件与后来的本机维护改动分别保留。
