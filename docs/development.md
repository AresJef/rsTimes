# rsTimes 本机开发与 Orca 工作树指南

日常采用 Orca 原生工作树隔离开展任务，仓库根目录由 [orca.yaml](../orca.yaml) 提供跨平台工作树默认配置。

## Orca 工作树与目录边界

开工先核对 `git status --short --branch` 与 `git rev-parse HEAD`。核对任务指定的本地基线或主线，再创建或复用 Orca 工作树。修改前按[共享能力表](architecture.md)查现有实现。合并和清理须另获授权。

| 目录 / 名称 | 路径 | 归属与隔离策略 |
| --- | --- | --- |
| 产品源码与构建配置 | `src/rstimes/`、`crates/`、`rust/`、`Cargo.toml`、`pyproject.toml` | Git 跟踪，各工作树独立检出。 |
| 测试与基准 | `tests/`、`benchmarks/`、`tools/` | Git 跟踪，正式测试、发布校验与性能基准入口。 |
| 示例与对外文档 | `demo/`、`README.md`、`docs/` | Git 跟踪；`docs/decisions/` 保存现行批准契约，[发行档案](releases/) 保存公开发行记录。 |
| Orca 只读共享基础设施 | `.local/toolchains`、`.local/cache/cargo`、`.local/adopted`、`.local/releases`、`tools/typing/node_modules` | `.gitignore` 忽略；由 [orca.yaml](../orca.yaml) 通过 `worktree.sharedDirectories` 原生链接至新工作树（外部克隆无此目录时自动跳过），**只读使用，不得写入污染**。 |
| 工作树私有构建与试验区 | `.local/cache/target`、`.local/runs/` | **各工作树必须独立**，避免并行 Cargo 编译互锁及试验虚拟环境互相污染；Orca 移除工作树时随目录一并清理。 |
| 主工作区只读对照资产 | `.local/dev/`、`tasks/`、`reference/`、`.local/worktrees/pages/` | 仅留主工作区，不挂入子工作树；**严禁覆写 `.local/dev/`**。 |

**登记与清理**：Orca 托管的工作树由 Orca 自身生命周期追踪与清理，无需手工登记。仅在 Orca 之外手工创建独立源码副本或外部持久化目录时，在主仓本机表 `.local/隔离目录登记.md` 登记位置、基线与用途。结项时列出本次遗留的可清理路径，获用户明确授权后按精确路径删除并删后读回。

严禁在共享只读目录内直接运行 `npm ci` 或 `pip install`。[示例指南](../demo/README.md)和[类型检查指南](type-checking.md)中的安装命令面向独立克隆，在 Orca 共享挂载的工作树中不得写入 `.local/releases` 或 `tools/typing/node_modules`，请只读复用或经授权改用 `.local/runs/` 下的私有环境。

计划与审查证据归 Orca Item，原始构包和试验输出放本树 `.local/runs/`。`tasks/` 仅作只读归档。

## 离线构建与验证闭环

在 Orca worktree 根目录用锁定的 Rust 1.99.0 工具链运行以下命令。Cargo 即使离线也可能更新 `.global-cache`。先用 `cp -RH` 解引用共享目录的顶层符号链接，复制到本次运行独有的 `CARGO_HOME`，再运行 Cargo 或 Maturin。已有私有副本可在同一任务内复用。

```sh
export PATH="$PWD/.local/toolchains/rust-1.99.0/bin:$PATH"
mkdir -p "$PWD/.local/runs"
run_dir="$(mktemp -d "$PWD/.local/runs/dev.XXXXXX")"
cp -RH "$PWD/.local/cache/cargo" "$run_dir/cargo"
export CARGO_HOME="$run_dir/cargo"
export CARGO_TARGET_DIR="$PWD/.local/cache/target"
export CARGO_BUILD_JOBS=4
# 运行 Cargo 前指定受支持的 64 位 CPython 3.13+ 解释器
export PYO3_PYTHON="${PY:-$(command -v python3.13)}"
test -x "$PYO3_PYTHON" || exit 1
```

