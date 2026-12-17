# rsTimes 本机开发与 Orca Worktree 指南

日常采用 **Orca Native worktree** 模式隔离开展任务，仓库根目录由 [orca.yaml](../orca.yaml) 提供跨平台工作树默认配置。

## Orca Worktree 与目录边界

开工先核对 `git status --short --branch` 与 `git rev-parse HEAD`。核对任务指定的本地基线或主线，再创建或复用 Orca worktree。修改前按[共享能力表](architecture.md)查现有实现。合并和清理须另获授权。

| 目录 / 名称 | 路径 | 归属与隔离策略 |
| --- | --- | --- |
| 产品源码与构建配置 | `src/rstimes/`、`crates/`、`rust/`、`Cargo.toml`、`pyproject.toml` | Git 跟踪，全 worktree 独立检出。 |
| 测试与基准 | `tests/`、`benchmarks/`、`tools/` | Git 跟踪，正式测试、发布校验与性能基准入口。 |
| 示例与对外文档 | `demo/`、`README.md`、`docs/` | Git 跟踪；`docs/decisions/` 保存现行批准契约，[发行档案](releases/) 保存公开发行记录。 |
| Orca 只读共享基础设施 | `.local/toolchains`、`.local/cache/cargo`、`.local/adopted`、`.local/releases`、`tools/typing/node_modules` | `.gitignore` 忽略；由 [orca.yaml](../orca.yaml) 通过 `worktree.sharedDirectories` 原生链接至新 worktree（外部克隆无此目录时自动跳过），**只读使用，不得写入污染**。 |
| Worktree 私有构建与试验区 | `.local/cache/target`、`.local/runs/` | **各 worktree 必须独立**，避免并行 Cargo 编译互锁及试验 venv 互相污染；Orca 移除 worktree 时随目录一并清理。 |
| 主工作区只读对照资产 | `.local/dev/`、`tasks/`、`reference/`、`.local/worktrees/pages/` | 仅留主工作区，不挂入子 worktree；**严禁覆写 `.local/dev/`**。 |

**登记与清理**：Orca 托管的 worktree 由 Orca 自身生命周期追踪与清理，无需手工登记。仅在 Orca 之外手工创建独立源码副本或外部持久化目录时，在主仓本机表 `.local/隔离目录登记.md` 登记位置、基线与用途。结项时列出本次遗留的可清理路径，获用户明确授权后按精确路径删除并删后读回。

严禁在共享只读目录内直接运行 `npm ci` 或 `pip install`。[示例指南](../demo/README.md)和[类型检查指南](type-checking.md)中的安装命令面向独立克隆，在 Orca 共享挂载的 worktree 中不得写入 `.local/releases` 或 `tools/typing/node_modules`，请只读复用或经授权改用 `.local/runs/` 下的私有环境。

跨 FFI 时用内嵌 NUL、同名伪类型、检查后可变输入及回调抛错核验身份、快照和原异常。对插件和反序列化分别直送坏版本、截断记录与越界字段，核实失败阶段、源不变且无半成品。

## 离线构建与验证闭环（任意 Orca Worktree 开箱可用）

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

# 1. Rust 质量门禁（与 .github/workflows/build.yml 对齐）
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline --lib
cargo test --workspace --release --locked --offline --lib

# 2. 离线构建 release wheel（指定本机目标 Python 解释器）
PY="$PYO3_PYTHON"
.local/toolchains/maturin build --release --locked --offline \
  -i "$PY" --out "$run_dir/dist"
```

运行 `python -I -B tools/generate_pldt_stubs.py --check` 核对 Polars 存根，运行 `python -I -B tools/generate_unicode_tables.py --check` 核对 Unicode 表。Unicode 检查可重复传入 `--python /path/to/python`，指定本机五种 ABI（3.13、3.14、3.14t、3.15、3.15t）的解释器。

验证新构建的 wheel 时，将其安装到当前 worktree 的隔离环境（如 `.local/runs/dev/venv`），从源码目录外以 `-I -B`（勿设 `PYTHONPATH=src`）核对安装路径、版本与 native SHA-256，再运行回归与检查：

```sh
project="$PWD"
cd "$run_dir"

# 功能回归（对照档加 --with-oracle；核心子集加 --core）
"$run_dir/venv/bin/python" -I -B "$project/tools/run_release_tests.py" --junitxml "$run_dir/tests.xml"

# 公开存根与 doctest 检查
"$run_dir/venv/bin/python" -I -B "$project/tools/check_public_docs.py" --evidence-dir "$run_dir/public-docs"

# 锁版 Pyright 静态类型检查（依赖共享的 tools/typing/node_modules 与 Node 26.7.0，详见 docs/type-checking.md）
"$run_dir/typing-venv/bin/python" -I -B "$project/tools/check_typing.py" --evidence-dir "$run_dir/typing"
# 全量复验（含未使用导入与重复导入，两项均按错误处理）
for version in 3.13 3.14 3.15; do
  "$run_dir/typing-venv/bin/python" -I -B "$project/tools/check_typing.py" --full \
    --python-version "$version" --oracle-package "${ORACLE_PACKAGE:?请指定已核实的 cytimes 包目录}" \
    --evidence-dir "$run_dir/typing-$version" || exit 1
done
cd "$project"
```

按改动补测真实环境。涉及 C-API 时覆盖最低支持版本 `cp313`，涉及频率或兼容逻辑时覆盖受影响的 pandas 2.3.3、3.0.6、3.1.0，涉及并发路径时跑自由线程 `3.14t` / `3.15t`。上面的 Pyright 版本参数只指定目标语言版本。

Wave 1 守卫默认从源码与锁文件验证 workspace，wheel 验证环境可以在无 Cargo 的情况下执行。需要同时执行实际 Cargo workspace 与传递依赖检查时，设置 `RSTIMES_VERIFY_CARGO_WORKSPACE=1` 再运行回归，并沿用上面配置的私有 `CARGO_HOME`。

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

- **性能基准**：`benchmarks/release/r18/`、`benchmarks/release/workday/bench.py` 与 `benchmarks/release/column-paths/` 提供公开配对基准入口，运行 `--help` 查看参数；计时输出写入当前 worktree 的 `.local/runs/` 或任务目录。
- **历史对照资产**：主仓 `.local/releases/<version>/demo-public/` 保留公开演示环境，`.local/dev/` 与 `.local/adopted/` 保留采用及回退实物，`reference/versions/<version>/source/` 保留源码。按实际版本与指纹只读核对。
- **英文文档站（Pages）**：维护源位于主仓 `.local/worktrees/pages/documentation/`（独立 Git 仓）；主仓改动默认只在交付时列出受影响的 Pages 项，经明确授权再修改。

## 用户文案与示例

按读者手上的对象，说清该调哪个入口、会得到什么。普通用法先讲，紧接着写会改变结果的单位、缺失、时区或执行阶段。一个例子只回答一个疑问，输入固定，输出紧跟在调用后。容易选错时就地给短例，相近入口可链接同版的家族对照，简单属性一句话足够。帮助、安装存根和网页分别检查实际接收者、参数栏、结果和深链。惰性表达式实际 select 和 collect，错误示例说明何时失败以及怎样恢复。
