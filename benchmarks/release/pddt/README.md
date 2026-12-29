# Pddt 发布配对与协议检查

使用 CPython 3.15.2 / 3.15.2t、pandas 3.0.6 和同版 NumPy、Polars、
python-dateutil、packaging、Babel。构建和隔离安装见仓库 docs/development.md。
macOS 的 DYLD_FRAMEWORK_PATH 指向相应框架的父目录。仅使用可信清单，
从源码外以绝对路径调用。P 是本目录，OUT 是尚未创建的结果目录。两组
SHA-256 分别从构建 wheel 整包和包内原生扩展取得。

```bash
set -e
cd "$RUN_DIR"
A=("$BASE_PY" "$BASE_WHEEL" "$BASE_SHA" "$BASE_NATIVE_SHA")
B=("$NEW_PY" "$NEW_WHEEL" "$NEW_SHA" "$NEW_NATIVE_SHA")
"$BASE_PY" -I -B "$P/bench.py" prepare "$OUT" --abi cp315 \
  --A "${A[@]}" --B "${B[@]}"
"$BASE_PY" -I -B "$P/probes.py" "$OUT" > "$OUT-probes.json"
"$BASE_PY" -I -B "$P/bench.py" run "$OUT"
(cd "$OUT" && shasum -a 256 -c raw.sha256)
```

自由线程选 cp315t。自对照在 prepare 加 --self-check，B 可复用 A 的四项，
两个独立常驻进程交替调用。定向 prepare 可重复指定 --group binary 或
--scenario clockplus-16，组合时每个场景都须在选定组内。每次只启动一个
run，目录独占写入。中断保留原目录和已启动轮次，禁止换目录刷新额度。

## 清单与核验

performance-inputs.json 的 role 区分 core 与 guard。size 是一次完整公开调用的
输入行数。transform 中 adjust 走 to_date 的月底调整，replace 走 pddt 命名空间。
query、export、boundary、diff、format、binary、timezone、factory 依次覆盖
日历查询、导出、周期、差值、格式、算术、时区与构造。guard 单列元数据、
跨容器、Series 分派和失败路径。setup 仅准备输入。计时内执行 expression
并释放结果，失败行捕获指定类型。历史 adapter 和 shared_inputs 不参与。

prepare 在两个进程中逐文件比对安装和 wheel，核验版本、路径、ABI、GIL、
依赖及哈希。对照所有选中行的类型、名称、dtype、时区、单位、完整有序值、
缺失位、行列索引和异常上下文，不设等价例外。每个周期重核实物和输出。
probes 对照 A 的安装检查 M3 成员签名、宿主分派、输出所有权、回调顺序、
中间单位容量和格式推断，逐字段变异验证检出力。

候选也应运行 `"$NEW_PY" -I -B "$P/probes.py" "$OUT" --side B`。
成员按类体方法、类方法、静态方法和属性统计，基类重名由 MRO 上实际声明
反查。去 object 时保留 pandas 自己覆盖的 __new__ 和 __reduce__。
签名摘要仅把 replace 的 tzinfo 缺省对象地址换成已核身份的 _UNSET。
timedf 的 tm_isdst 区分 timezone.utc 的 -1 与 ZoneInfo("UTC") 的 0，
utctimedf 按 UTC 契约两者都为 0。

## 采集和解释

复用 release/parser/bench.py、parser_timing.py 与 parser_quality.py。
每套 pilot 探至双方至少 2 ms，以较快侧估算 12 ms 共用批次调用数，
同量预热并验证 AB 和 BA。正式四个新进程周期，每周期各一组 AB 和 BA，
奇数周期反转启动和采集顺序。每批至少 5 ms，边界占比至多 0.001，
离 CPU 上界至多 0.02，整组至多 500 ms。失败整组原槽补采，10 秒超时
停止并保留缺口。每套 report.json 从原始记录复核质量、PID、配额和顺序。

A/B 大于 1 表示 B 快。每周期取两个顺序倍率的几何均值，再取周期中位数。
极差比达到 5% 即未决。自对照任一周期偏离 1 达 5% 或中心偏离超过 2%
也未决，全选区行中心的中位数偏离超过 2% 则报错。补测子集若触发同一偏差
检查，单列 subset-bias.json 并保留原判。候选对照范围包含 1 或跨越
1.05 也未决。COMPARABLE 只表示可比较，可能包含退步。

每行首次之后仅对本轮 INCONCLUSIVE 另开完整测量，最多两次。
round-0 至 round-2 保存每轮 plan、等价证据、校准、逐周期 JSON 与 pairs.jsonl。
summary.json 的 history 保留各轮原判和范围，retests 按场景统计补测次数，
unresolved_last 只列用满仍未决的行。raw.sha256 覆盖 JSON 和 JSONL。
不得择优选轮或放宽保护项。只允许在各轮同向且保守收益达标、最终组合确认
提速、保护全部达标时另记幅度波动例外，原始严格判定不变。
