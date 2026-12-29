# Pldt 发行基准

S0 锁定 M4 0fc7531a。性能只测 CPython 3.15.2 和 3.15.2t，
Polars 和 runtime-32 均为 2.1.0。每场景首轮后最多补测两套。
用户接受提速幅度波动例外，仅用于最终组合复验。须各轮同向且保守收益达标、
组合仍确认提速、保护全部达标，保留各轮范围与严格判定。自检不使用例外。

## 复现

依 docs/development.md 离线构建，各安装使用相同依赖视图。macOS 设置
DYLD_FRAMEWORK_PATH 指向相应 Python 框架的父目录。P 为本目录绝对路径，
OUT 是未创建的结果目录。只执行可信仓库清单。SHA 分别取 wheel 整包与
包内 native 扩展。自对照可将 B 设为与 A 相同的四项。

```bash
set -e
cd "$RUN_DIR"
A=("$BASE_PY" "$BASE_WHEEL" "$BASE_SHA" "$BASE_NATIVE_SHA")
B=("$NEW_PY" "$NEW_WHEEL" "$NEW_SHA" "$NEW_NATIVE_SHA")
"$BASE_PY" -I -B "$P/probes.py" "$BASE_WHEEL" > base-probes.json
"$NEW_PY" -I -B "$P/probes.py" "$NEW_WHEEL" > new-probes.json
"$BASE_PY" -I -B "$P/bench.py" prepare "$OUT" --abi cp315 \
  --A "${A[@]}" --B "${B[@]}" --self-check
"$BASE_PY" -I -B "$P/bench.py" run "$OUT"
(cd "$OUT" && shasum -a 256 -c raw.sha256)
```

候选对照去掉 --self-check，自由线程改用 cp315t。prepare 可重复指定
--group transform 和 --scenario _ExprNamespace.add-lazy-1024。
不筛选时执行全部场景。每次只运行一个采集任务，保留中断目录与已启动轮次。

## 清单与执行边界

surface-coverage.json 逐类对应 pldt.pyi 去重成员，direct 是直接调用，
protocol 是经构造、运算符或宿主协议触发，functional 附非计时原因。
performance-inputs.json 的 scale 在 1、16、1024、16384 行展开，其余成员
固定 16 行。extra 补充独立成本、区域、UTC、缺失、多块、有效最小整数、
等长列、回调和拒绝路径。单行无法分成多个非空块。九组可独立筛选。

| group | 内容 |
|---|---|
| construct | 构造、parse、strptime |
| factories | 数值、ISO、日历、日期与范围工厂 |
| transform | 日历移动、替换和字段列 |
| period | 周期边界、round、snap、fsp |
| query | 字段、条件、timedf、isocalendar |
| diff | 单位边界计数 |
| binary | 算术、Delta 和外部回调 |
| timezone | 时区与 as_unit |
| output | 格式化、复制、NumPy 与互操作 |

场景 ID 为类名.成员名或 extra 的 id，追加 -阶段-行数。eager 计完整调用，
create 从 pl.col 建 Expr，schema 对预建计划调用 collect_schema，
select 用已建表达式，lazy 和 streaming 分别执行预建计划的 collect。
准备输入、核值与采集通信在计时外，计时内释放结果。probes 按独立已知答案
核目标列名称、物理值、dtype 和有效位，再执行全清单核各 Expr 结果一致。
prepare 与每个新进程周期逐文件核安装、ABI、SHA、依赖、GIL，比较完整有序
值摘要和失败上下文。历史 adapter.py 与 shared_inputs.json 仍供原调用者使用。

## 配对与解释

复用 release/pddt/bench.py、release/parser/bench.py、parser_timing.py 和
parser_quality.py。pilot 连续两次核双方均至少 2 ms，按较快侧估算 96 ms 共用批长，
同量预热，验证两种顺序。正式四个新进程周期，奇偶反转启动和 AB/BA 顺序，
每周期各一组 AB 与 BA。每批至少 5 ms，边界占比至多 0.001，整组至多
500 ms。单线程离 CPU 上界 0.02。select、lazy、streaming 预先固定为
polars-parallel-end-to-end-v1，沿用 adapter.py 规则，仅把离 CPU 判据改为
诊断，保留 wall、线程 CPU、外围进程 CPU 和边界。失败整组原槽重取，
10 秒超时保留缺口。每轮 report 从原始记录复核质量、PID、顺序和配额。

A/B 大于 1 表示 B 快。每周期两个顺序倍率取几何均值，再取周期中位数。
极差比 max/min − 1 达 5% 即未决。自检中心偏离超过 2% 或任一周期偏离
达 5% 也未决，全选区中心偏离超过 2% 报错。候选范围含 1 或跨 1.05
则未决。COMPARABLE 可包含退步。仅未决行进入下一套，summary.json 保存
history 和 unresolved_last，raw.sha256 覆盖 JSON 与 JSONL。不得挑轮选值。

P1 的 plain_series 比值表示等量单次准备相对整次调用的成本尺度。
P2 的 round、as_unit 与 year、diff 分属不同内核，跨入口差值无法单独归因于
出口。只有证明无回退且安全收益明确才统一。P3 比较创建及预建后的独立阶段，
按实际 pl.lit 调用序列单独重放估计创建占比。以超过创建成本一半作为
“主热点”的操作性解释，仍须区分不同方法。独立成本比不等于可兑现提速。

v2 将共用目标批长从 12 ms 调到 96 ms。cp315 在 24、48、96 ms 下
预试 year、round、add select 和 add lazy，96 ms 的配对跨度最大约
219 ms，四项中心均在 2% 内，year 极差仍超限。预试只用于选窗。
正式轮重新估算调用数，按原门槛独立判定。旧配置与新配置的样本分开保存。
