# ProductReady 审计残余修复与验收

交付日期：2026-11-15，Asia/Shanghai。**本地采用ProductReady-ICR/final01，ICR-001、ICR-002、ICR-T01关闭；本轮76必要比较全部严格通过，无采用例外。**物理目录保留candidate01，包元数据仍0.2.0b3；公开b3保持原对象身份。

## 1. 依据、对象与范围

按[480分钟执行计划](../tasks/ProductReady审计残余修复与验收执行计划-20261115.md)、[启动授权](../tasks/evidence/product-ready-icr-fix-20261115/P00/start-authorization.json)、现行[AGENTS](../AGENTS.md)、[独立审计](ProductReady实施独立CodeReview与优化复核-20261115.md)、[开发复判](ProductReady实施独立审计开发复判-20261115.md)及[最终讨论决定](rsTimes-ProductReady最终讨论决定-20261113.md)实施。

本轮只闭合三项审计发现及PR-008.02/.04/.05/.06、PR-016.02五条残余，不重启50项/304条全库修复。[条款对应](../tasks/evidence/product-ready-icr-fix-20261115/P07/residual-clause-closure.json)保留批准原文、实现与测试。

B0为ProductReady/costfinal02，137生产输入，隔离验收提交f40257d859fc34638a1b478a8a76db67a673aad0；CP313 native为ff39f0688e6e982a7029606f2cb7089f2334a265a0fff275116fb9aeff7b2b1e。当前根HEAD仍985f836219203bfc10010b93c11076a04d7a9d0c，未提交或切分支。

[冻结137输入](../tasks/evidence/product-ready-icr-fix-20261115/candidate01-source.json)中只有[rust/state.rs](../rust/state.rs)及[src/rstimes/pddt.py](../src/rstimes/pddt.py)改变；另补两个现有测试模块。没有新增unsafe、依赖、公共接口、全调用锁、永久资格缓存或兼容框架。

## 2. 修复结果与保护边界

### ICR-001：不提前绑定来源setter

```python
import copy
from rstimes import Delta

class Business(Delta):
    def __getstate__(self):
        return None

    @property
    def __setstate__(self):
        raise LookupError("this setter is not needed for None state")

source = Business(nanoseconds=17)
result = copy.copy(source)
```

旧包会在消费状态前绑定来源setter并抛LookupError。新包输出同真实类型的新对象，17字段保持，None状态不读setter。非None状态由恢复结果的真实setter处理。

实现保留live copyreg、真实reducer选择与普通原生快路；协议慢路只绑定一次实际getter。真实PyO3默认getter走capture_metadata，业务getter调用保留的同一值，经既有reduce_with/reconstruct_copy恢复。删除来源setter资格分流与无用DELTA_SETSTATE，_class_protocol.py未改。

getter原异常对象、metadata形状、选中字段与排除字段、外部真实返回、回调后构造、同一deep memo、别名/自环及完整17字段均有对应回归。额外8组普通__getattribute__委托/__getattr__回退、dict/slots、浅/深复制控制在B0及候选都正确；现有restore已支持默认metadata，无需另加来源setter判断。

### ICR-002：真实字符串门禁

```python
from rstimes import Pddt

class NotAFormat:
    @property
    def __class__(self):
        raise LookupError("display identity")

Pddt([], unit="ns").strftime(NotAFormat())
```

旧isinstance门禁暴露展示LookupError；新包按真实类型拒绝，报带format上下文的TypeError，展示hook零读取，普通/空/全NaT一致。

入口一次type(format)，exact str复用，真实str子类/np.str_以str.__str__读取存储。两个既有格式出口消费同一准备值，空输入仍验证非法格式。保留系统格式、Unicode既定域、%f/%.0f—%.9f、ns、name、缺失位及原异常；没有新增fallback或改写Pydt/Pldt路径。

### ICR-T01：历史勘误和两个真实出口

旧两模型总precision及判定正确，ratio_precision和角色子字段遗留旧值。[历史勘误](../tasks/evidence/product-ready-icr-fix-20261115/P04/历史模型精度字段勘误.md)与两个可执行新薄出口同步全部字段。原赋值负控制，以及ratio主导、role主导、不完整控制均验证；旧N009 FAIL与312/M006 PASS、历史raw及十四项旧例外不改。

