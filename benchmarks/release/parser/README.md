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
  --A "${A[@]}" --B "${B[@]}" --cycles 3 --ids G01,G02,S025,S039
for stage in pilot collect report; do
  "$BASE_PY" -I -B "$P/bench.py" "$stage" "$OUT" || exit 1
done
```

省略 `--ids` 覆盖全部清单。两侧使用同一安装时可加 `--self-check`，
全量 prepare 后以 `"$BASE_PY" -I -B "$P/probes.py" "$OUT"` 验证变异。
各阶段独占写入，保留失败尝试。清单只执行仓库可信表达式。sources 按
release 相对路径和原 ID 映射 79 条解析、6 条配置表达式。相同 ID 的两份
S023–S052 共用一行。旧表达式的 parse_epoch 统一调用公开 parse_to_epoch，
B02 省去无关的 Pldt 导入。U/M、I/F、K、P 依次补充毫秒、数值、配置和解析保护。

每阶段使用两个常驻独立进程。pilot 两侧探测到至少 2 ms 后按较快侧估算
12 ms 共用次数，预热同工作量，验证 AB 和 BA。collect 另起进程并重核实物、
结果与时钟。每周期按 AB、BA 紧邻串行，完整组跨度最多 500 ms。
沿用 parser_timing 和 parser_quality，计时内释放返回值，异常行捕获指定异常。
要求每批至少 5 ms、边界占比至多 0.001、离 CPU 上界至多 0.02。
无效整组在原槽补采，10 秒仍未通过则停止并保留缺口。JSONL 保留所有尝试。

report 从计数、时钟与原始配对复算 A/B，超过 1 表示 B 较快。自对照
以全表配对比率的逐行中位数再取中位数，偏离 1 超过 2% 报错。
这是系统偏置检查，单行波动仍见报告。cycles 是同一进程对的重复，
独立复验要另开目录。工具不自动判定选版。每场景首次正式测量后最多补测
两次，单独记录各轮和原严格结论。复杂快路相对同简化底座净增量低于 5%
即裁撤。仅唯一最终组合可在每轮均快、组合确认提速和全部保护达标时
接受幅度波动，须保留各轮范围。
