# rsTimes 开发指引

rsTimes 是 Python（`src/rstimes/`）与 Rust（`crates/`、宿主入口 `rust/lib.rs`）混合日期库。日常开发从项目根目录开始。

## 1. 开工核验与构建验证

- **保护现场**：开工先查 `git status --short --branch`、`git rev-parse HEAD`。主工作区常含未提交改动，不得未经授权覆盖或还原。
- **Orca Worktree 与实物核验**：日常任务默认在 Orca 托管 worktree 中开展（[orca.yaml](orca.yaml) 自动共享只读工具链、离线 Cargo 缓存与锁版 Pyright，各 worktree 独立使用各自的 `.local/cache/target` 与 `.local/runs/`，**严禁覆写主工作区 `.local/dev/`**）。验证任意安装或新构建产物时，一律从源码外用 `-I -B`（勿设 `PYTHONPATH=src`）核实包路径、版本与 native SHA-256；实物缺失直接报错，禁止静默换包。
- **改源码后必走闭环**：默认环境只加载上次安装的包。改 Python 或 Rust 后，须用 `--locked` 重新构建（锁定工具链与离线命令见 [docs/development.md](docs/development.md)）并装入当前 worktree 的 `.local/runs/` 隔离环境（同任务优先复用，结项列出可清理路径待授权），源码外 `-I -B` 核新 native SHA 后再验证：
  - Rust 质量：`cargo fmt --all -- --check`、`cargo clippy --workspace --all-targets --locked -- -D warnings`、`cargo test --workspace --locked --lib`（及 `--release`）
  - 功能回归：[tools/run_release_tests.py](tools/run_release_tests.py)（对照档加 `--with-oracle`）
  - 静态类型：[tools/check_typing.py](tools/check_typing.py)（唯一检查器为锁版 Pyright，详见 [docs/type-checking.md](docs/type-checking.md)）
  - Polars Expr：同时核创建、`collect_schema()`、`select`、lazy `collect`（必要时 `streaming`），选回目标列核值、dtype、名称与有效位
  - 自由线程：`3.14t`/`3.15t` 正常启动，核启动时、导入后、真实计算后三次 GIL 状态（[docs/free-threaded-python.md](docs/free-threaded-python.md)）
  - 性能／发行：同结果同工作量完整公开调用配对测速；发行按 [docs/RELEASING.md](docs/RELEASING.md) 与 [.github/native-matrix.json](.github/native-matrix.json)

## 2. 工作区边界与授权红线

- **目录归属**：临时试验放当前 worktree 的 `.local/runs/`，计划与证据放 `tasks/`，历史采用与正式对照工件保留在主工作区 `.local/adopted/` 与 `.local/dev/`。Orca 托管 worktree 由 Orca 自身生命周期追踪与清理，无需手工登记；仅在 Orca 外手工新建独立隔离根时登记至主仓 `.local/隔离目录登记.md`。
- **必须先获用户明确授权**：清理／删除目录（按精确路径操作并删后读回）、增升依赖、回退采用版、Git 写入（提交／还原／切分支／推送／打 tag）、切换正式采用版、公开发布，以及修改独立 Pages 工作树 `.local/worktrees/pages/`（主仓改动默认只在交付时列出受影响的 Pages 项）。
- **公开契约变更须先拍板**：涉及公开签名、返回类型/dtype、异常类型、默认参数或缺失/时区语义变化时，先对齐方案获批准再改代码与契约文档。

## 3. 核心架构红线

- **真容器与原生读取**：`Pydt`/`Pddt`/`Pldt` 分别真继承 `datetime`/`pandas.DatetimeIndex`/`polars.Series`。按真实类身份、dtype/unit/tz 与原生存储（含 `str`/`int` 子类）分流，不按类型名猜；保护外部真实协议、回调与原异常（含 `take`/`repeat` 完整委托宿主）。
- **Python／Rust 分层与 Expr 隔离**：共同日历、解析与单位走最小共享 Rust 内核，禁 panic 跨 FFI；批量运算保持原生缓冲，不逐行调公开标量类。Polars Expr 创建时固定配置快照，**worker 只处理 Rust 字段与 typed buffers，严禁接触 Python 对象或重新 attach**。
- **单位、真纳秒与有效位**：已有对象固定 `unit`，不静默升降、截尾或变 NaT。`Pddt` 支持 `s/ms/us/ns`（`i64::MIN` 为 NaT）；`Pldt` 支持 `ms/us/ns`（独立 validity，可保留有效 `i64::MIN`）。保留真实 ns 至各自出口；数值参数拒 `bool` 混入；失败必须原子，不修改源、不交付半结果。
- **核心语义与错误契约**：严格区分日历移动、固定经过时长与单位边界计数；区分 naive 本地化与 aware 时刻转换，集中处理 DST 策略。新日期子类构造与浅/深复制/pickle 恢复职责分离。自有错误遵循 E01–E32（真实公开入口、阶段、可靠位置、安全预览，仅在失败冷路构造）。核心仅依赖 `NumPy`/`packaging`（Windows 加 `tzdata`），`pandas`/`Polars`/`dateutil` 按需加载并守版本警告与自由线程无 GIL 资格。