此处是保存raw重放，不是新采样。原测试scope曾过宽地称普通采集也调用新helper，已[保留原结果并勘误](../tasks/evidence/product-ready-icr-fix-20261115/P04/control-field-validation-scope-corrected.json)：两个metadata出口使用refreshed_row，普通配对沿用原已正确的length_control。测试断言AST不变，采样/冻结程序/门槛不变，当前76项的所有精度字段另从raw核对。

## 3. 回归及完整功能

最终156定向案例在B0的313/314t均142PASS、14预期缺陷FAIL；候选六ABI均156PASS。新增27项中14项能发现原缺陷、13项是正常控制；原129邻接案例保持。预期检查真实字段、事件顺序、异常身份、实际协议与memo，不仅比较Delta数值。

|lane|PASS|SKIP|FAIL/ERROR|
|---|---:|---:|---:|
|313|28235|5|0|
|312|28404|3|0|
|314|28235|5|0|
|315|28235|5|0|
|314t|28238|2|0|
|315t|28238|2|0|
|core|6186|15|0|
|oracle-demo|34339|18|0|
|pandas31|28404|3|0|
|polars-only|9688|173|0|

[旧case保护](../tasks/evidence/product-ready-icr-fix-20261115/P05/case-preservation.json)逐一比较ID、重复、结果及完整skip，未解释变化0；只规范化绝对checkout根路径，原skip全文保留。core/Polars-only遵守真实依赖域，不把条件skip写成已执行。

## 4. 构建、安装、安全及说明

- 六个macOS ARM64 ABI：312/313/314/315/314t/315t；四依赖视图沿用既有版本，实际核对存在/缺席。
- 六release wheel、完整137输入sdist、代表独立提取重建安装、156定向与公开smoke通过；复用Cargo缓存，不称空target。
- [12实际安装](../tasks/evidence/product-ready-icr-fix-20261115/P05/installed-views/runtimes.json)各29载荷/native与真实wheel一致。两个t的实际导入及新复制/Parser/格式/真实LazyFrame collect工作前后GIL关闭，没有强制关闭参数。
- Rust109debug/109release、fmt/locked严格Clippy本轮新运行；三套Pyright1.1.414/Node26.7.0、997声明/179可执行例、复制runtime说明及4页Delta指南通过。
- 老全私有Rust文档检查器在未改batch_shape.rs上失败，B0同样复现。[适用边界](../tasks/evidence/product-ready-icr-fix-20261115/P05/types-docs/legacy-checker-boundary.json)明确记录，没有标它全过。全部公开声明/示例、本轮state.rs 27生产函数说明与Pddt方法说明单独验明，未扩修全库私有文档。
- [源码复核](../tasks/evidence/product-ready-icr-fix-20261115/P07/code-review-before-adoption.md)保留独立核心codec、真实协议/回调后复核、owner/memo、首错和原异常职责。

## 5. 必要性能：76严格通过

**76严格PASS，0FAIL、0INC、0采用例外。**每项主轮/独立轮各9周期，每周期12对、AB/BA各6；每项216完整配对/36真实新worker。6cohort共216新worker启动、216不同PID；不是76×36个全局不同进程。选定16416对、1368选定控制对。

共16446原始正式尝试/32892成员，30对按冻结质量规则未选且保留。校准/预试不计正式样本。全部快慢项见[76项CSV](../tasks/evidence/product-ready-icr-fix-20261115/P06/all76-comparisons.csv)及[逐项来源/统计](../tasks/evidence/product-ready-icr-fix-20261115/P06/necessary-summary.json)。

|ABI|比较数|严格PASS|FAIL / INC|最大精度|最大稳定性|最差保守耗时增加|
|---|---:|---:|---:|---:|---:|---:|
|313|26|26|0 / 0|2.8163%|4.9060%|+4.0490%|
|312|10|10|0 / 0|2.2104%|3.2898%|+4.0199%|
|314|10|10|0 / 0|2.8139%|4.1915%|+2.3337%|
|315|10|10|0 / 0|1.7467%|3.3194%|+1.9672%|
|314t|10|10|0 / 0|2.2275%|3.0919%|+2.4073%|
|315t|10|10|0 / 0|2.0984%|4.0861%|+3.2281%|

最大精度2.816267%、稳定性4.906011%、最差保守耗时增加4.048972%（313/F02），原3%/5%/5%保持。功能修正/直接简化可持平采用，没有硬提速目标或以平均收益抵消慢项。

313/C11初始控制3.1126%未合格，按计划一次40ms后通过；315t/G08的20ms=12.5276%、40ms=7.5617%均保留，80ms=0.5119%后冻结。无正式整项重采，也未使用C01两native备用模型。G08完整原始墙钟计时，CPU仅诊断；其他用有符号q±e和原边界规则。

