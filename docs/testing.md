# 测试规范

对齐 **test-craft v1.0.0**。升级时按版本逐条复核差异，同步本页、运行器和守卫。其他开发与发行入口链接本页。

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

用 `--locked --offline` 构建，按 ABI 和通道分别准备隔离环境，安装本次 wheel。切到源码外的 `run_dir`，使用绝对路径。先核解释器、包路径、版本、依赖视图和 wheel 内外 native SHA-256，缺件或不一致立即失败。禁设 `PYTHONPATH=src`、`PYTHON_GIL`、`PYTEST_ADDOPTS`、`PYTEST_PLUGINS`，禁用 `-O` 和 `PYTHONOPTIMIZE`。不向共享目录写入。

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
- `heavy` 隔离调度、子进程或重计算，`free_threaded` 验并发与 GIL，`narrow_probe` 仅观测黑盒不可见的中间状态。四处 `@pytest.mark.narrow_probe` 分别在 [对象分派](../tests/pldt/test_missing_object_dispatch.py) 观察回调与列表降级时默认日期冻结、规则刷新，在[调用边界](../tests/test_review_call_boundaries.py) 观察 strptime 绕过通用初始化、最终包装只导出一次。保留行为断言和隔离理由。

## 发行门禁离线回归

- 本地 `fast` 和 `core` 均运行[工作流守卫](../tests/guards/test_ci_workflow_guards.py)。按调度表展开 `full` 32 作业、40 个 wheel 验证步骤与 `pilot` 10 作业、8 个 wheel 验证步骤，核托管机映射、写权限隔离、短留存与末步清理。用内存变异验证拒收，`pilot` 不上传 `stage-*`。
- [逐轮验签](../tests/test_release_history_gate.py)覆盖全分页、跨轮继承、托管机取消实证与失败上限。[公网发行](../tests/test_public_distribution_gate.py)离线回放触发来源、历史矩阵、写前漂移、公开附件和 PyPI 读回。 The three synthetic layouts always run, and all eight historical tags are replayed automatically only when every required Git object is available locally for offline use.
- [优化模式守卫](../tests/test_release_optimize_guard.py)核 15 个发行工具与 18 段内联 `PYCODE`，在 I/O 前拒绝 `-O` 和 `PYTHONOPTIMIZE=1`（含 `-I`）。工具入口另加 `-S` 复验两种拒收。该重型模块走 `core`，不混入 `fast`。

## 实跑证据与跳过责任

运行器传 `-p no:cacheprovider`，禁插件自动加载，先使旧 XML 和收据失效。pytest 活钩子与新 XML 互证，普通 `passed_cases > 0`、失败和错误为零。[对象解析](../tests/parser/test_object_parse.py) 的 unittest `subTest` 单列为 `passed_subtests`，须等于 XML 测试数减 testcase 节点数。子测试、收集、全跳过、预期失败和 Rust 成绩均不能抵普通通过。逐通道保留命令、退出码、XML、同名 .receipt.json 与独立读回结果。

可选依赖确实缺失时由测试声明具体跳过理由，嵌套缺包、二进制损坏和真实异常必须传出。按[运行器](../tools/run_release_tests.py)的 required 清单核必跑模块与参数组（H5），漏选、跳过、xfail 或 XPASS 均失败。逐环境核 Oracle 实比、3.14+ PEP 590、自由线程并发构造帧与 GIL、pandas 3 默认精度及 `ARROW_TEST_TARGETS`。在 [3.14t 和 3.15t](free-threaded-python.md) 正常启动、导入后、真实计算后三次 `sys._is_gil_enabled()` 均须为 `False`。

## 实物、类型与文档

在源码外用目标解释器验 wheel。下例为 macOS arm64 常规 3.15 公开档，按[发行指引](RELEASING.md)匹配平台、版本、模式与自由线程参数，核 verification.json。离线时设置 `PIP_NO_INDEX=1` 和指向已备齐依赖的 `PIP_FIND_LINKS`。按[类型环境](type-checking.md)准备 `typing_python`、锁版 Node 和已核实的对照包目录 `ORACLE_PACKAGE`。

```sh
"$py" -I -B -S "$project/tools/verify_wheel.py" --mode public --platform-id macos-arm64 \
  --python-minor 3.15 --directory "$run_dir/dist" --evidence "$out/wheel"
for version in 3.13 3.14 3.15; do
  "$typing_python" -I -B "$project/tools/check_typing.py" --full --python-version "$version" \
    --oracle-package "${ORACLE_PACKAGE:?}" --evidence-dir "$out/types-$version" || exit 1
done
"$typing_python" -I -B "$project/tools/check_public_docs.py" --evidence-dir "$out/docs"
"$typing_python" -I -B "$project/tools/generate_pldt_stubs.py" --check
```

公开文档七个模块各自定义均须非零，且全部模块合计至少执行一个示例。常规夹具只读，设置 `RSTIMES_RECORD_FIXED_PANDAS3` 即失败。仅显式复录时用 NumPy 与 pandas 3.0.6 环境执行 `python -I -B "$project/tools/record_fixed_pandas3.py" --output <新路径>`，不加 `-S`，单独审阅差异，禁止覆盖冻结文件。

## 维护边界与失败处置

七类核心覆盖只增不减。

1. 双自由线程 ABI 三点无 GIL 与并发安全。
2. 40 路原生矩阵、打包排除与优化启动拒收。
3. 按[异常标准 Q6–Q7](decisions/exception-standard-20261226.md)核错误归属、阶段、位置与安全预览。
4. Pyright 1.1.414 的 18 夹具、79 拒收点，`_native.pyi`、`pddt.pyi`、`pldt.pyi` 与公开 doctest。
5. cyTimes 3.1.0 冻结对照、4,588 条解析记录与 218 条 pandas 范围记录。
6. 共享 Rust crate 禁 unsafe、Expr worker 禁接触 Python、C 字符串防内嵌 NUL。
7. 固定单位、真纳秒、有效位、Arrow 跨语言、时区与 DST、复制和状态协议。

复用 [无状态原语](../tests/_support/rstimes_test_support/) 的 subproc、watchdog、packaging、pldt_fixtures 与 parser_oracle，禁止跨测试导入、万能基类和 Proxy。子进程用 `-I -B` 和超时，受监督进程须限时启动、执行和回收。按业务域组织，禁止按工单拆碎、靠墙钟猜交错、吞错、回显假 Mock 或绑定私有实现和非契约文案。

先解耦消费者，再删并。原位保留 [Delta 语料](../tests/delta/cases.py)、[解析语料](../tests/parser/cases.py) 和[行为记录](../tests/parser/data/behavior_revision_common.json)。解析基准将 cases.py 全文纳入程序指纹（N8），即使只修包名也要在新树重新冻结，旧配置绑定旧树，禁止回写旧证据或放宽比较。逐类记录旧测试承接行为或重复依据，用同一产物前后实跑。过程计划、映射与轨道 A 终审证据仅入 Orca Item，不进 Git。

卫生守卫只查当前树（含未提交文件），与历史范围门禁独立。按文件、行号、规则和修复动作定位，补违规样本与合法反例，复跑[守卫](../tests/guards/)和受影响通道。禁止放宽规则、豁免或用静态清点代替实跑。发现 `src/`、`rust/` 或 `crates/` 生产真缺陷立即停报，保留复现与实物身份，另立生产修复，禁止顺手改生产或用 skip、ignore 掩埋。
