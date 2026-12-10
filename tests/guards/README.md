# Wave 1 和 Wave 2 验收护栏

使用对应波次的已安装 wheel 从源码目录外运行。两份文件由命令显式收集，主回归仍按 pytest 默认文件名发现测试。

```sh
"$RSTIMES_TEST_PYTHON" -I -B -m pytest -v -o addopts= "$RSTIMES_ROOT/tests/guards/wave1_rust_guards.py"
"$RSTIMES_TEST_PYTHON" -I -B -m pytest -v -o addopts= "$RSTIMES_ROOT/tests/guards/wave2_python_guards.py"
```

`RSTIMES_TEST_PYTHON` 指向隔离环境的解释器，`RSTIMES_ROOT` 指向当前 checkout。使用本机 CPython 框架时，为所选 ABI 设置对应的 `DYLD_FRAMEWORK_PATH`。

| 缺陷或保护项 | 用例 | `693d5a66` 预期（3.15 和 3.15t） |
| --- | --- | --- |
| W1-01 · Rust 工作区隔离 | `test_w1_01_workspace_zero_pyo3_isolation` | 红。基线缺独立 crate，且整个 `mod pldt` 放行 unsafe lint。 |
| W1-01 · 超宽 NumPy 日期 | `test_w1_01_expr_diff_wide_numpy_overflow_no_python_attach` | 绿。NumPy 校验、eager diff 与 lazy Expr diff 均报告溢出。Python 隔离由同 ID 的静态测试覆盖。 |
| W1-02 · Configs 读取冲突 | `test_w1_02_nogil_configs_concurrent_edit_strptime` | 红。eager String 与 Expr 在活跃编辑时均绕过冲突检查。绿。三线程只读共享同一配置可正常解析。 |
| W1-03 · 预编译格式验证 | `test_w1_03_standalone_expr_format_payload_validation` | 红。空 String 列和非空匹配列均接受未知 `Field` 指令。 |
| W1-04 · DST 一致性 | `test_w1_04_three_way_dst_consistency` | 绿。按纽约 gap、fold、等距舍入和日历移动的固定 UTC 预期核对三个容器与 lazy Expr。 |
| Wave 1 · Unicode 表生成 | `test_handrolled_build_rs_no_python_subprocess` | 红。`build.rs` 启动目标 Python 解释器生成位表。 |
| W2-01 · Pddt 自有错误 | `test_w2_01_pddt_outer_preserves_own_error_origin` | 红。二维数组、Time、Struct 和表输入的错误缺少 `data` 上下文，并附有泛化外部错误 note。 |
| W2-02 · Pldt 自有错误 | `test_w2_02_pldt_construct_preserves_own_error_origin` | 红。二维、布尔和复数数组、Time、Struct、dict 和 set 出现同类错误。 |
| W2-03 · 字符串真实类型 | `test_w2_03_spoofed_str_class_rejected_without_side_effects` | 红。伪装对象进入 `str.__str__` 描述符并触发外部错误分类。 |
| W2-04 · Scheme A 按需导入 | `test_w2_04_scheme_a_core_import_no_optional_backends` | 红。核心导入和单独访问两个容器都加载了两个可选后端。 |

对应波次落地后，在两种目标 ABI 的新 wheel 上重跑该波护栏。全部转绿且主回归通过后，将该波文件晋升为主测试套的自动发现项。