## 4. 工程原则与反补丁

按以下顺序决定实现与验证范围，详见[核心断言 C04/C07/C23/C26](docs/decisions/core-assertions.md)与[本机验证](docs/development.md)。

1. **共享优先与双向隔离。** 写新逻辑前先查[共享能力表](docs/architecture.md)与四个根入口
   `crates/rstimes-core`、`crates/rstimes-polars`、`rust/` 顶层共享桥接和 `src/rstimes/_core/`。
   同语义能力下沉共享层，禁止各端复制微改。共享内核不引入宿主特化开关，薄壳出口优化留在各端。
   复用时保留已批准的单位、有效位、回调与失败阶段差异。
2. **边界强校验，内部靠类型。** Python 参数、R13 独立插件载荷、C22 反序列化各在入口一次校验结构和语义值域。
   内部用类型承载不变量，消除重复判空和无据防御。删校验前证明同入口同阶段已覆盖，且无外部可变别名或回调重入。
   优先标准类型与集中编解码、桥接原语。用 `bool`、`Option` 或 `enum` 表达状态，禁用可碰撞哨兵、散落的裸 C-API 胶水和类型名猜测。
3. **安全边界零妥协。** `crates/` 保持 `#![forbid(unsafe_code)]` 和零 PyO3，Expr worker 零 Python 接触，禁 panic 跨 FFI。
   Arrow 输入核定义模块中的真实身份，校验与使用取同一快照，防止检查后替换。C 字符串边界防内嵌 NUL。
   可重入 Python 准备放初始化锁外，禁用 `PyOnceLock::get_or_try_init` 和锁内 `import`。静态守卫不能替代有限重入单测。
   禁吞涉及用户回调或真实运行故障的 `PyResult` 错误。错误预览有界，避免整串复制大输入。
   新增或实质修改宿主 `unsafe` 时写明真实 `// SAFETY:` 不变量并配单测。
4. **精简与根因修复。** 保持控制流直接清晰。未经批准不改公开契约，非公开内部实现不为旧写法背兼容包袱。
   核全矩阵环境标记，保留 C05.2 的 `DependencyWarning` 告警、升错与重试契约后，删除不可达的低版本兼容分支。
   矩阵内差异优先能力探针，注明上游原因与退出条件。删除死代码、临时豁免及完整公开调用实测收益未达门槛的复杂快路。
   在根因层一次修透，禁止调用点堆特判、针对窄基准特判、给共享函数塞模式开关或兜底吞错。
   根治触及公开契约变更、授权范围或人工审批闸门时停下报告。
5. **入口原生下沉与单一真相源。** 按[代码地图](docs/architecture.md)与 `C04` 分配公开入口：
   能由 Rust 直出的自有计算去掉无业务逻辑的 Python 转发壳，同阶段准备集中完成，保留绑定、真实协议、宿主委托与状态边界。
   原生或动态公开接口以 `.pyi` 为单一静态真相源，入口迁移时同步运行期签名/文档核验与门禁，不为形式统一破坏契约或跳过实测门槛。

## 5. 契约、代码与证据索引

改模块前查现行契约。行为或签名变更同步源码、存根、docstring、文档与 demo。
改 Polars 接口须重生成并核验 `pldt.pyi`，改扩展接口须手工同步 `_native.pyi` 并核验安装包，步骤见[类型检查](docs/type-checking.md)。

| 需要什么 | 去哪里查 |
| --- | --- |
| 代码地图与本机环境命令 | [docs/architecture.md](docs/architecture.md) · [docs/development.md](docs/development.md) |
| 产品要求与逐条核心断言 | [docs/decisions/requirements.md](docs/decisions/requirements.md)（R01–R18）· [docs/decisions/core-assertions.md](docs/decisions/core-assertions.md)（C01–C26）· [docs/decisions/README.md](docs/decisions/README.md) |
| 现行补充契约 | [NumericParsing.md](docs/NumericParsing.md) · [isocalendar Int64 决定](docs/decisions/isocalendar-year-int64-20261123.md) |
| 2026-10/11 冻结历史行为契约原件（不作现行代码组织范本） | [Pddt 最终决定](docs/Pddt重写最终讨论决定-20261026.md) · [PLDT/Delta 纳秒决定](docs/PLDT与Delta纳秒升级最终讨论决定-20261030.md) · [依赖与发行](docs/依赖与跨平台发行最终讨论决定-20261028.md) · [原生内核与线程](docs/rsTimes原生内核-Pyright-NoGIL统一项目最终讨论决定-20261102.md) |
| 依赖、类型、无 GIL 与发行 | [pyproject.toml](pyproject.toml) · [docs/type-checking.md](docs/type-checking.md) · [docs/free-threaded-python.md](docs/free-threaded-python.md) · [docs/RELEASING.md](docs/RELEASING.md) |

**证据归属**：用独立预期验证结果，区分实跑、源码可证与未验证，不得绕过编译／Pyright 门禁，不得未实跑宣称通过或隐瞒失败；所有功能／性能结论严格绑定确切产物 SHA、ABI 与依赖视图，引用历史报告或 A/B/C 代号时注明产品树与比较基线，不把旧工件或未合入候选成绩套给当前版。
