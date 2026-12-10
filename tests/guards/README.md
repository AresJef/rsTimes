# Wave 1 和 Wave 2 验收护栏

使用对应波次的已安装 wheel 从源码目录外运行。主回归自动发现 `tests/test_wave1_rust_guards.py`。Wave 2 护栏由命令显式收集，留待 S2a 验收后晋升。

```sh
"$RSTIMES_TEST_PYTHON" -I -B -m pytest -v -o addopts= -p no:cacheprovider "$RSTIMES_ROOT/tests/test_wave1_rust_guards.py"
"$RSTIMES_TEST_PYTHON" -I -B -m pytest -v -o addopts= -p no:cacheprovider "$RSTIMES_ROOT/tests/guards/wave2_python_guards.py"
```

`RSTIMES_TEST_PYTHON` 指向隔离环境的解释器，`RSTIMES_ROOT` 指向当前 checkout。使用本机 CPython 框架时，为所选 ABI 设置对应的 `DYLD_FRAMEWORK_PATH`。Wave 1 用 Cargo 离线读取 workspace 元数据，优先使用 worktree 的锁版 Cargo。

| 缺陷或保护项 | 用例 | `693d5a66` 预期（3.15 和 3.15t） |
| --- | --- | --- |
| W1-01 · Rust 工作区隔离 | `test_w1_01_workspace_zero_pyo3_isolation` | 双 ABI 红。基线缺独立 workspace 成员与根扩展依赖，存在整模块 unsafe lint 放行及 Python 路径。 |
| W1-01 · 超宽 NumPy 日期 | `test_w1_01_expr_diff_wide_numpy_overflow_no_python_attach` | 双 ABI 的 NumPy 校验和 eager diff 均绿。lazy diff 双 ABI 红，收集报告溢出的同时进入 Python `_own_error`。 |
| W1-02 · Configs 读取冲突 | `test_w1_02_nogil_configs_concurrent_edit_strptime` | 共享只读在双 ABI 均绿。活跃编辑用例在 3.15 绿，读取编辑前的配置，释放后读取已提交的新配置。在 3.15t 红，eager String 与 Expr 创建均绕过冲突检查。 |
| W1-03 · 预编译格式验证 | `test_w1_03_standalone_expr_format_payload_validation` | 双 ABI 红。空 String 列和非空匹配列独立调用 `collect()` 时均接受未知 `Field` 指令。 |
| W1-04 · DST 一致性 | `test_w1_04_three_way_dst_consistency` | 绿。按纽约 gap、fold、等距舍入和日历移动的固定 UTC 预期核对三个容器与 lazy Expr。 |
| Wave 1 · Unicode 表生成 | `test_handrolled_build_rs_no_python_subprocess` | 红。`build.rs` 启动目标 Python 解释器生成位表。 |
| W2-01 · Pddt 自有错误 | `test_w2_01_pddt_outer_preserves_own_error_origin` | 红。二维数组、Time、Struct 和表输入的错误缺少 `data` 上下文，并附有泛化外部错误 note。 |
| W2-02 · Pldt 自有错误 | `test_w2_02_pldt_construct_preserves_own_error_origin` | 红。二维、布尔和复数数组、Time、Struct、dict 和 set 出现同类错误。 |
| W2-03 · 字符串真实类型 | `test_w2_03_spoofed_str_class_rejected_without_side_effects` | 红。伪装对象进入 `str.__str__` 描述符并触发外部错误分类。 |
| W2-04 · Scheme A 按需导入 | `test_w2_04_scheme_a_core_import_no_optional_backends` | 红。核心导入和单独访问两个容器都加载了两个可选后端。 |

W1-01 扫描两个纯 Rust crate 的全部源文件。在根扩展中，按 `#[polars_expr]` 入口追踪 schema 回调及同模块辅助函数，eager PyO3 边界可以继续通过 `error_context` 标记自有异常。

晋升后的 W1-03 用 typed dict 和 legacy JSON bytes 分别传入 `%K` 与 NUL 指令。在空 String 列与匹配列上，`collect_schema()` 和 `collect()` 均须报告预编译格式错误。

基线 Wave 1 在 3.15 为 13 绿、5 红，在 3.15t 为 11 绿、7 红。Wave 2 双 ABI 均为 21 红。

Wave 2 落地后，在两种目标 ABI 的新 wheel 上重跑 Wave 2 护栏，全部转绿且主回归通过后再晋升。
