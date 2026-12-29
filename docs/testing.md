# 测试规范

## 按最高影响选择验证范围

凡改变 wheel 或 sdist 内容、元数据或构建过程，或影响存疑，一律走完整档。根 `README.md`、`LICENSE`、`NOTICE*` 和随包资源也在此列。混合改动取最高档，定向快测不能替代交付验收。

- **文档快验**仅限明确不入包且不影响构包的文档和指令。在仓根执行下列命令核对链接目标与 Pages 版本，另查页内锚点、私有路径仅用行内代码及指令变更的专项体检结果。
- **测试与工具**在快验外加跑当前树卫生、受影响测试、违规样本与合法反例。涉及打包、存根或公开面判定时升级完整档。
- **完整档**先在仓根取得当前树卫生、格式、静态检查和 Rust 三包双档（`debug`、`release`）非空收据，再离线构建、隔离安装，从源码外验证安装实物。两类证据必须对应同一产品树，分别记录提交、构建产物指纹、ABI 与依赖视图。

```sh
python -I -B -m pytest -p no:cacheprovider tests/guards/test_packaging_and_docs_guards.py -k active_documentation
```

## 构建前必跑

在仓根按[本机开发](development.md)配置锁版工具链、私有 Cargo 缓存、`run_dir` 与 `PYO3_PYTHON`。本机离线执行以下命令，任一步失败即停。

```sh
project="$PWD"
python -I -B -S tools/check_test_hygiene.py
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
python -I -B -S tools/verify_rust_tests.py --workspace --locked --offline --lib --receipt "$run_dir/debug.json"
python -I -B -S tools/verify_rust_tests.py --workspace --release --locked --offline --lib --receipt "$run_dir/release.json"
```

[构建工作流](../.github/workflows/build.yml)的 `matrix` 在安装依赖和展开矩阵前运行同一卫生命令。`rust` 显式设 `needs: matrix`，卫生失败或选矩阵取消时不启动。通过后执行 fmt、clippy 和两档验证（CI 可联网，省略离线与本机收据参数）。每档分别核 rstimes-core、rstimes-polars、rstimes 三个库各一次真实运行，通过数大于零，失败、忽略、过滤均为零。禁止仅编译或列举。新增 Cargo 集成目标须先补运行与验数，含 `tests/*.rs`、`tests/*/main.rs` 和显式 `[[test]]`。

## 安装与分层回归

用 `--locked --offline` 构建，按 ABI 和通道分别准备隔离环境，安装本次 wheel。切到源码外的 `run_dir`，使用绝对路径。先用 `-I -B` 核解释器、包路径、版本、依赖视图和 wheel 内与安装后的原生扩展 SHA-256，缺件或不一致立即失败。禁设 `PYTHONPATH=src`、`PYTHON_GIL`、`PYTEST_ADDOPTS`、`PYTEST_PLUGINS`，禁用 `-O` 和 `PYTHONOPTIMIZE`。不向共享目录写入。

将 `py` 指向该环境解释器，`lane` 取下表各值，`out` 为每次独立的新证据目录。省略通道默认 product，旧参数 `--core` 和 `--with-oracle` 分别等同 core 和 oracle。

```sh
cd "$run_dir"
"$py" -I -B "$project/tools/run_release_tests.py" --lane "$lane" --junitxml "$out/tests.xml"
"$py" -I -B -S "$project/tools/_test_receipt.py" "$out/tests.xml" "$lane"
```

| 通道 | 环境与责任 |
| --- | --- |
| fast | 最小包和 pytest，离线快检，排除可选参数和 heavy。连续两次核无新增 .pytest_cache 或 .pyc。 |
| core | 同一最小环境，含重型核心与看门狗。 |
| core-polars | 核心加 Polars 和 Pldt，排除 pandas、dateutil、Oracle、Arrow 参数。 |
| public | 带 pandas、Polars、dateutil 的公开验证子集，含看门狗。 |
| product | 完整产品依赖，排除冻结对照专属模块与指定实比节点。覆盖 cp313、cp314、cp314t、cp315、cp315t。 |
| oracle | 独立 pandas 2.3.3、cyTimes 3.1.0 对照环境，含产品与真实对照。 |
| arrow | 安装真实 PyArrow，逐组核输入、输出和有效位。发行按原生矩阵指定平台与版本验收。 |

[pytest 配置](../pyproject.toml) 启用 `--strict-markers`。按模块、函数或参数标真实依赖。核心清单先经 AST 排除顶层可选导入，混合模块延迟加载，按节点筛选。标记与通道分工如下。

- `core` 仅需最小包和 pytest，`polars` 对应 Series 与 Expr，`pandas` 对应 pandas 适配与 DatetimeIndex，`dateutil` 对应解析与相对日历。
- `arrow` 要求真实缓冲与有效位，`oracle` 要求冻结上游实比。私有层与活源若启用，独立入口、环境、凭据与收据，同标准验数，禁止混入快检。
- `heavy` 隔离调度、子进程或重计算，`free_threaded` 验并发与 GIL，`narrow_probe` 仅观测黑盒不可见的中间状态。`@pytest.mark.narrow_probe` 在 [对象分派](../tests/pldt/test_missing_object_dispatch.py) 观察回调与列表降级时默认日期冻结、规则刷新，在[调用边界](../tests/test_review_call_boundaries.py) 观察 strptime 绕过通用初始化、最终包装只导出一次。保留行为断言和隔离理由。

