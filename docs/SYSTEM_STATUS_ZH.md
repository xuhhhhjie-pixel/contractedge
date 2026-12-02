# ContractEdge 系统进度

当前普通组使用原生 Bash、统一预算、按案例登记的公开构建或 bridge，以及共同的封存重放。完整研究组在同一底座增加真实 B′、有界源码取材、严格 literal-C、注册公开行为检查选择和独立 reducer。两组共用案例、模型、计量边界和终版独立评分。研究方法有额外输入和阶段，整体对照保留这些成本。

采用提交、发布实现摘要及数据集提交见 [VERSION.json](../system/release/VERSION.json)。本次可执行代码锁定于 `ebf2588d2aa658a51d74694317f23b45882ddea9`，其父提交为 `1f6de8ada36ef96801cdd090ae77e6165ca848bf`。文档提交沿用相同可执行源码。
此前修复了正式提交说明和 M1 机械定位坐标交接。本版在融合 workflow 重写后保留完整 M2 调用说明，加入控制器进程收据。已采用研究组合、检索动作、预算和评分判据保持原合同。

源码位置以 [harness](../system/src/contractedge/graph_repair/harness) 和 [发布案例登记](../system/release/cases.json) 为入口。

| 模块 | 输入、触发与输出 | 当前采用代码和证据边界 |
| --- | --- | --- |
| M0 | 读取版本化公开任务、Broken、允许路径、运行环境、预算和授权。每次准备请求后校验正文、上下文、次数、时间和预约，按可信 usage 结算。未知用量保留预约并停止。 | [common_entry.py](../system/src/contractedge/graph_repair/harness/common_entry.py)、[common_paid.py](../system/src/contractedge/graph_repair/harness/common_paid.py)、[common_model.py](../system/src/contractedge/graph_repair/harness/common_model.py)。已有真实串行运行和无传输拒绝证据。 |
| M1 | 研究组先消费公开资料包，真实生成 B′。机械核验要求来源，保留 clear、pending、未决问题和原始回复；唯一定位恢复后向 Live 投影核验坐标。M1 纳入同一个期限、账本和请求上限。 | [m1.py](../system/src/contractedge/experiments/m1.py)、[research_fusion.py](../system/src/contractedge/graph_repair/harness/research_fusion.py)。采用 `verified-coordinates-v1`；离线和正式模板回归覆盖修正坐标送达，语义完整性和收益仍待评测。 |
| M2 | 初始阶段至多四轮且计入同一 Live 预算；后续继续可调用 `ce-m2`。有界扫描支持声明、Go 字段、词法 uses 和原文读；候选身份随片段和重复标志输出。 | [live_source.py](../system/src/contractedge/retrieval/live_source.py)、[Go AST 源码](../system/src/contractedge/retrieval/live_go_parser.go)、[模型说明](../system/src/contractedge/graph_repair/m2.py)。完整融合采用 `preserved-v1`。本机固定响应可验收实际请求语法、检索和返回投递。词法 uses 用于定位线索；历史独立工具的真实采用证据与融合组分开统计。 |
| M3 | 普通组 Bash 操作按公开策略封存。研究 Shell 源码只读，`ce-edit` 接收独立 JSON 事务，逐项绑定当前候选并验证路径和唯一 literal 锚点；拒绝保持源码身份，成功产生新候选。 | [research_fusion.py](../system/src/contractedge/graph_repair/harness/research_fusion.py)、[literal.py](../system/src/contractedge/execution/literal.py)、[m3_literal_protocol.py](../system/src/contractedge/experiments/m3_literal_protocol.py)。资格和真实研究组已验证编辑应用。 |
| M4 | 依据已核验 B′、登记的公开来源和适用条件选择行为检查；缺少适用检查时输出弃权及覆盖未知。人工预注册的 5940 C2 含触发条件和公开夹具。 | [登记检查](../system/configs/live-research-5940/trigger.json)、[research_fusion.py](../system/src/contractedge/graph_repair/harness/research_fusion.py)。5940 有适用运行；另外四个随发行交付的案例为弃权配置。此机制是注册选查。 |
| M5 | 公共构建或 bridge 对当前候选的隔离副本执行；研究行为检查按注册项执行，保存原始输出、退出状态、候选身份和逐断言观察。 | [common_checks.py](../system/src/contractedge/graph_repair/harness/common_checks.py)、[public.py](../system/src/contractedge/execution/public.py)、[krusty_runtime.py](../system/src/contractedge/experiments/krusty_runtime.py)。候选检查通过只证明该检查范围，`PUBLISHED_BUILD_ONLY` 只证明生产包编译。 |
| M6 | 把当前候选、义务版本、校准值和真实断言送入 reducer，保留差异、过期证据、覆盖和下一步信息，再投递到后续模型请求。构建结果与行为覆盖分别登记。 | [behavior_feedback.py](../system/src/contractedge/graph_repair/behavior_feedback.py)、[research_fusion.py](../system/src/contractedge/graph_repair/harness/research_fusion.py)。5940 有真实检查投递记录。弃权不屏蔽共同公开检查。 |
| M7 | 接受字面独立提交命令或触限停止，关闭写入者，按公开路径策略导出终版，独立复制 Broken 后重放校验，生成评分交接。评分只能针对一次性登记的实际封存补丁。 | [common_entry.py](../system/src/contractedge/graph_repair/harness/common_entry.py)、[一次性评分包装](../system/scripts/supplemental_score_launch.py)、[评分交接](../system/release/score_admin.py)。控制器采用 `process-receipts-v1`。新冻结先核对外层观察到的正常退出，计量、停写、封存、重放、权限和资源门槛均需通过。 |