环境就绪后先在仓根跑[构建前门禁](testing.md#构建前必跑)，依次核当前树卫生、`cargo fmt --all -- --check`、Clippy 和 Rust 三包双档非空收据。全部通过后在同一仓根离线构建。

```sh
PY="$PYO3_PYTHON"
.local/toolchains/maturin build --release --locked --offline \
  -i "$PY" --out "$run_dir/dist"
```

将本次 wheel 离线安装到 `run_dir` 下的隔离环境。切至源码外，以该环境的解释器加 `-I -B` 核实包路径、版本和 wheel 内外原生扩展 SHA-256。一致后再按[测试规范](testing.md#安装与分层回归)运行分层回归、`tools/generate_pldt_stubs.py --check`、`tools/check_public_docs.py --strict-standalone-examples` 与[类型检查](type-checking.md)。

运行 `python -I -B tools/generate_unicode_tables.py --check` 核对 Unicode 表。可重复传入 `--python /path/to/python`，指定本机五种 ABI（3.13、3.14、3.14t、3.15、3.15t）的解释器。

按改动补测真实环境。涉及 C-API 时覆盖最低支持版本 `cp313`，涉及频率或兼容逻辑时覆盖受影响的 pandas 2.3.3、3.0.6、3.1.0，涉及并发路径时跑自由线程 `3.14t` / `3.15t`。[测试规范](testing.md)中的 Pyright `--python-version` 参数只指定目标语言版本，不能替代上述真实 ABI 实测。

Rust 守卫默认从源码与锁文件验证工作区，wheel 验证环境可以在无 Cargo 的情况下执行。需要同时执行实际 Cargo 工作区与传递依赖检查时，设置 `RSTIMES_VERIFY_CARGO_WORKSPACE=1` 再运行回归，并沿用上面配置的私有 `CARGO_HOME`。

## 自由线程（3.14t / 3.15t）与 OpenSSL 环境

macOS 上运行自由线程解释器（`3.14.10t` / `3.15.2t`）须指向对应框架目录；核验启动时、导入后、真实计算后三次 `sys._is_gil_enabled()` 均为 `False`（详见 [docs/free-threaded-python.md](free-threaded-python.md)）：

```sh
DYLD_FRAMEWORK_PATH="$(cd "$PWD/.local/toolchains/cpython-3.15.2t" && pwd -P)" \
  "$PWD/.local/toolchains/cpython-3.15.2t/PythonT.framework/Versions/3.15/bin/python3.15t" \
  -I -B -c "import sys; print(sys.version, sys._is_gil_enabled())"
```

如需在这些隔离框架中使用 HTTPS，配合对应普通框架随附的 OpenSSL 与系统可信 CA（`3.15` 对应 `cpython-3.15.2` / `cpython-3.15.2t`）：

```sh
export SSL_CERT_FILE="$(python3 -c 'import ssl; print(ssl.get_default_verify_paths().cafile)')"
export DYLD_FRAMEWORK_PATH="$PWD/.local/toolchains/cpython-3.14.10t"
export DYLD_LIBRARY_PATH="$PWD/.local/toolchains/cpython-3.14.10/Python.framework/Versions/3.14/lib"
```

## 性能基准、历史对照与 Pages 维护

- **性能基准**：`benchmarks/release/r18/`、`benchmarks/release/workday/bench.py` 与 `benchmarks/release/column-paths/` 提供公开配对基准入口，运行 `--help` 查看参数；计时输出写入本树 `.local/runs/`。
- **历史对照资产**：主仓 `.local/releases/<version>/demo-public/` 保留公开演示环境，`.local/dev/` 与 `.local/adopted/` 保留采用及回退实物，`reference/versions/<version>/source/` 保留源码。按实际版本与指纹只读核对。
- **英文文档站（Pages）**：维护源位于主仓 `.local/worktrees/pages/documentation/`（独立 Git 仓）；主仓改动默认只在交付时列出受影响的 Pages 项，经明确授权再修改。

## 用户文案与示例

按读者手上的对象，说清该调哪个入口、会得到什么。普通用法先讲，紧接着写会改变结果的单位、缺失、时区或执行阶段。一个例子只回答一个疑问，输入固定，输出紧跟在调用后。容易选错时就地给短例，相近入口可链接同版的家族对照，简单属性一句话足够。帮助、安装存根和网页分别检查实际接收者、参数栏、结果和深链。惰性表达式实际执行 `select` 和 `collect`，错误示例说明何时失败以及怎样恢复。
