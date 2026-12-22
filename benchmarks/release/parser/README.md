# Parser 同库配对

从源码外用对应 ABI 的 CPython 3.15 启动。macOS 的 3.15t 需设置
`DYLD_FRAMEWORK_PATH` 指向对应的 PythonT 框架父目录。双方安装相同的
NumPy、pandas 和 python-dateutil，使用独立 release wheel 的绝对路径。
从构建回执取得 wheel 与解包后 native 的 SHA-256，禁止从待核安装反推预期值。
以下示例用 Bash，`P` 为本目录绝对路径，`OUT` 为新证据目录。

```bash
cd /tmp
A=("$BASE_PY" "$BASE_WHEEL" "$BASE_SHA" "$BASE_NATIVE_SHA")
B=("$NEW_PY" "$NEW_WHEEL" "$NEW_SHA" "$NEW_NATIVE_SHA")
"$BASE_PY" -I -B "$P/bench.py" prepare "$OUT" --abi cp315 \
  --A "${A[@]}" --B "${B[@]}" --cycles 4 --ids G01,G02,S025,S039
for stage in pilot collect report; do
  "$BASE_PY" -I -B "$P/bench.py" "$stage" "$OUT" || exit 1
done
```

省略 `--ids` 覆盖全部清单。两侧使用同一安装时可加 `--self-check`，
全量 prepare 后以 `"$BASE_PY" -I -B "$P/probes.py" "$OUT"` 验证变异。
各阶段独占写入，保留失败尝试。清单只执行仓库可信表达式。sources 按
release 相对路径和原 ID 映射 79 条解析、6 条配置表达式。相同 ID 的两份
S023–S052 共用一行。旧表达式的 parse_epoch 统一调用公开 parse_to_epoch，
B02 省去无关的 Pldt 导入。122 行按 setup 和 expression 去重后为 119 种组合，
G01/G04/B02/O101 保留各自历史 ID，不形成额外进程重复。U/M、I/F、K、P 依次补充毫秒、数值、配置和解析保护。

prepare 冻结实物、输出、脚本指纹、清单与正式进程周期数（默认 4，须为至少 4 的
偶数）。pilot 两侧探测到至少 2 ms 后按较快侧估算 12 ms 共用次数，预热同工作量，
验证 AB 和 BA。校准不计入正式周期。

collect 每周期新建两个常驻进程，重核两侧实物与等价结果，重新校准时钟。
周期从 0 开始，偶数周期依次启动、预热 A 和 B，每行先 AB 后 BA，奇数周期
反向。每周期每行均使用冻结的 n，保留两组完整配对。周期目录保存 PID、实物、
时钟与所有尝试。沿用 parser_timing 和 parser_quality，计时内释放返回值，
异常行捕获指定异常。每批至少 5 ms、边界占比至多 0.001、离 CPU 上界至多
0.02，整组跨度至多 500 ms。无效整组在原槽补采，10 秒仍未通过则停止并保留缺口。

report 重核实物记录、PID 不重复、顺序、配额与质量。证据缺失或错配则报错。
每组按 A/B 计倍率，大于 1 表示 B 较快。每行以完整周期内 AB 和 BA 的几何均值
作为一次观察，按周期序号输出 cycle_ratios，以周期中位数为中心。两方向原始倍率
及每侧所有合格批次的单次耗时统计另列。每行的判据如下。

- 周期最大倍率除以最小倍率再减 1 达到 5%，标记 INCONCLUSIVE。
- 自对照任一周期偏离 1 达到 5%，或该行中心偏离 1 超过 2%，也标记 INCONCLUSIVE。
  整表行中心的中位数偏离 1 超过 2% 时另行报错，整表通过不会覆盖单行未决。
- 候选对照周期范围包含 1，或最小值低于 1.05 且最大值达到 1.05 时，
  方向或 5% 增量未决。其余通过上述检查的行为 COMPARABLE。该状态仅表示
  可比较，包括一致变慢或增量不足的情形。小样本范围不代表置信区间。

每场景首次正式测量后最多补测两套。另开目录保留原判与每轮范围，禁止择优。
复杂快路相对同简化底座净增量低于 5% 即裁撤。工具不自动选版。仅唯一最终组合
可在每轮均快、组合确认提速和全部保护达标时另记幅度例外，不能消除未决。
