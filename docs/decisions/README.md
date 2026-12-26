# 产品决定与索引

日常开发先读 [开发指引](../../AGENTS.md)、[产品要求](requirements.md) 和 [核心断言](core-assertions.md)。原始决定按批准时的编号引用。

## 现行契约（SSOT）

| 主题 | 文件 |
| --- | --- |
| 产品要求与验收标准（R01–R18） | [requirements.md](requirements.md) |
| 逐条核心断言与实现底线（C01–C26） | [core-assertions.md](core-assertions.md) |
| 补充决定：`isocalendar()` 年份使用 `Int64` | [isocalendar-year-int64-20261123.md](isocalendar-year-int64-20261123.md) |
| 补充决定：1.2.0 Wave A 跨端共享收口与原生直出 | [shared-native-wave-a-20261217.md](shared-native-wave-a-20261217.md) |
| 公开参数类型、校验顺序与存根（覆盖 C09.4 整值浮点裸刻度例外） | [param-type-standard-20261226.md](param-type-standard-20261226.md) |
| 异常分类、归属与分阶段诊断 | [exception-standard-20261226.md](exception-standard-20261226.md) |
| 数值文本解析规范 | [NumericParsing.md](../NumericParsing.md) |

## 冻结基石决定档案（2026-10/11）

以下原件按批准时的编号追溯行为，未被覆盖的条款继续适用。后续决定仅覆盖明示范围，例如 ISO 年份决定仅替代 P14.2、J04 和 PR-040 中相关容量与类型限制；[1.2.0 Wave A 决定](shared-native-wave-a-20261217.md) 仅替代所列 K03.1、ICR-002、E05 与 C18.2 对应子范围。
历史版本、施工安排和代码布局限于当时项目。现行模块查[架构](../architecture.md)，依赖与发行范围核对[构建声明](../../pyproject.toml)、[矩阵](../../.github/native-matrix.json)和[发行程序](../RELEASING.md)。

| 主题 | 原件 |
| --- | --- |
| Pddt 最终决定与入口附录（P01–P18） | [Pddt重写最终讨论决定-20261026.md](../Pddt重写最终讨论决定-20261026.md) |
| PLDT / Delta 纳秒升级最终决定（PL01–PL02、A–N、GN01–GN13） | [PLDT与Delta纳秒升级最终讨论决定-20261030.md](../PLDT与Delta纳秒升级最终讨论决定-20261030.md) |
| 依赖与跨平台发行最终决定 | [依赖与跨平台发行最终讨论决定-20261028.md](../依赖与跨平台发行最终讨论决定-20261028.md) |
| 原生内核、Pyright 与自由线程统一最终决定 | [rsTimes原生内核-Pyright-NoGIL统一项目最终讨论决定-20261102.md](../rsTimes原生内核-Pyright-NoGIL统一项目最终讨论决定-20261102.md) |