模型使用单个 Bash fence 执行 `echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT` 后停止。冻结达到请求、资源或截止时间也停写；候选身份无法确认时拒绝交付。后续串行组需前组完成计量、封存、重放和独立评分。正常 `SEMANTIC_FAIL` 或空补丁保留记录；技术异常暂停后续派发。评分结果留在管理员侧。

当前默认关闭 literal-T、T2、C1、DSML 恢复、门控、强制早交、异议裁决、候选选优、上下文摘要和输出裁剪。历史脚本及配置只作档案；新配对由 [release/live.py](../system/release/live.py) 生成，旧运行 ID、资金授权、历史模型记录、私有判据和参考修复均不随版移交。

## 已有实验

| 开发案例 | 普通组 | 研究组 | 研究组 M2 调用 | 研究 M4 |
| --- | --- | --- | ---: | --- |
| R3-KUSTOMIZE-5940 | SEMANTIC_FAIL，空补丁 | PASS，有实现补丁 | 0 | 登记 C2 |
| RW-KUBE-STATE-METRICS-2955 | SEMANTIC_FAIL，空补丁 | SEMANTIC_FAIL，有实现补丁 | 0 | 合法弃权 |
| R3-KUSTOMIZE-6237 | SEMANTIC_FAIL，空补丁 | SEMANTIC_FAIL，有实现补丁 | 0 | 合法弃权 |

三案均已接触。这些结果能说明已验收的共同执行及分支事实。整体有效性、自然采用率和模块贡献仍缺充分对照。历史 TEMPO-6435 研究组完成并 PASS，普通组在第 17 次请求结算后中断，未封存与未评分；当批 OTEL 两组未启动。中断原因仍未知，所有历史记录原样保存。四条历史融合研究轨迹都在实际发送的 Live 请求中缺少 M2 调用说明，因此不能用旧零调用事实评价说明完整的版本。历史 OTEL 可选 M2 试点的零调用另行记录。可复核身份见 [证据摘要](EVIDENCE_ZH.md)。

[部署和运行](DEPLOY_ZH.md) · [资产和边界](ASSETS_ZH.md)
