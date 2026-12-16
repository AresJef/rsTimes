# rsTimes $version 发行记录校订

## 标签与 Pages 放行

注解标签 `$tag` 的对象为 `$tag_object`，目标产品提交为 `$source`。标签记录正式 full 运行 `$full`、分发清单 SHA-256$performance_note。[标签正文]($tag_path)

Pages 的签发前放行依据保存在发行身份索引的 `r16_pages_preview`。对应预览运行 `$preview_run`，文档提交 `$pages_source`，制品 `$artifact`。[发行身份索引]($index_path) · [预览验收回执]($preview_path)

## 安装包回归计数

| 解释器与原 XML | 普通用例通过 | 子测试通过 | 跳过 | 失败 | 错误 | 合计通过 |
|---|---:|---:|---:|---:|---:|---:|
$test_rows

## 已完成台账与有效时间

当前可执行的下一步为空。此前暂停点保存在历史记录中。原段 **$original**，续发段 **$resumed**，累计 **$total**，续发余额 **$remaining**。[发行结算]($budget_path)

| 原步骤 | 续发独占有效时间或验收依据 |
|---|---|
$time_rows
