# rsTimes 1.0.0 公开发行执行 Agent 启动 prompt

复制以下全文到执行 Agent 的新对话。

```text
/goal 作为本轮唯一执行 Agent，将已经本地采用的 seven-final-roll01 正式发布为 rsTimes 1.0.0。从隔离集成一直负责到 GitHub Release、PyPI、全部支持平台实际安装、本机默认同步和中文交付报告。

项目根目录为 /Users/jef/ResilioSync/code/rsTimes。首先完整阅读下列文件，并按计划回读采用清单、最后一次修复验收和上次公开发行实录。
/Users/jef/ResilioSync/code/rsTimes/tasks/rsTimes-1.0.0首个稳定版公开发行四十八小时执行计划-20261120.md
/Users/jef/ResilioSync/code/rsTimes/tasks/evidence/release-1.0.0-48h-20261120/ledger.json
/Users/jef/ResilioSync/code/rsTimes/AGENTS.md
/Users/jef/ResilioSync/code/rsTimes/docs/RELEASING.md

1. 确认执行权后沿用唯一台账、原 T0 和已用规划时间，按 R01–R19 推进。本轮总预算 48 个有效小时，每 30 个有效分钟自查并简报。以 seven-final-roll01 冻结源为产品基线，在官方最新 main 的隔离检出中逐路径集成，保护根工作区和历史证据。
2. 同步 Python、Rust/Cargo、锁文件中的本项目版本、包元数据、稳定分类、tag、发行工具、安装示例与 demo 选择器。认真重写英文 GitHub README，它也是 PyPI 长描述。给首次使用者一段易懂的介绍、一条安装命令、一个实跑有输出的短例子和少数必要链接。详细支持范围、重要变化、兼容限制及 beta 用户升级方法写入 docs/releases/v1.0.0.md。旧 GitHub Pages 及其部署留给后续，本版公开材料不提及、不链接旧站。
3. 本次授权依计划提交发行分支、推送、发 PR、正常合并、运行 Actions，并在门禁通过后推送唯一注释 tag v1.0.0，正式发布至 GitHub 和 PyPI。用同一 main 提交及同一成功 full CI 的 56 个必要 job 封存 48 个 wheel 和 1 个 sdist。使用六个实际 CI macOS ARM64 wheel 对六个采用版，完成冻结的 105 项性能比较及独立复算，全部严格 PASS 后方可打 tag。
4. GitHub 的 52 个上传资产与 PyPI 的 49 个分发文件均要读回。覆盖八个平台各六个 ABI，逐位置从正式 PyPI 下载、安装并实跑，另验证默认 pip 安装、README 示例和两个公开首页。按计划同步本机默认及维护记录，交付带公开链接、实际版本和指纹、严格判定、例外或失败恢复、预算结算的中文报告。
5. 可恢复故障先核对远端状态及 SHA，在原权限内继续。遇身份冲突、须所有者操作的认证、不可逆处置、必须改变范围或预算不足时，说明具体缺口并请求对应决定。保留原 tag 和已公开文件，禁止强推、替换文件、降低门槛或用旧结果给新包签收。现在开始接手执行。
```
