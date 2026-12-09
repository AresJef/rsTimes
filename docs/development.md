# rsTimes 本机开发与核验

本机日常开发使用 rsTimes 1.1.1 的共享 ISO 数字直写版 B，产品树为 `096dd09dc1cd9c4e701180958d3336aa9a6ac2bd`。相对 G05，4,096 行 UTC 纳秒日期的 Series ISO 输出在两轮正式比较中分别保守节省 33.111% 和 34.552%。[本机采用清单](../tasks/evidence/iso-digits-local-adoption-20261209/adoption-manifest.json) · [独立二审](rsTimes-1.1.1-数字直写B整包验收独立二审-20261209.md) · [公开发行清单](releases/1.1.1/records/release-manifest.json)

## 每轮任务的临时目录

### 主工作区与隔离目录管理约定

打开项目后先核对 Git 顶层、分支、工作区状态和任务指定的位置。项目主工作区是用户日常打开的项目目录。日常开发、编写测试和维护文档默认在这里进行；普通功能分支可在同一目录切换，切换前保全在途工作。提交、推送、切换采用和发布按相应任务授权执行。

|固定名称|实际路径|存放内容|
|---|---|---|
|产品源码|`src/rstimes/`、`rust/` 及根构建文件|Python 包与类型存根、Rust 内核、构建元数据。`reference/versions/1.1.0/source/` 供历史对照。|
|测试代码与测试夹具|`tests/`、`tests/data/`、Rust 源文件内的单元测试|正式测试与输入样本；性能基准在 `benchmarks/`。|
|使用示例|`demo/`、同版英文文档示例|四个 demo 使用 `demo/runtime.json` 选择运行环境。|
|对外文档|`README.md`、`docs/` 的使用指南、`docs/releases/`、Pages 检出的 `documentation/`|首页、使用指南、API 说明与发行变更。当前 Pages 维护源见[开发导航](README.md)。独立贡献指南按需在根目录建立。|
|内部项目文档|`docs/development.md`、`docs/decisions/`、`docs/` 中的审查报告|开发约定、批准决定、审查与交接。|
|项目计划、执行台账与验收证据|`tasks/`、`tasks/evidence/<任务>/`、`docs/releases/<版本>/records/`|沿用原任务唯一台账。采用工件和开发环境分别由采用清单指向 `.local/adopted/` 和 `.local/dev/`。|

**开工与隔离。** 在计划或任务说明中先写两行，说明临时材料与保留成果各放在哪里。一次性探针、试制包和运行状态尽量放到 `.local/runs/<日期>-<任务名>/`，有临时材料时再建。只有冻结版本复审、干净打包、并行修改同一批文件或保护在途改动确实需要时，才另开源码副本或 Git 工作树。仅测试环境需要隔离时，先分开进程、端口、状态、凭据和合成数据。

**创建时登记。** 新建独立源码副本、Git 工作树、测试实例私有根或承担交付用途的外部目录时，在每台机器的私有表 `.local/隔离目录登记.md` 记录实际位置、基线、用途和负责人；随机路径在创建后立即补齐。自动测试可按一次运行登记，须能追到各实际根和清理结果。根内普通日志和中间文件无需逐件登记。托管 CI 记录平台、run 或 job 链接和作业内的实际工作位置。私有路径放本机表，凭据和用户数据不得写入登记。

**交付。** 在原交付说明中列出最终代码、文档、证据与可清理材料的实际位置。整目录可清理时只列根，混合目录列子路径。本轮没有可清理项时据实写明。项目外必须原地封存的原件在主目录留索引；临时位置持有唯一原件时先标“保留”并写明归档条件。只读审查记录提交或候选树、补丁与实物指纹。任务涉及合入或推送主分支时，交付前核对日常本地目录、分支、版本、本地和实际远端主分支提交，并写清同步结果及未提交工作去向。

**清理。** 登记状态使用“使用中、保留、待清理、已清理”。结项默认只记录。获得具名清理授权后，逐处确认归属、关联进程退出、独有修改已保全、保留原件已归档可读且没有入口仍依赖旧路径；再按精确路径操作，检查删后状态并在原行回填日期与结果。“待清理”本身不授权删除。

**采用回退。** 上一版 G05/try03（`9576f8d2`）的源码、六份本机 wheel 和开发环境保留在原位置。回退前先核对源码与当前工作区改动。[回退说明](../tasks/evidence/iso-digits-local-adoption-20261209/rollback.md)

## 本机环境

日常构建和主回归使用 `.local/dev/1.1.1-096dd09d/public-main/bin/python`。Pddt demo 使用同一个解释器，Delta、Parser、Pydt 的 demo 使用 `.local/dev/1.1.1-096dd09d/public-oracle/bin/python`，该环境含 CyTimes 和 Babel。两者使用同一份已签收 CP313 wheel。正常运行沿用 `python demo/delta.py`、`python demo/parser.py`、`python demo/pydt.py` 和 `python demo/pddt.py`。从项目外运行时，使用 demo 脚本的完整路径。[demo 安装说明](../demo/README.md)