## 发行门禁离线回归

- 本地 `fast` 和 `core` 均运行[工作流守卫](../tests/guards/test_ci_workflow_guards.py)。按调度表展开 `full` 和 `pilot` 的作业与 wheel 验证步骤，核托管机映射、写权限隔离、短留存与末步清理。用内存变异验证拒收，`pilot` 不上传 `stage-*`。
- [逐轮验签](../tests/test_release_history_gate.py)覆盖全分页、跨轮继承、托管机取消实证与失败上限。[公网发行](../tests/test_public_distribution_gate.py)离线回放触发来源、历史矩阵、写前漂移、公开附件和 PyPI 读回。三种合成布局始终运行。仅当本地备齐离线所需的全部 Git 对象时，自动回放全部八个历史标签。
- [优化模式守卫](../tests/test_release_optimize_guard.py)检查发行工具，动态扫描 `.github/workflows/*.yml` 和 `.github/actions/*/action.yml` 的全部内联 `PYCODE`，核对定界符配对及内部 Polars 运行时指纹与 Windows 环境写入两步。逐段验证在业务读写前拒绝 `-O` 和 `PYTHONOPTIMIZE=1`（含 `-I`）。工具入口另加 `-S` 复验两种拒收。该重型模块走 `core`，不混入 `fast`。

## 实跑证据与跳过责任

运行器传 `-p no:cacheprovider`，禁插件自动加载，先使旧 XML 和收据失效。pytest 活钩子与新 XML 互证，普通 `passed_cases > 0`、失败和错误为零。[对象解析](../tests/parser/test_object_parse.py) 的 unittest `subTest` 单列为 `passed_subtests`，须等于 XML 测试数减 testcase 节点数。子测试、收集、全跳过、预期失败和 Rust 成绩均不能抵普通通过。逐通道保留命令、退出码、XML、同名 .receipt.json 与独立读回结果。

可选依赖确实缺失时由测试声明具体跳过理由，嵌套缺包、二进制损坏和真实异常必须传出。按[运行器](../tools/run_release_tests.py)为当前环境选定的清单，由[收据工具](../tools/_test_receipt.py)分两级验收。过滤运行不能签收必跑项，失败、xfail 和 XPASS 均拒收。

- **必跑模块**每个至少有 1 条普通通过。模块中其他项有合规跳过时，仍须独立核验必跑参数组。
- **必跑参数组**必须命中非空节点集，组内全部参数和子节点须 100% 普通通过。漏选、跳过或带 `xfail` 标记均失败，模块通过不能抵消。

逐环境核 Oracle 实比、3.14+ PEP 590、自由线程并发构造帧与 GIL、pandas 3 默认精度及 `ARROW_TEST_TARGETS`。在 [3.14t 和 3.15t](free-threaded-python.md) 正常启动、导入后、真实计算后三次 `sys._is_gil_enabled()` 均须为 `False`。

## 实物、类型与文档

本机从源码外使用已核实的隔离安装，按[类型环境](type-checking.md)准备 `typing_python`、锁版 Node 和已核实的对照包目录 `ORACLE_PACKAGE`。完整档逐一执行三种目标版本的锁版 Pyright 全检，再检查公开文档和生成存根。

```sh
for version in 3.13 3.14 3.15; do
  "$typing_python" -I -B "$project/tools/check_typing.py" --full --python-version "$version" \
    --oracle-package "${ORACLE_PACKAGE:?}" --evidence-dir "$out/types-$version" || exit 1
done
"$typing_python" -I -B "$project/tools/check_public_docs.py" --strict-standalone-examples --evidence-dir "$out/docs"
"$typing_python" -I -B "$project/tools/generate_pldt_stubs.py" --check
```

`check_docs` 按动态发现的公开模块逐一核对收据。预期清单非空且无重复，报告行须与清单同序一一对应，每行定义数大于零，总定义数等于各行之和，全包至少执行一个示例。启用 `--strict-standalone-examples` 时，每个以空行分隔的 doctest 块都在全新的 `-I -B` 隔离解释器与空命名空间内独立执行（避免前置 `import rstimes.pldt` 掩盖后续块缺导入），并在 `public-docs-audit.json` 记录 `strict_standalone_examples`、`example_blocks`、`failed_example_blocks`、`native_sha256` 与 `stub_sha256`。本机离线跑通仅证明当前平台与环境，跨平台全矩阵与公开包验收另由远端发布 CI 实证。

发行另按[发行指引](RELEASING.md)匹配平台、版本、模式与自由线程参数，读回 `verification.json`。以下是 macOS arm64 常规 3.15 公开档示例。`verify_wheel.py` 会重建脚本所在仓库的 `.local/wheel-verification/` 下对应环境并调用 pip，仅在独立发行副本中使用。离线时设置 `PIP_NO_INDEX=1` 和指向完备依赖的 `PIP_FIND_LINKS`。

