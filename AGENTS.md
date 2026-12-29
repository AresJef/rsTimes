# rsTimes

## 工作区

仓根先核 `git status --short --branch`、`git rev-parse HEAD`。未授权不覆盖改动。
默认 Orca 工作树，`orca.yaml` 五项共享目录只读，禁写主仓 `.local/dev/`。
计划、审查证据归 Orca Item，构包、试验留本树 `.local/runs/`，`tasks/` 只读归档。
Orca 外手建独立隔离根登记至主仓 `.local/隔离目录登记.md`。

**先获明确授权**
- 改公开签名、返回类型/dtype、异常、默认值、缺失/时区语义。
- 增升依赖、Git 写入、切换/回退采用版、公开发布、清理目录（按精确路径删后读回）。
- 改独立 Pages 树 `.local/worktrees/pages/`，默认仅列影响项。

安全与无 GIL 并发＝已批准公开契约与外部协议＞精简、性能、原生下沉。
冲突未决停报。删旧前反查正常、拒绝、失败与回退。

## 红线

**底座**
- `crates/` 守 `#![forbid(unsafe_code)]`、零 PyO3。宿主新增或实改 `unsafe` 写 `// SAFETY:` 并配单测。
- 手写 `extern "C" fn`、C 槽及 Capsule 用 `catch_unwind` 防 panic 越界。批量分配 `try_reserve`，失败返 `MemoryError`。Arrow 等外部输入核定义模块真实类，同快照验用。C 字符串防内嵌 NUL。
- 外部身份缓存用有界弱引用，锁外释放，基类与描述符强引用保活。可重入准备放锁外，禁锁内 `import` 和 `PyOnceLock::get_or_try_init`。运行期禁直接导入 `collections.abc`，用 `from collections import abc as _abc`。仅静态用 `if TYPE_CHECKING:`，保签名求值绑定。
- Expr 建图冻结配置，工作线程零 Python。插件具名载荷加 `#[serde(deny_unknown_fields)]`。配置并发写冲突报 `RuntimeError`。

**输入**
- 自有参数按 10 角色、真实类、原生存储分流，禁猜类型名。数值槽拒布尔，注解禁宽放 `SupportsFloat`，运行期拒 `Decimal`、`Fraction` 和仅有 `__float__` 者。
- 真实 `float` 及子类按浮点角色读原生值。其余合法 `__index__`（含双协议）按角色读一次。裸刻度拒非 NaN 浮点。
- 分流前拒 `bytes/bytearray/memoryview`，转换前查原始物理浮点类型。静态选项先于外部回调，空输入同验。7 组 10 元组闭集源自 `_native`。
- 已有对象锁单位，真 ns 保至出口。`Pddt` `s/ms/us/ns`、NaT 哨兵，`Pldt` `ms/us/ns`、独立有效位。

**输出**
- Q1–Q8 单一异常树，跨端同因同类。失败不改源、不交半成品，除 `Configs`、恢复与真实回调副作用。
- 自有错误创建点确权，冷路补真实入口、参数、阶段与可靠位置。预览按原始绝对位置限 96 码点，免钩子。
- 字符串值确需 UTF-8 且编码失败按 D1 转 `ValueError`，保 `__cause__`。合法代理分隔符、非法关键字、解析与配置依 D1。
- 外部属性/回调窄包，保原对象及原因链。`_EntryNote` 线程隔离，`Pydt.__replace__` 与 `Pldt` MRO 隔离覆写。Polars 规划/执行出无括号 `ComputeError`。宿主完整委托含 `take/repeat` 不包装。

**Rust 与存根**
- 同语义算法入共享核，禁宿主开关，出口优化留薄壳。自有计算去 Python 空壳与同阶段多跳 FFI，批量不逐行调公开标量。保真实继承、绑定与委托，构造与恢复分离。
- 运行期文档仅留单行摘要，`.pyi` 统管公开签名与文档（`errors.py` 内联）。扩展手工同步 `_native.pyi`。`src/rstimes/pldt.pyi` 禁手改，改模板用 `tools/generate_pldt_stubs.py` 重生并验包。
- 可选依赖守 C05.2 懒加载、低版告警、升错与重试。核全矩阵环境标记，只删证实不可达的低版分支。

## 验收

混改取最高档。改 wheel/sdist 内容、元数据、构包或存疑走完整档，含根 `README.md`、`LICENSE`、`NOTICE*` 与随包资源。

- **文档/指令快验**限不入包且不影响构包。仓根跑
  `python -I -B -m pytest -p no:cacheprovider tests/guards/test_packaging_and_docs_guards.py -k active_documentation`。
  人工核私有路径反引号、页内锚点。指令体检零 FAIL。
- **测试工具与守卫**加跑仓根 `python -I -B -S tools/check_test_hygiene.py`、相关单测、破坏/合法样例。涉打包、存根或公开面判定升完整档。
- **完整档·同树仓根** `cp -RH` 备私有 `CARGO_HOME`，跑卫生、`cargo fmt --all -- --check`、
  `cargo clippy --workspace --all-targets --locked --offline -- -D warnings`。
  `tools/verify_rust_tests.py` 三包 `debug/release` 非空通过。再以 `.local/toolchains/maturin build --release --locked --offline` 构包并隔离安装。
- **安装后·源码外** `-I -B` 核路径、版本及包内外原生 SHA-256。禁 `PYTHONPATH=src`、`PYTHON_GIL`、`-O`、`PYTHONOPTIMIZE`。
  跑 `tools/run_release_tests.py` 对应通道，`tools/_test_receipt.py` 读回。跑 `tools/check_public_docs.py`、`tools/generate_pldt_stubs.py --check` 与锁版 Pyright 3 版本全检。
  Expr 核建图、`collect_schema()`、`select`、惰性 `collect`。并发核 `3.14t/3.15t` 启动、导入、实算后 `sys._is_gil_enabled() is False`。提速按同结果同工作量完整公开调用配对实测。

须全过。新错修后重验。环境缺件、既有红灯或生产真缺陷停报未验范围，禁换包、放宽门禁或跳例。
结论绑定产品树、产物指纹、ABI、依赖视图，区分实跑、源码可证与未验证。

## 索引

|任务|入口|
|---|---|
|裁决|[原则与顺位](docs/decisions/README.md)|
|行为|[需求](docs/decisions/requirements.md)、[断言](docs/decisions/core-assertions.md)|
|实现前|[共享表](docs/architecture.md)|
|输入|[参数](docs/decisions/param-type-standard-20261226.md)|
|错误|[异常](docs/decisions/exception-standard-20261226.md)|
|专项|[原生决议](docs/decisions/shared-native-wave-a-20261217.md)、[数值解析](docs/NumericParsing.md)、[周历年](docs/decisions/isocalendar-year-int64-20261123.md)|
|环境|[本机](docs/development.md)、[自由线程](docs/free-threaded-python.md)|
|通道|[测试](docs/testing.md)|
|存根|[类型检查](docs/type-checking.md)|
|发行|[配置](pyproject.toml)、[矩阵](.github/native-matrix.json)、[发行](docs/RELEASING.md)|
