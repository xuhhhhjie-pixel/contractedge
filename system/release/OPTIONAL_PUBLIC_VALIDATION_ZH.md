# 可选的公开依赖定位与单次自动公开验证

新维护配置保留 `public-execution-receipt-v1`，原缺省字段的反馈合同继续保留。两个新能力均默认关闭。依赖位置说明仅展示已登记的只读 `/inputs` 归档与通用读取方式，bridge 的解包路径仅在 bridge 内有效。无归档不生成提示。M2 的检索范围、挂载权限、联网限制及独立评分保持原合同。

历史复现使用当时的提交及冻结。以下片段仅用于设计新的选择文件。实际轮次仍需登记适用案例、种子与案内顺序、公开资产、评分绑定、资源与独立授权。

## 普通组对升级后完整研究组

```json
{
  "mode": "pairs",
  "research_public_dependency_locator": "public-dependency-locator-v1",
  "research_post_edit_public_validation": "post-edit-public-validation-v1"
}
```

把片段加入新 ordered-round selection 的顶层，按 release/prepare_round.py 的正式流程冻结。删除任一字段可只选另一项。普通组仍按原配置使用可用的显式公共工具。多臂均沿用每臂的模型上限。自动公共验证只对已验收的 Prometheus 17807 和 External Secrets 6933 提供准入。其他案例须先验证工具时限和资产。依赖说明适用已登记的 published bridge。两项选入后测量的是整个升级后的研究方案。登记双方显式入口可用性、自动触发、模型预算、设备预算和实际执行成本。自动验证计入既有时间和资源，预留一次性意图及原封存余量。普通组不开启该自动策略。整个计划默认保持原控制路线，研究对照不扩大正式运行授权。

## 只考察一个开关

使用 `post-edit-public-pair` 支持的已登记两案顺序。省略 `public_dependency_locator` 时，两臂都关闭位置说明，只有 TREATMENT 使用一次自动验证。加入 `"public_dependency_locator": "public-dependency-locator-v1"` 时，两臂同用一次自动验证，只有 TREATMENT 展示依赖位置。两臂保留显式 ce-public 和相同回执。控制变量、样本和资源在新结果可见之前登记。同一次验证不会替更新后的候选背书，也不产生新的重试或验证次数。

只需给普通组和研究组共同提供位置说明时，可在 `pairs` 使用 `public_dependency_locator` 字段，且双方均须适用 published bridge。这个字段与 `research_*` 选择互斥。

## PR 来源与证据

依赖定位来自 #49，单次自动公共验证来自 #48。沿用 #50 中组合比较的共同绑定与角色校验。#51 的一次性补充入口、#43 的提醒、#44 的提醒专用实验和 #45 的旧回执实现均留在各自的来源分支。回执维护以已合入的 #46 为准。

既有自动验证曾送达诊断并促成修改。依赖定位补充探索中，模型在编辑前读取了真实 SDK 声明，随后完成终版验证及独立 PASS。Prometheus 有额外模型费及不同的验证路径。External Secrets 的补充 TREATMENT 比原 CONTROL 多用 166.23 秒控制器时间，超过原 120 秒预登记门槛。原 CONTROL 的 BUILD_FAIL 与行为 UNKNOWN、原两案比较 D 及版本边界继续保留。可配置能力的发布目前不构成默认采用或稳定收益的证据。