[默认选择器](../demo/runtime.json)指定本机采用清单。本机正式 wheel 保留在 `.local/adopted/1.1.1-096dd09d/wheels/`。比较公开发行时显式使用 `.local/releases/1.1.1/demo-public/main/bin/python` 或 `public-oracle` 对应的 `.local/releases/1.1.1/demo-public/oracle/bin/python`。回退用的 G05 安装和工件保留在原位置。[回退说明](../tasks/evidence/iso-digits-local-adoption-20261209/rollback.md)

用 `python3 tools/provision_local.py typing` 从所选 wheel 建立类型检查环境。将 `typing` 换成 `core`、`full`、`rc-arrow` 或 `docs` 建立对应环境。各角色按需创建在 `.local/dev/1.1.1-096dd09d/`。要将单个角色装入新隔离目录，用 `--environment <新目录>`。依赖沿用本机 `docs/releases/1.1.1/records/local-environments.json`。

上一版的完整源码可直接在 [1.1.0 参考树](../reference/versions/1.1.0/source/) 阅读。[标签与逐文件身份](../reference/versions/1.1.0/IDENTITY.json)

CP315t 开发视图使用对应的 macOS 框架。下例从项目根运行。

```sh
python3 tools/provision_local.py shared-315t
DYLD_FRAMEWORK_PATH="$PWD/.local/toolchains/cpython-3.15.2t" .local/dev/1.1.1-096dd09d/cp315t/bin/python -I -B -c "import sys; from rstimes import Pldt; print(sys._is_gil_enabled())"
```

如需在这些解释器中使用 HTTPS，普通和自由线程解释器均使用匹配的普通框架随附的 OpenSSL。下面从项目根运行，用本机已有的可信 CA 检查证书。Python 3.15 的框架目录对应 `3.15.2` 和 `3.15.2t`。

```sh
export SSL_CERT_FILE="$(python3 -c 'import ssl; print(ssl.get_default_verify_paths().cafile)')"
export DYLD_FRAMEWORK_PATH="$PWD/.local/toolchains/cpython-3.14.10t"
export DYLD_LIBRARY_PATH="$PWD/.local/toolchains/cpython-3.14.10/Python.framework/Versions/3.14/lib"
.local/dev/1.1.1-096dd09d/cp314t/bin/python -I -B -c "import ssl; print(ssl.OPENSSL_VERSION, len(ssl.create_default_context().get_ca_certs()))"
```

## 构建和回归

本机开发用 Rust 1.99.0，构建缓存独立于发行实物。从项目根运行以下命令。

```sh
export PATH="$PWD/.local/toolchains/rust-1.99.0/bin:$PATH"
export CARGO_HOME="$PWD/.local/cache/cargo"
export CARGO_TARGET_DIR="$PWD/.local/cache/target"
.local/toolchains/maturin build --release --locked --offline -i .local/dev/1.1.1-096dd09d/public-main/bin/python --out .local/cache/dev-wheels
.local/dev/1.1.1-096dd09d/public-main/bin/python -I -B tools/run_release_tests.py --junitxml .local/cache/product-tests.xml
```

对照全测使用 `.local/dev/1.1.1-096dd09d/public-oracle/bin/python` 和 `--with-oracle`。PyArrow 的普通 3.12 视图可用 `python3 tools/provision_local.py shared-312` 建至 `.local/dev/1.1.1-096dd09d/cp312`。类型检查使用锁定的 Node 与 Pyright，具体供应用法见[类型指南](type-checking.md)。验证新构建的 wheel 时，装入独立环境并用该环境运行测试。

## 性能与发行证据

`benchmarks/release/r18/` 存放五组公开调用入口。`benchmarks/release/workday/bench.py` 支持 `--inputs` 选择已登记的工作日场景。每个入口的 `--help` 给出比较两个安装、输出目录及采样方式。计时输出写入 `.local/cache/` 或本次任务单独目录。后续开发以当前本机采用清单为起点。性能比较的参照版本、ABI 和依赖视图按该轮冻结合同确定，逐项核对结果。

定向列构造、解析和换算的输入与入口在 `benchmarks/release/column-paths/`。重算正式 143 项时，在项目根用已装 packaging 的 1.1.1 解释器运行以下命令，指定一个新的输出目录。

```sh
.local/releases/1.1.1/demo-public/main/bin/python -I -B tools/replay_release_performance.py --output .local/cache/performance-replay-111
```

[正式记录入口](releases/1.1.1/records/README.md)列出三渠道的读回、选入的原始样本和恢复归档。英文站维护源在 [Pages 工作树](../.local/worktrees/pages/documentation/)，使用已签收的本机检查工具。重放正式 1.1.1 站点时，为 `tools/replay_pages_build.py` 的 `--pages-source` 指定发布记录所对应的独立干净检出。

## 用户文案与示例

按读者手上的对象，说清该调哪个入口、会得到什么。普通用法先讲，紧接着写会改变结果的单位、缺失、时区或执行阶段。一个例子只回答一个疑问，输入固定，输出紧跟在调用后。容易选错时就地给短例，相近入口可链接同版的家族对照，简单属性一句话足够。帮助、安装存根和网页分别检查实际接收者、参数栏、结果和深链。惰性表达式实际 select 和 collect，错误示例说明何时失败以及怎样恢复。[Pages 维护说明](../.local/worktrees/pages/documentation/development/documentation.md)