[冻结协议](../tasks/evidence/product-ready-icr-fix-20261115/P06/frozen-protocol.json)、每ABI独立audit及[性能证据指纹](../tasks/evidence/product-ready-icr-fix-20261115/P07/performance-evidence-manifest.json)绑定当前来源。时钟、全部成员质量、首个合格槽、三类精度字段、各组/顺序/跨轮统计均独立复算，没有转记旧包时间。

## 6. 实际采用和指纹

[采用前守卫](../tasks/evidence/product-ready-icr-fix-20261115/P07/adoption-ready.json)通过后，[同步journal](../tasks/evidence/product-ready-icr-fix-20261115/P07/adoption-journal.json)仅同步两源码、两测试、AGENTS采用记录和demo/runtime六文件。137根生产输入与冻结一致，原断言未改；旧costfinal02块只改历史标题，原内容保留。

主环境为`.local/product-ready-icr-fix-20261115/candidate01/env-313`，前三官方对照demo使用同目录env-oracle-demo，CyTimes/Babel仅对照。采用前显式8次、同步后根默认8次demo实际通过；Delta各150场景、未知差异0。B0主/对照环境新进程健康复验通过。

|ABI|native SHA256|
|---|---|
|313|`0898e59dacb413c0cc3bc5a7be51cc5fb833ea475b8f8cd00d194afe8b4e75c5`|
|312|`e31da2424980a999c62df02ef0d157e0a3130421ffbfb17fa59e15ed7c0e139b`|
|314|`47aa0612c7c6f72c7a05697d492f415ef3d4f9b29903f9305b75a2091a021f96`|
|315|`54a0cb655dff34f6cddc9994f04b3494ae147584f4436a1cb552d3f1be004029`|
|314t|`9786a26882146bd319c6ff28333ab915547ce7c1121408c6d8dbfd78557373d3`|
|315t|`61566caf06914e184b47086f1bbf6e0013aae0640611627e3c25746399fe629a`|

wheel/sdist/rebuild完整哈希和路径见[分发清单](../tasks/evidence/product-ready-icr-fix-20261115/P07/distributions.json)。逻辑采用名称final01，物理candidate01路径保持，元数据相同不能替代文件身份。

## 7. 预算和过程

480有效分钟包括规划17.2086分钟和确认前10分钟保守估算；T0为2026-11-15 07:07:42 UTC。07:24:54.515918—07:27:35无工作的启动等待排除，构建/工具/校准/采集/纠偏/交付均计时；最终精确结算见[budget-final](../tasks/evidence/product-ready-icr-fix-20261115/budget-final.json)与[唯一ledger](../tasks/evidence/product-ready-icr-fix-20261115/ledger.json)。

|自查点|实际有效分钟|真实迟延分钟|
|---|---:|---:|
|T030|34.863|4.863|
|T060|64.301|4.301|
|T090|90.716|0.716|
|T120|120.603|0.603|

七个自问和纠偏动作保留原记录。阶段工具起止从receipt恢复；阅读/编辑未完整单独分摊，不把并行阶段时间相加。未宣称每次准时。

主要工具纠偏：夹具补真实dict槽；错误上下文按现行message而非臆造notes；准备属性避开只读second；固定预试扩展补齐原runner的Pool/matrix接线；私有doc检查器适用性收窄；P04接线说明更正；报告模板兼容原自查记录字段名。原失败/原说明留存，未降低产品预期或测量标准。

## 8. 回退、限制和结论

旧costfinal02六实际安装及[六份根前像](../tasks/evidence/product-ready-icr-fix-20261115/P07/pre-adoption-protection.json)保留。回退前核对当前文件仍匹配journal并保存后续用户修改，再按前像恢复源码/测试/runtime、写准确回退采用记录；不reset/clean、目录覆盖或删除证据。

本轮为六ABI本机差分，没有新48位置CI、提交、推送、tag、Release、PyPI或Pages。旧256项时间及十四项例外不转入新包，不声称原全矩阵在新包严格重跑、全库统一提速或证明无bug。

**本轮三项修复与约定的功能、安全、分发、差分性能和本地采用目标已完成。**[最终核查](../tasks/evidence/product-ready-icr-fix-20261115/adoption-completion-audit.json)绑定报告、源码、实际运行包、原始证据和预算。完成即收尾，不为余额扩项。