```sh
"$py" -I -B -S "$project/tools/verify_wheel.py" --mode public --platform-id macos-arm64 \
  --python-minor 3.15 --directory "$run_dir/dist" --evidence "$out/wheel"
```

常规夹具只读，设置 `RSTIMES_RECORD_FIXED_PANDAS3` 即失败。仅显式复录时用 NumPy 与 pandas 3.0.6 环境执行 `python -I -B "$project/tools/record_fixed_pandas3.py" --output <新路径>`，不加 `-S`，单独审阅差异，禁止覆盖冻结文件。

## 边界回归与守卫

- 跨 FFI 时用内嵌 NUL、同名伪类型、检查后可变输入及回调抛错核验身份、快照和原异常。对插件和反序列化分别直送坏版本、截断记录与越界字段，核实失败阶段、源不变且无半成品。
- [Rust 守卫](../tests/guards/test_rust_guards.py)扫描生产代码中手写的 `extern "C" fn` 定义，含宏模板，排除函数指针类型。核对直接或同模块有限委托的 `catch_unwind`、PyO3 蹦床或仅返回零的空初始化，另核 Capsule 所有者释放在保护内。对两个共享包中派生 `Deserialize` 的具名字段结构体逐项核 `deny_unknown_fields`，追查透明包装和无标签枚举的记录来源。
- 可重入缓存改动必须在限时子进程实测有限重入，静态扫描无法证明无死锁。用 [NumPy 与 dateutil 准备回调](../tests/test_final_decisions_types.py)和[时区描述符](../tests/pydt/test_zone_movement.py)核内外调用结果。对 `rust/python_cache.rs` 的 `get_or_prepare` 验证准备失败不发布、原错传出且可重试，嵌套成功先发布时外层复用该值。
- [Python 守卫](../tests/guards/test_python_guards.py)用 AST 禁止运行期直导 `collections.abc`。子进程受控暂停父包初始化，并发冷导入后核子模块身份与真实计算异常。另用 `get_type_hints` 和 `inspect.signature(..., eval_str=True)` 验证运行期注解与签名，检查延迟类型别名。
- [类型与文档守卫](../tests/guards/test_typing_and_docs_tooling.py)用破坏样例核动态公开面、懒加载覆盖和 `Raises` 两阶段缺项，核 `_native` 元组清单与 10 处运行期词表的 AST 漂移，以及正负夹具诊断增量。范围见[类型检查指南](type-checking.md)。
- 涉及 Polars 表达式时分别核建图、`collect_schema()`、`select` 和惰性 `collect`，必要时加流式执行。选回目标列核值、类型、名称与有效位，独立断言各阶段失败。

## 维护边界与失败处置

七类核心覆盖只增不减。

1. 双自由线程 ABI 三点无 GIL 与并发安全。
2. 完整原生矩阵、打包排除与优化启动拒收。
3. 按[异常标准 Q1–Q8](decisions/exception-standard-20261226.md)核错误归属、阶段、位置与安全预览。
4. 锁版 Pyright 的正负夹具与逐行拒收规则，`_native.pyi`、`pddt.pyi`、`pldt.pyi` 与公开 doctest。
5. cyTimes 3.1.0 冻结对照、4,588 条解析记录与 218 条 pandas 范围记录。
6. 共享 Rust 包禁用 `unsafe`、Expr 工作线程禁止接触 Python、C 字符串防内嵌 NUL。
7. 固定单位、真纳秒、有效位、Arrow 跨语言、时区与 DST、复制和状态协议。

复用 [无状态原语](../tests/_support/rstimes_test_support/) 的 subproc、watchdog、packaging、pldt_fixtures 与 parser_oracle，禁止跨测试导入、万能基类和代理。子进程用 `-I -B` 和超时，受监督进程须限时启动、执行和回收。按业务域组织，禁止按工单拆碎、靠墙钟猜交错、吞错、只回显输入的模拟对象 或绑定私有实现和非契约文案。

先解耦消费者，再删并。原位保留 [Delta 语料](../tests/delta/cases.py)、[解析语料](../tests/parser/cases.py) 和[行为记录](../tests/parser/data/behavior_revision_common.json)。解析基准将 cases.py 全文纳入程序指纹（N8），即使只修包名也要在新树重新冻结，旧配置绑定旧树，禁止回写旧证据或放宽比较。逐类记录旧测试承接行为或重复依据，用同一产物前后实跑。测试迁移映射随审查证据存入 Orca Item。

卫生守卫只查当前树（含未提交文件），与历史范围门禁独立。按文件、行号、规则和修复动作定位，补违规样本与合法反例，复跑[守卫](../tests/guards/)和受影响通道。禁止放宽规则、豁免或用静态清点代替实跑。测试维护任务中发现 `src/`、`rust/` 或 `crates/` 生产真缺陷立即停报，保留复现与实物身份，另立生产修复，禁止顺手改生产或用跳过或忽略掩埋。

本次引入的失败修正后重验。环境缺件或遇既有红灯时停报，列明未验证范围，禁止静默换包、绕过必跑项或沿用旧收据。
